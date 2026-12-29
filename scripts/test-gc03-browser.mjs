// Synthetic only. No caller-supplied project, file or external service.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const baseURL = process.env.STUDIO_TEST_URL
assert.equal(
  baseURL,
  'http://127.0.0.1:28106',
  'Use the isolated gc01-qa web service.',
)
assert.equal(process.env.CHROME_CHANNEL, 'chrome')
const projections = process.argv.includes('--projections')
const facade = process.argv.includes('--facade')
const suite = facade ? 'gc05' : projections ? 'gc04' : 'gc03'
const number = projections ? '651' : '731'
const dir = '.local/' + suite + '/browser/' + randomUUID()
mkdirSync(dir, { recursive: true })
const drawing = dir + '/study.dxf'
execFileSync(process.env.PYTHON || 'python', [
  `scripts/generate-${suite}.py`,
  drawing,
])
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({
  baseURL,
  viewport: { width: 1740, height: 1180 },
  serviceWorkers: 'block',
})
await context.route('**/*', (route) =>
  new URL(route.request().url()).origin === baseURL
    ? route.continue()
    : route.abort(),
)
context.setDefaultTimeout(20000)
const page = await context.newPage()
if (facade) {
  // Inspect the rendered camera only. Drive every selection with a real
  // pointer, including the click through an optional presentation layer.
  await page.addInitScript(() => {
    const tools = (window.__THREE_DEVTOOLS__ = new EventTarget())
    tools.addEventListener('observe', ({ detail: renderer }) => {
      if (!renderer.isWebGLRenderer) return
      const draw = renderer.render
      renderer.render = function (scene, camera, ...args) {
        const result = draw.call(this, scene, camera, ...args)
        if (this.domElement.closest('[data-testid=line-model]'))
          window.lineCamera = camera
        return result
      }
    })
  })
}
const report = {
  dir,
  synthetic: true,
  browser: browser.version(),
  jobs: [],
  revisions: {},
  screenshots: [],
  errors: [],
}
const button = (name) => page.getByRole('button', { name, exact: true })
const param = (name) => new URL(page.url()).searchParams.get(name)
const batch = page.getByTestId('building-batch')
const review = page.getByTestId('zone-review')
const panel = page.getByTestId('zone-panel')
const editor = page.getByTestId('zone-edit')
const plan = page.getByTestId('plan')
const model = page.getByTestId('model')
const info = (c) => c.feature?.attributes.building_review
const subject = (scene) => scene.entities.find((e) => e.entity_id === report.id)
const zones = (scene) => subject(scene).height_zones
page.on('pageerror', (err) => report.errors.push(err.message))

