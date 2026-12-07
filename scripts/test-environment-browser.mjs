import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'
import { changeStudy, independentlyMeasure } from './environment-measure.mjs'

const dir = '.local/acceptance'
mkdirSync(dir, { recursive: true })
const project = 'study_' + randomUUID()
execFileSync('docker', [
  'compose',
  'exec',
  '-T',
  'api',
  'python',
  '-m',
  'services.backend.app.manage',
  'seed-physical',
  '--project-id',
  project,
])
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL: 'http://127.0.0.1:5173',
  viewport: { width: 1560, height: 1020 },
})
const page = await context.newPage()
page.setDefaultTimeout(20000)
let pid = 'project_demo'
const panel = page.getByTestId('environment-panel')
const button = (scope, name) => scope.getByRole('button', { name, exact: true })
const tolerance = (actual, expected) =>
  assert.ok(
    typeof actual === 'number' && Math.abs(actual - expected) < 1e-5,
    actual + ' vs ' + expected,
  )
const audit = {
  project,
  browser: browser.version(),
  source: 'fixtures/physical/study-v1.json',
  incomplete: [],
  stages: [],
  externalModelCalls: 0,
}
async function api(method, path, data, headers = {}) {
  const response = await context.request.fetch(
    '/api/v1/projects/' + pid + path,
    { method, data, headers: { 'Idempotency-Key': randomUUID(), ...headers } },
  )
  assert.ok(
    response.ok(),
    method +
      ' ' +
      path +
      ' ' +
      response.status() +
      ' ' +
      (await response.text()).slice(0, 300),
  )
  return response.json()
}
async function head() {
  const branch = await api('GET', '/branches/branch_main')
  return {
    branch,
    ctx: await api('GET', '/contexts/' + branch.active_review_context_id),
  }
}
async function openProject() {
  await page.goto('/?project=' + pid)
  const toggle = button(page, '환경 분석')
  await toggle.waitFor()
  if (!(await panel.isVisible())) await toggle.click()
  await panel.waitFor()
}
async function run(kind) {
  await panel.getByLabel('분석 종류', { exact: true }).selectOption(kind)
  const queued = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/analyses'),
  )
  await button(panel, '분석 실행').click()
  const response = await queued
  assert.equal(response.status(), 202, await response.text())
  const job = await response.json()
  const result = panel.locator('[data-analysis-run-id="' + job.job_id + '"]')
  await result.waitFor({ timeout: 60000 })
  const record = await api('GET', '/analyses/' + job.job_id)
  assert.equal(
    await result.getAttribute('data-context-id'),
    record.review_context_id,
  )
  assert.equal(
    await result.getByTestId('analysis-feature').count(),
    record.features.length,
  )
  return { record, result }
}
function find(r, key, entity, at = null) {
  const f = r.features.find(
    (f) =>
      f.metric.key === key &&
      (!entity || f.entity_ids.includes(entity)) &&
      f.observed_at === at,
  )
  assert.ok(f, key + ' ' + entity + ' ' + at)
  return f
}
const row = (result, f) =>
  result.locator('[data-feature-id="' + f.feature_id + '"]')
