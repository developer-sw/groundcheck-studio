import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { chromium } from 'playwright'

const baseURL = process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173'
const output = process.env.P7_BENCHMARK_OUTPUT || '.local/acceptance'
mkdirSync(output, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
})
try {
  const ctx = await browser.newContext({
    baseURL,
    viewport: { width: 1440, height: 960 },
  })
  const created = await ctx.request.post('/api/v1/projects', {
    headers: { 'Idempotency-Key': randomUUID() },
    data: { name: '합성 동일 과업 양식 검수', data_policy: 'synthetic_only' },
  })
  assert.equal(created.status(), 201)
  const project = (await created.json()).project_id,
    path = '/api/v1/projects/' + project + '/benchmarks'
  const page = await ctx.newPage()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/?' + new URLSearchParams({ project, view: 'benchmark' }))
  await page.getByLabel('참여 코드').fill('D001')
  await page.getByLabel('배정 번호').fill('1647')
  await page.getByLabel('배정 순서').selectOption('west_standard')
  await page.getByLabel('수행 유형').selectOption('automation')
  await page.getByLabel('숙련도·업무 경험').fill('자동 브라우저 양식 검수')
  await page
    .getByLabel('도구와 버전')
    .fill('Playwright · Chromium ' + browser.version())
  await page.getByRole('button', { name: '배정 확인 후 시작' }).click()
  await page.getByRole('heading', { name: '서측 정원 · 일반 도구' }).waitFor()
  const list = await (await ctx.request.get(path)).json()
  const runId = list.items[0].run_id
  const detail = await (await ctx.request.get(path + '/' + runId)).json()
  await page.getByRole('button', { name: '과업 시간 측정 시작' }).click()
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: 'brief.pdf', exact: true }).click(),
  ])
  const chunks = []
  for await (const chunk of await download.createReadStream())
    chunks.push(chunk)
  assert.equal(
    createHash('sha256').update(Buffer.concat(chunks)).digest('hex'),
    detail.protocol.files.find((f) => f.name === 'brief.pdf').sha256,
  )
  await page.getByRole('button', { name: '검수', exact: true }).click()
  await page.getByLabel('시도 결과').selectOption('interrupted')

  await page
    .getByLabel('관측 메모·실패 사유')
    .fill('합성 양식 점검을 위해 중단한 시도')
  await page.getByRole('button', { name: '이 시도 기록' }).click()
  await page.getByText(/A · 중지 ·/).waitFor()
  await page.getByLabel('종료 사유').fill('자동 브라우저 양식 검증 종료')
  await page.getByRole('button', { name: '중단 기록', exact: true }).click()
  await page.getByText(/기록 저장 완료/).waitFor()
  await page.reload()
  await page
    .getByRole('button', { name: /서측 정원 · 일반 도구 · D001/ })
    .click()
  await page.getByText(/기록 저장 완료/).waitFor()
  const [downloadRaw] = await Promise.all([
    page.waitForEvent('download'),
    page
      .getByRole('button', { name: '원시 기록 JSON 저장', exact: true })
      .click(),
  ])
  const rawBytes = []
  for await (const chunk of await downloadRaw.createReadStream())
    rawBytes.push(chunk)
  const raw = JSON.parse(Buffer.concat(rawBytes).toString('utf8'))
  assert.deepEqual(
    raw,
    await (await ctx.request.get(path + '/' + runId + '/raw')).json(),
  )
  assert.equal(raw.result.status, 'discontinued')
  assert.equal(raw.result.score.interruptions, 1)
  assert.equal(raw.observations[0].ai_mode, 'none')
  assert.equal(raw.plan.cohort, 'automation')
  await page.screenshot({ path: join(output, 'p7-benchmark-form.png') })
  assert.deepEqual(errors, [])
  writeFileSync(
    join(output, 'p7-benchmark-browser.json'),
    JSON.stringify(
      {
        project,
        runId,
        browser: browser.version(),
        platform: process.platform,
        observations: raw.observations.length,
        hashVerified: true,
        cohort: 'automation',
        humanParticipants: 0,
      },
      null,
      2,
    ),
  )
  console.log(
    'Benchmark browser form, source hash, interrupted observation, download and reload passed.',
  )
} finally {
  await browser.close()
}