async function read(path) {
  const res = await context.request.get(
    '/api/v1/projects/' + report.project + path,
  )
  assert.equal(res.status(), 200, path)
  return res.json()
}
async function scene() {
  const branch = await read('/branches/branch_main')
  return read('/scenes/' + branch.head_revision_id)
}
async function snap(name, element = page) {
  await element.screenshot({ path: dir + '/' + name + '.png' })
  report.screenshots.push(name)
}
async function runImport(name) {
  console.log(name)
  const prev = param('job')
  await button(name).click()
  await page.waitForURL(
    (u) => u.searchParams.has('job') && u.searchParams.get('job') !== prev,
  )
  const id = param('job')
  report.jobs.push(id)
  await page
    .locator('[data-testid=import-job][data-status=succeeded]')
    .waitFor({ timeout: 90000 })
  await page.getByRole('heading', { name: '후보 검수' }).waitFor()
  const summary = await read('/imports/' + id)
  assert.equal(summary.source_unit, 'm')
  const rows = (
    await read('/imports/' + id + '/candidates?limit=200')
  ).items.filter(info)
  return rows.find((row) => info(row).numbers.includes(number))
}
async function openDecision(state) {
  await batch.getByRole('button', { name: new RegExp(number + '동') }).click()
  await page
    .locator('[data-testid=zone-review][data-state=' + state + ']')
    .waitFor()
}
async function apply(name, stage) {
  const [r] = await Promise.all([
    page.waitForResponse(
      (r) => r.request().method() === 'POST' && r.url().endsWith('/apply'),
    ),
    button(name).click(),
  ])
  assert.equal(r.status(), 200)
  const saved = await scene()
  assert.equal(saved.scene_revision_id, (await r.json()).scene_revision_id)
  report.revisions[stage] = saved.scene_revision_id
  return saved
}
async function visible(scene) {
  await page.waitForFunction(
    ([id, rev]) =>
      ['plan', 'model'].every((v) => {
        const data = document.querySelector('[data-testid=' + v + ']')?.dataset
        return data?.sceneRevisionId === rev && data?.selected === id
      }) &&
      document.querySelector('[data-testid=model] .map-caption')?.dataset
        .measuredRevision === rev,
    [report.id, scene.scene_revision_id],
  )
  assert.equal(await panel.locator('.zone-row').count(), 3)
}
async function checkPick(id) {
  await page.waitForFunction(
    (z) =>
      ['plan', 'model', 'zone-panel'].every(
        (v) =>
          document.querySelector('[data-testid=' + v + ']')?.dataset.zone === z,
      ),
    id,
  )
}
async function inspectOriginalLines(saved, bands, settle) {
  const launch = page.getByTestId('open-building-lines')
  const data = page.waitForResponse((r) => r.url().endsWith('/building-lines'))
  await launch.click()
  const doc = await (await data).json()
  assert.equal(doc.scene_revision_id, saved.scene_revision_id)
  const building = doc.buildings.find((b) => b.entity_id === report.id)
  const view = page.getByRole('dialog', { name: '건물 원선 검토' })
  const surface = view.getByTestId('line-model')
  const sheet = view.getByTestId('line-plan')
  const desk = view.getByTestId('line-desk')
  const origin = view.getByTestId('line-origin')
  const press = (name) =>
    view.getByRole('button', { name, exact: true }).click()
  await page.waitForFunction(() => window.lineCamera?.zoom > 1)
  await settle()
  assert.equal(await desk.getAttribute('data-entity'), report.id)
  const zoomed = building.paths.find((s) => s.band_id === bands.at(-1).band_id)
  assert.equal(await origin.getAttribute('data-path'), zoomed.id)
  await press('선택')
  await press('선택 해제')
  await press('앞면')
  await view.getByLabel('외관 예시 · 가정').check()
  await settle()
  const first = building.paths.find((s) => s.band_id === bands[0].band_id)
  const wall = first.supports[0]
  const hit = await surface.evaluate((el, link) => {
    const camera = window.lineCamera
    const [[x, y], [u, v]] = link.wall
    const p = camera.position
      .clone()
      .set(
        (x + u) / 2 - el.dataset.originX,
        (link.base_m + link.top_m) / 2,
        el.dataset.originY - (y + v) / 2,
      )
      .project(camera)
    return {
      x: ((1 + p.x) * el.clientWidth) / 2,
      y: ((1 - p.y) * el.clientHeight) / 2,
    }
  }, wall)
  await surface.locator('canvas').click({ position: hit })
  await settle()
  const check = async (id) => {
    assert.equal(await origin.getAttribute('data-path'), id)
    for (const node of [sheet, surface, desk])
      assert.equal(await node.getAttribute('data-selected'), id)
  }
  await check(first.id)
  const point = await sheet.evaluate((el, [[x, y], [a, b]]) => {
    const d = el.dataset
    const u = +d.x + ((x + a) / 2) * d.scale
    const v = +d.y - ((y + b) / 2) * d.scale
    if (!(u > 0 && u < el.clientWidth && v > 0 && v < el.clientHeight))
      throw Error('A 3D target remained outside the zoomed plan')
    return { x: u, y: v }
  }, wall.source)
  await press('선택 해제')
  await sheet.locator('canvas').first().click({ position: point })
  await check(first.id)
  await view.locator('[data-layer=front]').click()
  assert.equal(await origin.count(), 0)
  const interior = building.paths.find((p) => p.layer === 'UNKNOWN-OPEN')
  await view.getByLabel('배치 내 원선 찾기').selectOption(interior.id)
  await check(interior.id)
  assert.equal(await surface.getAttribute('data-mode'), 'plane')
  await snap('08-source-lines', view)
  await press('수평 단면')
  await view.getByLabel('단면 높이').fill('1.65')
  await page.keyboard.press('Escape')
  await view.waitFor({ state: 'hidden' })
  assert.equal(
    await model.getAttribute('data-scene-revision-id'),
    saved.scene_revision_id,
  )
  report.sourceLines = { plan: 1, model: 1, inventory: building.paths.length }
}

