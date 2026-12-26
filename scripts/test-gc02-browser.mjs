// Isolated, synthetic-only regression. Never takes a file or project from the caller.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const baseURL = process.env.STUDIO_TEST_URL
assert.equal(
  baseURL,
  'http://127.0.0.1:28106',
  'Select the isolated local QA web port.',
)
const dir = '.local/gc02/browser/' + randomUUID()
mkdirSync(dir, { recursive: true })
const drawing = dir + '/study.dxf'
execFileSync(process.env.PYTHON || 'python', [
  'scripts/generate-gc02.py',
  drawing,
])
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL,
  viewport: { width: 1660, height: 1160 },
})
context.setDefaultTimeout(20000)
const page = await context.newPage()
const report = {
  dir,
  browser: browser.version(),
  synthetic: true,
  jobs: [],
  screenshots: [],
  errors: [],
}
const batch = page.getByTestId('building-batch')
const button = (name) => page.getByRole('button', { name, exact: true })
const param = (key) => new URL(page.url()).searchParams.get(key)
const info = (candidate) => candidate.feature?.attributes.building_review
page.on('pageerror', (e) => report.errors.push(e.message))

async function read(path) {
  const r = await context.request.get(
    '/api/v1/projects/' + report.project + path,
  )
  assert.equal(r.status(), 200, path)
  return r.json()
}
async function scene() {
  const branch = await read('/branches/branch_main')
  return read('/scenes/' + branch.head_revision_id)
}
async function snap(name, element = page) {
  await element.screenshot({ path: dir + '/' + name + '.png' })
  report.screenshots.push(name)
}
async function runImport(action) {
  const previous = param('job')
  console.log(action)
  await button(action).click()
  await page.waitForURL(
    (u) => u.searchParams.has('job') && u.searchParams.get('job') !== previous,
  )
  const job = param('job')
  report.jobs.push(job)
  await page
    .locator('[data-testid=import-job][data-status=succeeded]')
    .waitFor({ timeout: 90000 })
  await page.getByRole('heading', { name: '후보 검수' }).waitFor()
  const summary = await read('/imports/' + job)
  assert.equal(summary.source_unit, 'mm')
  assert.equal(summary.adapter_version, 3)
  return (await read('/imports/' + job + '/candidates?limit=200')).items.filter(
    info,
  )
}
async function inspectGap(status) {
  await batch.getByRole('button', { name: /864동/ }).click()
  const review = batch.locator(
    '[data-testid=gap-review][data-state=' + status + ']',
  )
  await review.waitFor()
  return review
}
async function selectAll(count) {
  await button('적용 가능한 건물 선택').click()
  assert.equal(
    await batch.getByRole('checkbox', { checked: true }).count(),
    count,
  )
  assert.equal(
    await batch.getByRole('checkbox', { disabled: true }).count(),
    8 - count,
  )
}
async function activate() {
  await button('자료 기준 활성화').click()
  await page.getByText('현재 검토 맥락에 포함됨').waitFor()
}
async function preview(count) {
  await button('선택 후보 미리보기').click()
  const rows = page.locator('.source-preview li')
  await rows.first().waitFor()
  assert.equal(await rows.count(), count)
}
async function apply(label) {
  const [response] = await Promise.all([
    page.waitForResponse(
      (r) => r.url().endsWith('/apply') && r.request().method() === 'POST',
    ),
    button(label).click(),
  ])
  assert.equal(response.status(), 200)
  const current = await scene()
  assert.equal(
    current.scene_revision_id,
    (await response.json()).scene_revision_id,
  )
  return current
}
async function selected(id, revision) {
  await page.waitForFunction(
    ([wanted, rev]) =>
      ['plan', 'model'].every((view) => {
        const node = document.querySelector('[data-testid=' + view + ']')
        return (
          node?.dataset.selected === wanted &&
          node.dataset.sceneRevisionId === rev
        )
      }),
    [id, revision],
  )
  await page
    .locator(
      '[data-testid=model] .map-caption[data-measured-entity="' + id + '"]',
    )
    .waitFor()
}
try {
  console.log('GC-02 synthetic Chrome ' + dir)
  const health = await context.request.get('/api/v1/health')
  assert.equal((await health.json()).status, 'ok')
  await page.goto('/')
  await page
    .getByLabel('프로젝트 이름', { exact: true })
    .fill('합성 주거동 외곽 검수 ' + randomUUID().slice(0, 7))
  await button('프로젝트 만들기').click()
  await page.waitForURL((u) => u.searchParams.has('project'))
  report.project = param('project')
  assert.deepEqual((await scene()).entities, [])
  await page.getByRole('link', { name: '자료 반입', exact: true }).click()
  await page.getByLabel('원본 파일', { exact: true }).setInputFiles({
    name: 'study.dxf',
    mimeType: 'image/vnd.dxf',
    buffer: readFileSync(drawing),
  })
  await page.getByLabel('합성 시연 자료').check()
  await page.getByLabel('반복 CAD 블록을 인스턴스로 반입').check()
  await runImport('업로드 및 반입')
  const mapping = page.locator('.cad-review')
  await mapping.locator('summary').first().click()
  for (const [layer, target] of [
    ['FACES', 'building'],
    ['NAMES', 'building_number'],
    ['LEVELS', 'building_floor'],
  ]) {
    await mapping.getByLabel('레이어').selectOption(layer)
    await mapping.getByLabel('장면 분류').selectOption(target)
    await button('매핑 규칙 추가').click()
  }
  const candidates = await runImport('CAD 검수 매핑 저장 및 재반입')
  assert.equal(candidates.length, 8)
  assert.equal(candidates.filter((c) => c.entity).length, 3)
  assert.equal(
    candidates.filter((c) => c.warnings.includes('BUILDING_FLOOR_CONFLICT'))
      .length,
    4,
  )
  const open = candidates.find((c) => info(c).closure)
  assert.equal(open.feature.geometry.type, 'polyline')
  assert.equal(
    candidates.filter((c) => info(c).duplicate_count === 3).length,
    1,
  )
  report.gap = info(open).closure
  assert.ok(Math.abs(report.gap.gap_m - 0.000035) < 1e-10)
  assert.equal(report.gap.tolerance_m, 0.0001)
  await activate()
  await selectAll(3)
  await snap('01-batch', batch)
  await preview(3)
  assert.deepEqual((await scene()).entities, [])
  const first = await apply('장면에 적용')
  assert.equal(first.entities.length, 3)
  report.first = first.scene_revision_id
  const available = await inspectGap('available')
  await snap('02-gap', available)
  await button('문제 구간 확대').click()
  const circles = await available
    .locator('svg circle')
    .evaluateAll((nodes) =>
      nodes.map((n) => [n.cx.baseVal.value, n.cy.baseVal.value]),
    )
  assert.equal(circles.length, 2)
  assert.ok(
    Math.hypot(circles[0][0] - circles[1][0], circles[0][1] - circles[1][1]) >
      100,
  )
  const held = await runImport('복구 보류')
  const heldId = param('job')
  assert.equal(held.filter((c) => c.entity).length, 3)
  await page.reload()
  await inspectGap('held')
  await runImport('복구 검토 취소')
  await inspectGap('available')
  const resolved = await runImport('복구 후보 생성')
  const repairedURL = page.url()
  const approved = resolved.find((c) => info(c).closure)
  assert.equal(resolved.filter((c) => c.entity).length, 4)
  assert.deepEqual(approved.feature.geometry, open.feature.geometry)
  assert.equal(approved.entity.geometry.type, 'polygon')
  assert.equal(
    approved.entity.geometry.rings[0].length,
    open.feature.geometry.coordinates.length,
  )
  assert.deepEqual(
    approved.entity.geometry.rings[0][0],
    approved.entity.geometry.rings[0].at(-1),
  )
  await inspectGap('requested')
  await activate()
  await selectAll(4)
  await preview(1)
  await button('미리보기 취소').click()
  assert.deepEqual((await scene()).entities, first.entities)
  await preview(1)
  await snap('03-preview', page.locator('.source-preview'))
  const saved = await apply('장면에 적용')
  report.saved = saved.scene_revision_id
  assert.deepEqual(saved.entities.slice(0, 3), first.entities)
  assert.equal(saved.entities.length, 4)
  const id = (report.repaired = approved.entity.entity_id)
  assert.deepEqual(saved.entities.at(-1), approved.entity)
  await page.getByRole('link', { name: '배치 스튜디오 열기' }).click()
  await selected(id, report.saved)
  await page.reload()
  await selected(id, report.saved)
  await page
    .locator('[data-testid=building-height][data-height-state=unknown]')
    .waitFor()
  await snap('04-reloaded')
  await button('최근 변경 되돌리기').click()
  const undo = await apply('후보 승인 및 저장')
  report.undo = undo.scene_revision_id
  await page.reload()
  await page
    .locator('[data-testid=plan][data-scene-revision-id="' + report.undo + '"]')
    .waitFor()
  assert.deepEqual((await scene()).entities, first.entities)
  await page.goto(
    '/?project=' +
      report.project +
      '&view=scene&revision=' +
      report.saved +
      '&entity=' +
      id,
  )
  await page.getByRole('heading', { name: '저장된 장면 버전' }).waitFor()
  await selected(id, report.saved)
  await snap('05-archived')
  const previous = (
    await read('/imports/' + heldId + '/candidates?limit=200')
  ).items.find((c) => info(c)?.closure)
  assert.equal(info(previous).closure.state, 'held')
  assert.deepEqual(previous.feature.geometry, open.feature.geometry)
  assert.equal(previous.entity, null)
  assert.deepEqual(
    (await read('/scenes/' + report.first)).entities,
    first.entities,
  )
  await page.goto(repairedURL)
  await selectAll(4)
  await preview(1)
  const repeated = await apply('장면에 적용')
  assert.deepEqual(repeated.entities, saved.entities)
  report.reapplied = repeated.scene_revision_id
  assert.deepEqual(report.errors, [])
  report.passed = true
  console.log('GC-02 Chrome passed')
} catch (error) {
  if (report.project) await snap('failed').catch(() => {})
  console.error((await page.getByRole('alert').allTextContents()).slice(-4))
  throw error
} finally {
  writeFileSync(dir + '/report.json', JSON.stringify(report, null, 2))
  await browser.close()
}
