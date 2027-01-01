// Form and disclosure regression. Dummy submissions are never comparison data.
import { chromium } from 'playwright'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import fs from 'node:fs'
import { randomUUID } from 'node:crypto'
import assert from 'node:assert/strict'
const [baseURL, dir, out] = process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(baseURL) && dir && out)
const read = (f) => JSON.parse(fs.readFileSync(join(dir, f), 'utf8')),
  results = join(dir, out)
fs.mkdirSync(results)
const log = (file, value) =>
  fs.writeFileSync(
    join(results, file + '.json'),
    JSON.stringify(value, null, 2),
  )
;(async () => {
  const br = await chromium.launch({ channel: 'chrome' })
  let page
  try {
    if (fs.existsSync(join(dir, 'v1/v1.json'))) {
      const old = read('v1/v1.json'),
        path =
          '/api/v1/projects/' + old.project_id + '/benchmarks/' + old.run_id
      const ctx0 = await br.newContext({ baseURL })
      for (const route of [path, path + '/raw'])
        assert.deepEqual(await (await ctx0.request.get(route)).json(), old)
      await ctx0.close()
    }
    const { slots, seed, cohort } = read('roster.json')
    assert.equal(cohort, 'automation')
    for (const [index, { sequence, code }] of slots.slice(0, 4).entries()) {
      const stop =
        slots.findIndex(
          (s) => s.sequence.split('_')[1] === sequence.split('_')[1],
        ) !== index
      const viewport =
        index === 0 || index === 3
          ? { width: 1366, height: 768 }
          : { width: 2560, height: 1440 }
      const c = await br.newContext({ baseURL, viewport })
      const post = await c.request.post('/api/v1/projects', {
        headers: { 'Idempotency-Key': randomUUID() },
        data: { name: 'GC16 UI ' + code, data_policy: 'synthetic_only' },
      })
      const project = (await post.json()).project_id,
        root = '/api/v1/projects/' + project + '/benchmarks'
      const audit = {
        browser: br.version(),
        viewport,
        project,
        sequence,
        stop,
        v1: fs.existsSync(join(dir, 'v1/v1.json')),
        downloads: [],
        events: [],
        errors: [],
      }
      const save = () => log(code, audit)
      page = await c.newPage()
      page.setDefaultTimeout(10000)
      const btn = (name) => page.getByRole('button', { name, exact: true }),
        lab = (l) => page.getByLabel(l)
      page.on('response', async (r) => {
        if (
          !r.url().includes(root) ||
          !r.headers()['content-type']?.includes('json') ||
          r.url().endsWith('/raw')
        )
          return
        try {
          const s = await r.text()
          audit.events.push([
            r.request().method(),
            r.url().split(root).pop(),
            r.status(),
            /"(?:absolute_errors|score|correct_findings)"\s*:/.test(s),
          ])
        } catch {
          audit.errors.push('missed response')
        }
        save()
      })
      page.on('pageerror', (e) => audit.errors.push(e.message))
      const capture = async (label) => {
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - window.innerWidth,
        )
        assert(overflow <= 1)
        assert(
          !/채점 결과|미제공 깊이|절대오차|예상 불일치/.test(
            await page.locator('body').innerText(),
          ),
        )
        await page.screenshot({
          path: join(results, code + '-' + label + '.png'),
          fullPage: true,
        })
      }
      await page.goto('/?project=' + project + '&view=benchmark')
      await lab('참여 코드').fill(code)
      await lab('배정 번호').fill(String(seed))
      await lab('수행 유형').selectOption('automation')
      await lab('숙련도·업무 경험').fill('화면 전용 모의 입력')
      await lab('배정 순서').selectOption(sequence)
      const ids = []
      await capture('setup')
      for (const period of [1, 2]) {
        if (period === 2) {
          await btn('동일 참여자 2차 준비').click()
          assert(
            (await lab('배정 순서').isDisabled()) &&
              (await lab('참여 코드').isDisabled()),
          )
        }
        await lab('도구와 버전').fill('Chrome ' + br.version())
        if (index === 0 && period === 1) {
          await lab('배정 순서').selectOption(slots[1].sequence)
          await btn('배정 확인 후 시작').click()
          await page.getByRole('alert').waitFor()
          await lab('배정 순서').selectOption(sequence)
        }
        const start = Date.now()
        await btn('배정 확인 후 시작').focus()
        await page.keyboard.press('Enter')
        await btn('과업 시간 측정 시작').waitFor()
        const active = (await (await c.request.get(root)).json()).items[0]
        ids.push(active.run_id)
        audit['ready' + period] = Date.now() - start
        console.log(code, period, active.method)
        await btn('과업 시간 측정 시작').click()
        if (active.method === 'studio') {
          const [src] = await Promise.all([
            page.waitForEvent('popup'),
            page.getByText('자료 검토 탭 열기').click(),
          ])
          await src.waitForLoadState('domcontentloaded')
          await src.locator('main').first().waitFor()
          audit.sourceTab = true
          assert(src.url().includes('view=sources'))
          await src.close()
        } else {
          const [f] = await Promise.all([
            page.waitForEvent('download'),
            btn('brief.pdf').click(),
          ])
          const pdf = join(results, code + '-form.pdf')
          await f.saveAs(pdf)
          const source = await c.newPage()
          await source.goto(pathToFileURL(pdf).href)
          // The PDF viewer runs in an isolated Chrome extension. Its internal
          // embed elements vary with the browser build.
          assert.equal(
            await source.evaluate(() => document.contentType),
            'application/pdf',
          )
          await source.waitForTimeout(700)
          await source.screenshot({ path: join(results, code + '-pdf.png') })
          audit.pdfOpened = true
          await source.close()
        }
        await page.bringToFront()
        await lab('시도 결과').selectOption('interrupted')
        await lab('관측 메모·실패 사유').fill('재시도 동작 확인')
        const submit = async () => {
          const w = page.waitForResponse(
            (r) =>
              r.url().endsWith('/observations') &&
              r.request().method() === 'POST',
          )
          await btn('이 시도 기록').click()
          const r = await w
          if (!r.ok()) throw Error((await r.text()).slice(0, 140))
          await btn('과업 시간 측정 시작').waitFor()
        }
        await submit()
        if (!stop)
          for (const k of 'ABCD') {
            await btn('과업 시간 측정 시작').click()
            for (const row of await page
              .locator('.benchmark-page form fieldset')
              .all()) {
              await row.locator('select').selectOption('confirmed')
              await row.locator('input[inputmode=decimal]').fill('1')
              await row.locator('summary').click()
              await row.getByRole('checkbox').first().check()
            }
            if (k === 'D')
              await lab('보고서 · 산식과 근거').fill(
                '실험에 포함하지 않는 기능 확인용 임의 입력',
              )
            if (k === 'A') await capture('input' + period)
            await submit()
          }
        if (stop) await lab('종료 사유').fill('중단한 상태로 마감')
        await btn(stop ? '중단 기록' : '기간 제출').click()
        await page.getByText(/기록 저장 완료/).waitFor()
        await capture('sealed' + period)
        await page.reload()
        assert.equal(await btn('배정 확인 후 시작').count(), 0)
        await page
          .getByRole('button', {
            name: new RegExp(code + ' · ' + period + '차'),
          })
          .click()
        await page.getByText(/기록 저장 완료/).waitFor()
        if (!stop && period === 1) {
          assert.equal(await btn('원시 기록 JSON 저장').count(), 0)
          assert.equal(
            (await c.request.get(root + '/' + active.run_id + '/raw')).status(),
            409,
          )
        } else {
          const [dl] = await Promise.all([
            page.waitForEvent('download'),
            btn('원시 기록 JSON 저장').click(),
          ])
          await dl.saveAs(join(results, code + '-closed.json'))
          for (const id of ids) {
            const r = await (
              await c.request.get(root + '/' + id + '/raw')
            ).json()
            assert(r.result.score && r.observations.length === (stop ? 1 : 5))
            audit.downloads.push(r.run_id)
          }
          assert.equal(await btn('동일 참여자 2차 준비').count(), 0)
        }
        if (stop) break
      }
      await page.waitForTimeout(200)
      save()
      assert(audit.events.length > 5 && audit.events.every((e) => !e[3]))
      assert.deepEqual(audit.errors, [])
      await c.close()
    }
  } catch (e) {
    if (page && !page.isClosed()) {
      console.log((await page.locator('body').innerText()).slice(-260))
      await page.screenshot({
        path: join(results, 'fault.png'),
        fullPage: true,
      })
    }
    throw e
  } finally {
    await br.close()
  }
})().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