async function inspectFacade(saved) {
  const tools = page.getByTestId('facade-tools')
  const response = page.waitForResponse((r) => r.url().endsWith('/facades'))
  await button('외관 예시').click()
  const data = await (await response).json()
  assert.equal(data.scene_revision_id, saved.scene_revision_id)
  const target = data.buildings.find((b) => b.entity_id === report.id)
  const bands = target.bands.filter((b) => b.pieces.length)
  assert.equal(bands.length, 4)
  await page.getByLabel('외관 시점').selectOption('외관 정면')
  await model.scrollIntoViewIfNeeded()
  const settle = () =>
    page.evaluate(
      () =>
        new Promise((r) =>
          requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(r)),
          ),
        ),
    )
  await settle()
  await page.waitForTimeout(420)
  await snap('06-facade', model)
  for (const b of bands) {
    const piece = b.pieces[0]
    const [[x, y], [u, v]] = piece.wall
    await plan.scrollIntoViewIfNeeded()
    const point = await plan.evaluate(
      (el, [x, y]) => {
        const d = el.dataset
        return { x: +d.originX + x * d.scale, y: +d.originY - y * d.scale }
      },
      [(x + u) / 2, (y + v) / 2],
    )
    await plan.locator('canvas').first().click({ force: true, position: point })
    await checkPick(piece.zone_id)
    assert.equal(await tools.getAttribute('data-band'), b.band_id)
    await button('건물 전체').click()
    await model.scrollIntoViewIfNeeded()
    const point3 = await model.evaluate(
      (el, s) => {
        const [l, t, r, b] = el
          .querySelector('.map-caption')
          .dataset.screenBounds.split(',')
          .map(Number)
        return { x: l + (r - l) * s, y: b - (b - t) * 0.32 }
      },
      ((x + u) / 2 - 10) / 24,
    )
    await model.locator('canvas').click({ force: true, position: point3 })
    await checkPick(piece.zone_id)
    assert.equal(await tools.getAttribute('data-band'), b.band_id)
  }
  await page.getByLabel('외관 시점').selectOption('구간 사선')
  await settle()
  await page.waitForTimeout(440)
  await snap('07-detail', model)
  for (const label of ['유리·창틀', '난간', '외벽 마감']) {
    const toggle = tools.getByLabel(label)
    await toggle.uncheck()
    await settle()
    assert.equal(await tools.getAttribute('data-band'), bands.at(-1).band_id)
    await toggle.check()
  }
  await page.getByLabel('이 구간 표시').uncheck()
  await page.getByLabel('이 구간 표시').check()
  await button('높이 모델').click()
  assert.equal(await tools.getAttribute('data-ready'), 'false')
  await button('외관 예시').click()
  assert.equal(await tools.getAttribute('data-band'), bands.at(-1).band_id)
  await inspectOriginalLines(saved, bands, settle)
  await button('높이 모델').click()
  assert.deepEqual((await scene()).entities, saved.entities)
  await page.goto('/?project=' + report.project + '&entity=' + report.id)
  await visible(saved)
  report.facade = { plan: bands.length, model: bands.length }
}
async function pickSurfaces(scene) {
  await page.getByLabel('입체 시점').selectOption('상부')
  await page.waitForFunction(
    (aspect) => {
      const c = document.querySelector(
        '[data-testid=model] .map-caption',
      )?.dataset
      const [x, y, a, b] = c.screenBounds.split(',').map(Number)
      return Math.abs((a - x) / (b - y) - aspect) < 0.001
    },
    projections ? 13 / 30 : 24 / 10,
  )
  // Interior points of the independent DXF, away from cut hit targets.
  const samples = projections
    ? [
        [4, 6],
        [4, 17],
        [4, 26],
      ]
    : [
        [13, 24],
        [25, 24],
        [31, 24],
      ]
  for (const [i, [x, y]] of samples.entries()) {
    const z = zones(scene).zones[i].zone_id
    await plan.scrollIntoViewIfNeeded()
    const point = await plan.evaluate(
      (element, [x, y]) => {
        const r = element.querySelector('canvas').getBoundingClientRect()
        const d = element.dataset
        return [
          r.left + Number(d.originX) + d.scale * x,
          r.top + Number(d.originY) - d.scale * y,
        ]
      },
      [x, y],
    )
    await page.mouse.click(...point)
    await checkPick(z)
    await button('건물 전체').click()
    await checkPick('')
    await model.scrollIntoViewIfNeeded()
    const roof = await model.evaluate(
      (element, [u, v]) => {
        const r = element.querySelector('canvas').getBoundingClientRect()
        const [l, t, right, bottom] = element
          .querySelector('.map-caption')
          .dataset.screenBounds.split(',')
          .map(Number)
        return [r.left + l + (right - l) * u, r.top + t + (bottom - t) * v]
      },
      projections ? [x / 13, 1 - y / 30] : [(x - 10) / 24, 0.6],
    )
    await page.mouse.click(...roof)
    await checkPick(z)
  }
  report.picks = { plan: 3, roofs: 3 }
  await snap('03-top')
  await page.getByLabel('입체 시점').selectOption('사선')
}
async function edit(previous, field, raw, stage) {
  console.log(stage)
  const details = page.locator('details.editor')
  if (!(await details.evaluate((e) => e.open)))
    await details.locator('summary').click()
  await editor.getByLabel(field).fill(raw)
  await button('구역 변경 미리보기').click()
  await page.getByTestId('cad-edit-preview').waitFor()
  const candidate = await plan.getAttribute('data-scene-revision-id')
  assert.notEqual(candidate, previous.scene_revision_id)
  assert.equal(candidate, await model.getAttribute('data-scene-revision-id'))
  assert.deepEqual((await scene()).entities, previous.entities)
  const result = await apply('후보 승인 및 저장', stage)
  await page.reload()
  await visible(result)
  return result
}

