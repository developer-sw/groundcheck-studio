// Run only against the dedicated, loopback GC-01 QA stack. No archived CAD inputs.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomUUID, createHash } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const baseURL = process.env.STUDIO_TEST_URL
assert.equal(baseURL, 'http://127.0.0.1:28106', 'Use the isolated GC-01 web port.')
const python = process.env.PYTHON || 'python'
const dir = '.local/gc01/browser/' + randomUUID()
mkdirSync(dir, { recursive: true })
const dxf = dir + '/apartments.dxf'
execFileSync(python, ['scripts/generate-gc01.py', dxf])
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex')
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({ baseURL, viewport: { width: 1740, height: 1150 } })
context.setDefaultTimeout(18000)
const page = await context.newPage()
const report = { synthetic: true, browser: browser.version(), dir, screenshots: [], errors: [] }
const button = (name) => page.getByRole('button', { name, exact: true })
const param = (key) => new URL(page.url()).searchParams.get(key)
const plan = page.getByTestId('plan'), model = page.getByTestId('model')
let project, id
const save = () => writeFileSync(dir + '/report.json', JSON.stringify(report, null, 2))
const step = (name) => console.log(name)
async function read(path) {
  const r = await context.request.get('/api/v1/projects/' + project + path)
  assert.equal(r.status(), 200, path)
  return r.json()
}
async function scene() {
  const branch = await read('/branches/branch_main')
  return read('/scenes/' + branch.head_revision_id)
}
async function snap(name) {
  await page.screenshot({ path: dir + '/' + name + '.png' })
  report.screenshots.push(name)
}
async function job(previous) {
  await page.waitForURL(u => u.searchParams.has('job') && u.searchParams.get('job') !== previous)
  const jid = param('job')
  await page.locator('[data-testid=import-job][data-status=succeeded]').waitFor({ timeout: 90000 })
  await page.getByRole('heading', { name: '후보 검수' }).waitFor()
  return { jid, info: await read('/imports/' + jid) }
}
async function apply(action) {
  const [r] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith('/apply') && r.request().method() === 'POST'),
    button(action).click(),
  ])
  assert.equal(r.status(), 200)
  const receipt = await r.json()
  const current = await scene()
  assert.equal(current.scene_revision_id, receipt.scene_revision_id)
  return current
}
async function selected(expected) {
  await page.waitForFunction((wanted) => ['plan','model'].every(
    (view) => document.querySelector('[data-testid=' + view + ']')?.dataset.selected === wanted
  ), expected)
  if (expected) assert.equal(await page.getByTestId('inspector').getAttribute('data-entity-id'), expected)
}
async function measure(revision) {
  await page.waitForFunction((rev) => {
    const view = document.querySelector('[data-testid=model]')
    const c = view?.querySelector('.map-caption')?.dataset
    const [x, y, w, h] = (c?.screenBounds || '').split(',').map(Number)
    return c?.measuredRevision === rev && x >= 0 && y >= 0 && w <= view.clientWidth && h <= view.clientHeight
  }, revision)
  const cap = await model.locator('.map-caption').evaluate(el => ({ ...el.dataset }))
  assert.equal(cap.measuredEntity, id)
  const min = cap.meshMinXyz.split(',').map(Number), max = cap.meshMaxXyz.split(',').map(Number)
  const errors = [...min, ...max].map((x, i) => Math.abs(x - [10,20,8.125,22,28,80.125][i]))
  assert.ok(Math.max(...errors) <= 1e-5, JSON.stringify({ min, max }))
  return { min, max, maxErrorM: Math.max(...errors), bounds: cap.screenBounds }
}
async function editForm() {
  const editor = page.locator('details.editor')
  if ((await editor.getAttribute('open')) === null) await editor.locator('summary').click()
}
async function upload(name, buffer) {
  await page.getByLabel('원본 파일', { exact: true }).setInputFiles({
    name, mimeType: 'image/vnd.' + name.slice(-3), buffer,
  })
  await page.getByLabel('합성 시연 자료').check()
}
page.on('pageerror', e => report.errors.push(e.message))
try {
  step('Synthetic project and source versions · ' + dir)
  const health = await context.request.get('/api/v1/health')
  assert.equal((await health.json()).status, 'ok')
  await page.goto('/')
  await page.getByLabel('프로젝트 이름', { exact: true }).fill('합성 주거동 검토 ' + randomUUID().slice(0, 7))
  await button('프로젝트 만들기').click()
  await page.waitForURL(u => u.searchParams.has('project'))
  project = report.project = param('project')
  assert.deepEqual((await scene()).entities, [])
  await page.getByRole('link', { name: '자료 반입', exact: true }).click()
  // The signature-shaped placeholder tests archival only, never DWG decoding.
  const stub = Buffer.from('AC1027\0' + 'synthetic archive only '.repeat(10))
  await upload('synthetic.dwg', stub)
  await button('DWG 원본 보관').click()
  await page.waitForURL(u => u.searchParams.has('source'))
  const original = param('source')
  await upload('apartments.dxf', readFileSync(dxf))
  const instances = process.argv.includes('--instances')
  await page.getByLabel('반복 CAD 블록을 인스턴스로 반입').setChecked(instances)
  await button('업로드 및 반입').click()
  const initial = await job(null)
  const derivative = param('source')
  assert.equal(initial.info.source_unit, 'm')
  const conversion = {
    conversion_id: randomUUID(), original_source_version_id: original,
    derived_source_version_id: derivative, original_sha256: sha(stub),
    derived_sha256: sha(readFileSync(dxf)), tool: 'Synthetic metadata only', tool_version: '1',
    options: [], converted_at: new Date().toISOString(), source_unit: 'mm',
    coordinate_note: '합성 단위 충돌 시험 · 실제 변환 없음',
    handle_audit: { assessed_scope: 'Not audited', unchanged: [], changed: [], missing: [], added: [] },
    warnings: ['Synthetic metadata only'],
  }
  const panel = page.locator('.cad-bundle-panel')
  await panel.locator('summary').first().click()
  await panel.locator('input[type=file]').setInputFiles({
    name: 'audit.json', buffer: Buffer.from(JSON.stringify(conversion)), mimeType: 'application/json',
  })
  await button('변환 기록 등록').click()
  await page.getByText('변환 기록을 등록했습니다.').waitFor()
  await panel.locator('summary').first().click()
  step('Reviewed layer and conflicting units')
  let previous = initial.jid
  if (!instances) {
    await page.getByText('레이어·유형 매핑', { exact: true }).click()
    await page.getByLabel('REVIEW_OUTLINE 매핑', { exact: true }).selectOption('building')
    await button('매핑 저장 및 재반입').click()
    const auto = await job(previous)
    assert.equal(auto.info.adapter_version, 3)
    assert.ok(auto.info.warnings.some(w => w.includes('BUILDING_NUMBER_CONFLICT')))
    previous = auto.jid
  }
  const mapping = page.locator('.cad-review')
  await mapping.locator('summary').first().click()
  for (const [layer, target] of [
    ['REVIEW_OUTLINE', 'building'],
    ['REVIEW_TEXT', 'building_number'],
    ['REVIEW_LEVEL', 'building_floor'],
  ]) {
    await mapping.getByLabel('레이어').selectOption(layer)
    await mapping.getByLabel('장면 분류').selectOption(target)
    await button('매핑 규칙 추가').click()
  }
  await button('CAD 검수 매핑 저장 및 재반입').click()
  const held = await job(previous)
  assert.equal(held.info.calibration_required, true)
  assert.equal(held.info.candidate_entity_count, 0)
  await page.getByText(/단위 검토 대기/).scrollIntoViewIfNeeded()
  await snap('01-scale-review')
  await page.getByText('좌표 보정', { exact: true }).click()
  await button('검산점 추가').click()
  const pairs = [[10,20,10,20],[22,20,22,20],[22,28,22,28]]
  for (const [i, values] of pairs.entries()) {
    const row = page.getByRole('group', { name: '기준점 ' + (i+1), exact: true })
    for (const [k, v] of values.entries()) await row.locator('input').nth(k).fill(String(v))
  }
  report.controlCheck = await page.getByTestId('calibration-solution').innerText()
  await button('보정 저장 및 재반입').click()
  const verified = await job(held.jid)
  assert.equal(verified.info.candidate_entity_count, 1)
  const list = (await read('/imports/' + verified.jid + '/candidates?limit=200')).items
  const ready = list.filter(c => c.entity)
  assert.equal(ready.length, 1)
  const candidate = ready[0], entity = candidate.entity
  id = report.entity = entity.entity_id
  assert.equal(entity.kind, 'building')
  assert.equal(entity.properties.find(p => p.key === 'floor_count').value, 24)
  assert.equal(entity.evidence_ids.length, 4)
  const reasons = report.pending = list.flatMap(c => c.warnings)
  for (const reason of ['BUILDING_OPEN_OUTLINE','BUILDING_FLOOR_CONFLICT','BUILDING_FLOOR_MISSING'])
    assert.ok(reasons.includes(reason))
  const row = page.locator('[data-building-review=ready]')
  await row.getByRole('button').click()
  await page.getByTestId('building-review').waitFor()
  assert.equal(await page.locator('[data-building-review=pending]').count(), 3)
  await row.locator('input').check()
  await snap('02-review')
  await button('자료 기준 활성화').click()
  await page.getByText('현재 검토 맥락에 포함됨').waitFor()
  await button('선택 후보 미리보기').click()
  await page.getByRole('heading', { name: '장면 변경 미리보기' }).waitFor()
  assert.deepEqual((await scene()).entities, [])
  const first = await apply('장면에 적용')
  assert.deepEqual(first.entities, [entity])
  report.imported = first.scene_revision_id
  step('Assumed floor height and signed base elevation')
  await page.goto('/?project=' + project + '&entity=' + id)
  await selected(id)
  await page.locator('[data-testid=building-height][data-height-state=unknown]').waitFor()
  await editForm()
  await page.getByLabel('가정 층고 (m)').fill('3.0')
  await page.getByLabel('가정 하단 표고 (m)').fill('8.125')
  await button('건물 높이 미리보기').click()
  await page.getByTestId('cad-edit-preview').waitFor()
  const previewId = await model.getAttribute('data-scene-revision-id')
  assert.notEqual(previewId, first.scene_revision_id)
  assert.equal(await plan.getAttribute('data-scene-revision-id'), previewId)
  assert.deepEqual((await scene()).entities, first.entities)
  report.preview = await measure(previewId)
  await snap('03-preview')
  const saved = await apply('후보 승인 및 저장')
  report.saved = saved.scene_revision_id
  await page.reload()
  await selected(id)
  report.savedMesh = await measure(report.saved)
  await page.locator('[data-testid=building-height][data-height-state=assumed][data-height-m="72"]').waitFor()
  await plan.scrollIntoViewIfNeeded()
  const clear = async () => {
    await plan.locator('canvas').first().click({ position: { x: 14, y: 45 }, force: true })
    await selected('')
  }
  step('Canvas picks and evidence navigation')
  await clear()
  const point = await plan.evaluate(el => {
    const box = el.getBoundingClientRect(), d = el.dataset
    return [box.x + Number(d.originX) + 16 * Number(d.scale), box.y + Number(d.originY) - 24 * Number(d.scale)]
  })
  await page.mouse.click(...point)
  await selected(id)
  await measure(report.saved)
  const modelPoint = await model.evaluate(el => {
    const rect = el.getBoundingClientRect(), d = el.querySelector('.map-caption').dataset
    const base = d.baseScreenXy.split(',').map(Number), roof = d.topScreenXy.split(',').map(Number)
    return [rect.x + (base[0]+roof[0])/2, rect.y + (base[1]+roof[1])/2]
  })
  await clear()
  await page.mouse.click(...modelPoint)
  await selected(id)
  await measure(report.saved)
  await snap('04-reloaded')
  const evidence = page.getByRole('navigation', { name: '선택 객체의 원문 근거' })
  for (const [i, label] of [[0,'외곽선 원문'],[2,'층수 원문 1']]) {
    const href = await evidence.getByRole('link', { name: label, exact: true }).getAttribute('href')
    const tab = await context.newPage()
    await tab.goto(href)
    await tab.getByTestId('evidence-anchor').waitFor()
    assert.equal(new URL(tab.url()).searchParams.get('evidence'), entity.evidence_ids[i])
    const anchor = await read('/evidence/' + entity.evidence_ids[i])
    assert.equal(anchor.source_version_id, derivative)
    if (i) assert.equal(anchor.quote, '24F')
    await tab.close()
  }
  step('Fixed revision GLB and independent readback')
  const output = await context.newPage()
  await output.goto('/?project=' + project + '&view=exports')
  await output.getByLabel('파일 형식').selectOption('glb')
  await output.getByRole('button', { name: '고정 판본 출력 요청' }).click()
  const download = output.getByRole('button', { name: 'GLB 다운로드', exact: true }).first()
  await download.waitFor({ timeout: 90000 })
  const [file] = await Promise.all([output.waitForEvent('download'), download.click()])
  const path = dir + '/apartment.glb'
  await file.saveAs(path)
  report.glb = JSON.parse(execFileSync(python, ['scripts/verify-gc01-glb.py', path, id], { encoding: 'utf8' }))
  assert.ok(report.glb.ok)
  assert.deepEqual(report.glb.evidence_ids, entity.evidence_ids)
  step('Detailed building-only output, failed download, retry and archived bytes')
  await output.getByLabel('파일 형식').selectOption('detail_glb')
  const review = output.getByTestId('detail-export')
  const create = review.getByTestId('detail-request')
  assert.ok(await create.isDisabled())
  await review.getByLabel('조경을 제외한 건물 판본을 확인했습니다').check()
  const [request] = await Promise.all([
    output.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/exports')),
    create.click(),
  ])
  assert.equal(request.status(), 202)
  const detail = await request.json()
  assert.equal(detail.export_variant, 'detail_glb')
  const item = output.locator('[data-id="' + detail.job_id + '"]')
  const link = item.getByRole('button', { name: '상세 GLB 다운로드', exact: true })
  await link.waitFor({ timeout: 90000 })
  await output.route('**/artifacts/' + detail.job_id + '/content*',
    route => route.fulfill({ status: 503, body: 'unavailable' }), { times: 1 })
  await link.click()
  await item.getByRole('alert').waitFor()
  const receive = async () => {
    const [dl] = await Promise.all([output.waitForEvent('download'), link.click()])
    assert.equal(dl.suggestedFilename(), 'groundcheck-detail-' + detail.job_id + '.glb')
    assert.equal(await item.getByRole('alert').count(), 0)
    return readFileSync(await dl.path())
  }
  const bytes = await receive()
  assert.equal(bytes.toString('ascii', 0, 4), 'glTF')
  const doc = JSON.parse(bytes.toString('utf8', 20, 20 + bytes.readUInt32LE(12)))
  const pinned = doc.scenes[doc.scene].extras
  assert.equal(pinned.scene_revision_id, await review.getAttribute('data-revision'))
  assert.equal(pinned.site, null)
  assert.deepEqual(pinned.buildings.map(b => b.entity_id), [id])
  assert.notEqual(sha(bytes), sha(readFileSync(path)))
  await output.reload()
  assert.ok(bytes.equals(await receive()))
  report.detail = { bytes: bytes.length, sha256: sha(bytes), revision: pinned.scene_revision_id }
  await output.close()
  step('Remove assumption, undo, reload and re-open first revision')
  await editForm()
  await button('층고 가정 해제').click()
  const removed = await apply('후보 승인 및 저장')
  await page.reload()
  await page.locator('[data-testid=building-height][data-height-state=unknown]').waitFor()
  assert.deepEqual(removed.entities[0].properties.find(p => p.key === 'floor_count'), entity.properties[0])
  assert.deepEqual(removed.entities[0].evidence_ids, entity.evidence_ids)
  await button('최근 변경 되돌리기').click()
  const restored = await apply('후보 승인 및 저장')
  await page.reload()
  assert.deepEqual(restored.entities, saved.entities)
  await measure(restored.scene_revision_id)
  assert.deepEqual((await read('/scenes/' + first.scene_revision_id)).entities, first.entities)
  report.removed = removed.scene_revision_id
  report.undo = restored.scene_revision_id
  assert.deepEqual(report.errors, [])
  report.passed = true
  await snap('05-undo')
  console.log('GC-01 browser flow passed')
} catch (err) {
  await snap('failed')
  console.error((await page.locator('body').innerText()).slice(-1300))
  throw err
} finally {
  save()
  await browser.close()
}