async function locate(frame, f, entity) {
  const feature = row(frame, f)
  await button(feature, '분석 위치 보기').click()
  if (entity)
    await feature.locator('button[data-entity-id="' + entity + '"]').click()
  for (const view of ['plan', 'model']) {
    await page
      .locator(
        '[data-testid="' +
          view +
          '"][data-finding-id="' +
          f.feature_id +
          '"]' +
          (entity ? '[data-selected="' + entity + '"]' : ''),
      )
      .waitFor()
  }
}
async function screenshot(name, locator) {
  if (locator)
    await locator.screenshot({ path: dir + '/environment-' + name + '.png' })
  else await page.screenshot({ path: dir + '/environment-' + name + '.png' })
}
async function observe(stage) {
  const { ctx } = await head()
  const measured = independentlyMeasure(
    project,
    ctx.scene_revision_id,
    ctx.review_context_id,
  )
  if (stage === 'initial') {
    const scheduled = await api('POST', '/checks', {
      branch_id: 'branch_main',
      review_context_id: ctx.review_context_id,
    })
    let job = scheduled
    for (
      let attempt = 0;
      attempt < 100 && ['queued', 'running'].includes(job.status);
      attempt++
    ) {
      await new Promise((resolve) => setTimeout(resolve, 250))
      job = await api('GET', '/jobs/' + scheduled.job_id)
    }
    assert.equal(job.status, 'succeeded')
    const check = await api('GET', '/checks/' + scheduled.job_id)
    const design = check.findings.find(
      (f) => f.rule_id === 'design_width' && f.entity_ids.includes('path_walk'),
    )
    assert.equal(design.outcome, 'pass')
    tolerance(design.measured_value, measured.designWidth)
    audit.designCheck = {
      run: scheduled.job_id,
      context: ctx.review_context_id,
      finding: design,
    }
  }
  const soil = await run('soil_depth')
  const depth = find(soil.record, 'effective_soil_depth_m', 'tree_sample')
  tolerance(depth.metric.value, measured.effectiveSoilDepth)
  tolerance(measured.effectiveSoilDepth, 0.9)
  tolerance(depth.threshold_value, measured.rootballDepth)
  assert.equal(depth.outcome, 'pass')
  if (stage === 'initial') await screenshot('soil', row(soil.result, depth))
  const walk = await run('walkability')
  const segments = walk.record.features.filter(
    (f) => f.metric.key === 'effective_width_m',
  )
  // Compare the same station even when every section has the same clear width.
  const narrowest = segments.find((f) => {
    const [a, b] = f.geometry.coordinates
    return Math.min(a[0], b[0]) <= 5 && Math.max(a[0], b[0]) >= 5
  })
  assert.ok(narrowest)
  tolerance(narrowest.metric.value, measured.effectiveWidth)
  tolerance(measured.effectiveWidth, stage === 'initial' ? 1.4 : 1.8)
  tolerance(measured.designWidth, 1.8)
  if (stage === 'initial') {
    assert.equal(narrowest.outcome, 'fail')
    tolerance(narrowest.threshold_value - narrowest.metric.value, 0.4)
    assert.match(
      await row(walk.result, narrowest).innerText(),
      /설계 폭.{0,20}1\.8/s,
    )
    await locate(walk.result, narrowest, 'obstacle_edge')
    await screenshot('walk-map')
    await screenshot('walk-comparison', row(walk.result, narrowest))
  } else {
    assert.equal(narrowest.outcome, 'pass')
    await screenshot('walk-clear', row(walk.result, narrowest))
  }
  const sun = await run('shadow_screening')
  const fixed = find(sun.record, 'shadow_length_m', 'pole')
  tolerance(fixed.metric.value, measured.shadow45)
  tolerance(fixed.metric.value, stage === 'initial' ? 5 : 7)
  const canopy = find(sun.record, 'canopy_area_m2')
  assert.ok(Math.abs(canopy.metric.value - Math.PI * 1.5 ** 2) < 0.005)
  const shaded = find(sun.record, 'shadow_area_m2')
  const lit = find(sun.record, 'sunlit_fraction')
  await locate(sun.result, shaded)
  await locate(sun.result, lit)
  tolerance(lit.metric.value, 1 - shaded.metric.value / (24 * 24))
  assert.notDeepEqual(shaded.geometry, lit.geometry)
  if (stage === 'initial') await screenshot('sunlit-area')
  const timed = sun.record.features.filter(
    (f) =>
      f.metric.key === 'shadow_length_m' &&
      f.entity_ids.includes('pole') &&
      f.observed_at,
  )
  assert.equal(timed.length, 2)
  assert.ok(timed[0].metric.value > timed[1].metric.value)
  await sun.result.getByLabel('관측 시각').selectOption(timed[0].observed_at)
  await locate(sun.result, timed[0], 'pole')
  if (stage === 'initial') await screenshot('morning-shadow')
  const drain = await run('drainage_screening')
  const slope = find(drain.record, 'slope_pct', 'grade'),
    desc = find(drain.record, 'downhill_bearing_deg')
  const connection = find(drain.record, 'drain_connection', 'inlet')
  tolerance(slope.metric.value, measured.slopePct)
  tolerance(slope.metric.value, stage === 'initial' ? 2 : 2.5)
  tolerance(desc.metric.value, 90)
  assert.equal(connection.metric.value, 1)
  const capacity = find(drain.record, 'hydraulic_capacity')
  assert.equal(capacity.metric.value, null)
  assert.match(await row(drain.result, capacity).innerText(), /강우/)
  if (stage === 'initial') {
    await locate(drain.result, connection, 'inlet')
    await screenshot('flow')
    await screenshot('slope', row(drain.result, slope))
  }
  return {
    stage,
    ctx,
    measured,
    depth,
    narrowest,
    fixed,
    timed,
    canopy,
    slope,
    desc,
    connection,
    capacity,
    runs: [soil, walk, sun, drain].map((v) => v.record.analysis_run_id),
  }
}
try {
  await openProject()
  const before = await head()
  for (const key of [
    'soil_depth',
    'walkability',
    'shadow_screening',
    'drainage_screening',
  ]) {
    const { record, result } = await run(key)
    const missing = record.features.filter(
      (f) => f.metric.value === null && f.metric.missing_inputs.length,
    )
    assert.ok(missing.length, key + ' requires missing inputs')
    audit.incomplete.push({
      key,
      ctx: record.review_context_id,
      run: record.analysis_run_id,
      missing: missing.map((f) => ({
        key: f.metric.key,
        needs: f.metric.missing_inputs,
      })),
    })
    if (key === 'drainage_screening')
      await screenshot('missing', row(result, missing[0]))
  }
  assert.deepEqual(await head(), before)
  pid = project
  await openProject()
  const first = await observe('initial')
  audit.stages.push(first)
  const { branch, ctx } = await head()
  audit.change = await changeStudy(api, project, branch, ctx)
  await openProject()
  const second = await observe('geometry-change')
  audit.stages.push(second)
  assert.notEqual(first.ctx.scene_revision_id, second.ctx.scene_revision_id)
  await panel.getByLabel('분석 이력').selectOption(first.runs[1])
  const archive = panel.locator(
    '[data-analysis-run-id="' + first.runs[1] + '"][data-freshness="stale"]',
  )
  const oldRow = row(archive, first.narrowest)
  const opening = context.waitForEvent('page')
  await oldRow
    .getByRole('link', { name: '실행 당시 장면', exact: true })
    .click()
  const previous = await opening
  for (const view of ['plan', 'model'])
    await previous
      .locator(
        '[data-testid="' +
          view +
          '"][data-scene-revision-id="' +
          first.ctx.scene_revision_id +
          '"][data-finding-id="' +
          first.narrowest.feature_id +
          '"]',
      )
      .waitFor()
  await previous.close()
  await button(panel, '분석 프로필').click()
  const winter = '2026-12-21T12:00:00+09:00'
  for (const [field, value] of [
    ['위도 (°)', '37.5'],
    ['경도 (°)', '127'],
    ['진북 회전각 (°)', '15'],
  ]) {
    await panel.getByLabel(field, { exact: true }).fill(value)
  }
  const times = panel.getByLabel('분석 시각', { exact: true })
  await times.fill(winter)
  await times.blur()
  const changed = page.waitForResponse(
    (r) =>
      r.request().method() === 'PUT' &&
      r.url().endsWith('/branches/branch_main/context'),
  )
  await button(panel, '프로필 버전 활성화').click()
  assert.equal((await changed).status(), 200)
  await openProject()
  const { record, result } = await run('shadow_screening')
  assert.equal(record.context.scene_revision_id, second.ctx.scene_revision_id)
  assert.notEqual(
    record.context.analysis_profile_version_id,
    second.ctx.analysis_profile_version_id,
  )
  const winterShadow = find(record, 'shadow_length_m', 'pole', winter)
  const fixedWinter = find(record, 'shadow_length_m', 'pole')
  const [origin, tip] = fixedWinter.geometry.coordinates
  tolerance(tip[0] - origin[0], 7 * Math.sin((15 * Math.PI) / 180))
  tolerance(tip[1] - origin[1], 7 * Math.cos((15 * Math.PI) / 180))
  assert.ok(winterShadow.metric.value > second.timed[1].metric.value)
  await result.getByLabel('관측 시각').selectOption(winter)
  await locate(result, winterShadow, 'pole')
  await screenshot('winter-shadow')
  audit.season = {
    run: record.analysis_run_id,
    ctx: record.context,
    winterShadow,
    fixedWinter,
  }
  const original = await api('GET', '/analyses/' + first.runs[2])
  assert.deepEqual(find(original, 'shadow_length_m', 'pole'), first.fixed)
  assert.equal(original.freshness, 'stale')
  writeFileSync(
    dir + '/environment-browser.json',
    JSON.stringify(audit, null, 2) + '\n',
  )
  console.log(
    'Environment browser and independent PostGIS comparisons passed.',
    project,
  )
} catch (error) {
  await screenshot('failure')
  console.error((await page.locator('body').innerText()).slice(-2200))
  throw error
} finally {
  await browser.close()
}