try {
  console.log(suite + ' synthetic Chrome ' + dir)
  const health = await context.request.get('/api/v1/health')
  assert.equal((await health.json()).status, 'ok')
  await page.goto('/')
  await page
    .getByLabel('프로젝트 이름', { exact: true })
    .fill('합성 구역 검토 ' + randomUUID().slice(0, 7))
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
  const pending = await runImport('CAD 검수 매핑 저장 및 재반입')
  assert.equal(pending.entity, null)
  const proposal = info(pending).zone_proposal
  assert.equal(proposal.seams.length, 1)
  assert.deepEqual(
    proposal.labels.map((l) => l.floors),
    projections ? [13, 13, 10, 7] : [14, 14, 11, 8],
  )
  await openDecision('pending')
  assert.ok(await button('직선 연장 가설로 후보 생성').isDisabled())
  await button('경계 2').click()
  if (projections) {
    await review.getByTestId('projection-note').waitFor()
    for (const kind of ['hatch', 'offset', 'direct', 'footprint']) {
      await review
        .locator('[data-kind=' + kind + ']')
        .first()
        .click()
    }
  }
  await snap('01-review', review)
  const held = await runImport('경계 검토 보류')
  assert.equal(held.entity, null)
  assert.ok(held.warnings.includes('BUILDING_ZONE_HELD'))
  await page.reload()
  await openDecision('held')
  assert.deepEqual((await scene()).entities, [])
  await review.getByLabel('가정 층고 (m)').fill('3')
  await review.getByLabel('임시 기준면 (m)').fill('1.5')
  assert.ok(await button('직선 연장 가설로 후보 생성').isDisabled())
  await review.getByLabel(/전체 경계의 연장/).check()
  if (projections) {
    assert.equal(proposal.axis, 'Y')
    assert.equal(proposal.projections.length, 2)
    assert.equal(proposal.cuts[0].primary_gaps.length, 2)
    assert.equal(proposal.cuts[0].gaps.length, 0)
    assert.ok(await button('직선 연장 가설로 후보 생성').isDisabled())
    await review.getByLabel(/돌출부 전체/).check()
  }
  const accepted = await runImport('직선 연장 가설로 후보 생성')
  report.id = accepted.entity.entity_id
  await openDecision('assumed')
  await button('자료 기준 활성화').click()
  await page.getByText('현재 검토 맥락에 포함됨').waitFor()
  await button('적용 가능한 건물 선택').click()
  await button('선택 후보 미리보기').click()
  await page.locator('.source-preview li').first().waitFor()
  assert.equal(await page.locator('.source-preview li').count(), 2)
  assert.deepEqual((await scene()).entities, [])
  const saved = await apply('장면에 적용', 'saved')
  const neighbor = saved.entities.find((e) => e.entity_id !== report.id)
  assert.ok(neighbor && !neighbor.height_zones)
  assert.deepEqual(
    zones(saved).zones.map((z) => z.area_m2),
    projections ? [102, 100, 79] : [96, 54, 56],
  )
  assert.equal(
    zones(saved).mesh.faces.filter((f) => f.kind === 'step').length,
    2,
  )
  await page.goto('/?project=' + report.project + '&entity=' + report.id)
  await visible(saved)
  await snap('02-adopted')
  if (projections) {
    assert.equal(zones(saved).confirm_projection, true)
    assert.equal(zones(saved).projection_parts.length, 3)
    await button('이 동만').click()
  }
  if (facade) await inspectFacade(saved)
  await pickSurfaces(saved)
  const moved = await edit(saved, /경계 1 이동/, '1', 'moved')
  assert.deepEqual(
    zones(moved).zones.map((z) => z.area_m2),
    projections ? [110, 92, 79] : [104, 46, 56],
  )
  assert.deepEqual(zones(moved).zones[2], zones(saved).zones[2])
  const adjusted = await edit(moved, /2구역 .*가정 층고/, '3.25', 'adjusted')
  assert.equal(zones(adjusted).zones[1].floor_height_m, 3.25)
  assert.equal(
    zones(adjusted).mesh.volume_m3 - zones(moved).mesh.volume_m3,
    (projections ? 92 * 10 : 46 * 11) * 0.25,
  )
  assert.deepEqual(
    adjusted.entities.find((e) => e.entity_id === neighbor.entity_id),
    neighbor,
  )
  await snap('04-adjusted')
  await button('최근 변경 되돌리기').click()
  const undo = await apply('후보 승인 및 저장', 'undo')
  assert.deepEqual(undo.entities, moved.entities)
  await page.reload()
  await visible(undo)
  const reapplied = await edit(undo, /2구역 .*가정 층고/, '3.25', 'reapplied')
  assert.deepEqual(reapplied.entities, adjusted.entities)
  await page.goto(
    '/?project=' +
      report.project +
      '&view=scene&revision=' +
      report.revisions.saved +
      '&entity=' +
      report.id,
  )
  await page.getByRole('heading', { name: '저장된 장면 버전' }).waitFor()
  await visible(saved)
  assert.deepEqual(
    (await read('/scenes/' + report.revisions.saved)).entities,
    saved.entities,
  )
  assert.deepEqual((await scene()).entities, reapplied.entities)
  await snap('05-archived')
  assert.deepEqual(report.errors, [])
  report.passed = true
  console.log(suite + ' synthetic Chrome passed')
} catch (error) {
  if (report.project) await snap('failed').catch(() => {})
  console.error((await page.getByRole('alert').allTextContents()).slice(-3))
  throw error
} finally {
  writeFileSync(dir + '/report.json', JSON.stringify(report, null, 2))
  await browser.close()
}
