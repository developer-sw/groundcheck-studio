import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright'

const project = 'physical-specialist-' + randomUUID()
const dir = '.local/acceptance'
mkdirSync(dir, { recursive: true })
execFileSync(
  'docker',
  [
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
  ],
  { stdio: 'pipe' },
)
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL: 'http://127.0.0.1:5173',
  viewport: { width: 1500, height: 1050 },
})
context.setDefaultTimeout(30000)
const page = await context.newPage()
const prefix = '/api/v1/projects/' + project
const button = (scope, name) => scope.getByRole('button', { name, exact: true })
async function read(path) {
  const response = await context.request.get(prefix + path)
  assert.equal(response.status(), 200, path)
  return response.json()
}
async function head() {
  const branch = await read('/branches/branch_main')
  return read('/contexts/' + branch.active_review_context_id)
}
const panel = page.getByTestId('environment-panel')
async function selectTab(name) {
  await button(panel, name).click()
}
async function calculate(expected) {
  await selectTab('분석 결과')
  await panel
    .getByLabel('분석 종류', { exact: true })
    .selectOption('shadow_screening')
  const started = page.waitForResponse(
    (r) =>
      r.url().endsWith(prefix + '/analyses') && r.request().method() === 'POST',
  )
  await button(panel, '분석 실행').click()
  const response = await started
  assert.equal(response.status(), 202, await response.text())
  const submitted = await response.json()
  assert.equal(submitted.review_context_id, expected.review_context_id)
  const deadline = Date.now() + 90000
  let job = submitted
  while (['queued', 'running'].includes(job.status) && Date.now() < deadline) {
    await delay(500)
    job = await read('/jobs/' + submitted.job_id)
  }
  assert.equal(
    job.status,
    'succeeded',
    'Analysis worker ' + job.job_id + ' ' + (job.error_code ?? job.status),
  )
  assert.ok(job.result_id)
  const run = await read('/analyses/' + job.result_id)
  await panel
    .locator(
      '[data-testid=environment-result][data-analysis-run-id="' +
        run.analysis_run_id +
        '"]',
    )
    .waitFor()
  assert.equal(run.context.scene_revision_id, expected.scene_revision_id)
  assert.equal(
    run.context.analysis_profile_version_id,
    expected.analysis_profile_version_id,
  )
  return run
}
async function activate(label) {
  const accepted = page.waitForResponse(
    (r) =>
      r.url().endsWith(prefix + '/branches/branch_main/context') &&
      r.request().method() === 'PUT',
  )
  await button(panel, label).click()
  const response = await accepted
  assert.ok(response.ok(), await response.text())
  const next = await head()
  await panel
    .getByTestId('environment-profile')
    .getByText(next.analysis_profile_version_id, { exact: true })
    .first()
    .waitFor()
  return next
}
try {
  await page.goto('/?project=' + project)
  await button(page, '환경 분석').click()
  const initial = await head()
  const scene = await read('/scenes/' + initial.scene_revision_id)
  const baseline = await calculate(initial)
  assert.ok(baseline.features.length > 0)
  assert.equal(baseline.features.filter((f) => f.external_provenance).length, 0)
  const observation = {
    entity_id: 'pole',
    scope_entity_id: 'receiver',
    metric_key: 'direct_sun_hours',
    label: '합성 비교점의 일조 시간',
    value: 3.2,
    unit: 'hour',
    observed_at: '2026-06-21T15:00:00+09:00',
  }
  const submitted = {
    schema_version: 'groundcheck.specialist.v1',
    analyzer_key: 'shadow_screening',
    scene_revision_id: scene.scene_revision_id,
    frame_version_id: scene.frame_version_id,
    provider: '합성 일조 검토실',
    method: '전문 보고서 반입 재현용 합성값',
    reported_at: '2026-06-22T08:30:00+09:00',
    features: [observation],
  }
  const bytes = Buffer.from(JSON.stringify(submitted, null, 2) + '\n')
  const sha = createHash('sha256').update(bytes).digest('hex')
  await selectTab('분석 프로필')
  await panel.getByLabel('전문 결과 JSON', { exact: true }).setInputFiles({
    name: '합성 일조 보고서.json',
    mimeType: 'application/json',
    buffer: bytes,
  })
  await panel.getByLabel('합성 시연 자료', { exact: true }).check()
  const uploading = page.waitForResponse(
    (r) =>
      r.url().endsWith(prefix + '/uploads/finalize') &&
      r.request().method() === 'POST',
  )
  await button(panel, '전문 결과 업로드').click()
  const upload = await uploading
  assert.ok(upload.ok(), await upload.text())
  const source = await upload.json()
  assert.equal(source.kind, 'specialist_result')
  assert.equal(source.sha256, sha)
  const pinned = panel.locator(
    'input[data-source-version-id="' + source.source_version_id + '"]',
  )
  await pinned.waitFor()
  assert.equal(await pinned.isChecked(), true)
  const withReport = await activate('프로필 버전 활성화')
  assert.equal(withReport.scene_revision_id, initial.scene_revision_id)
  assert.notEqual(
    withReport.analysis_profile_version_id,
    initial.analysis_profile_version_id,
  )
  const profile = await read(
    '/analysis-profiles/' + withReport.analysis_profile_version_id,
  )
  assert.deepEqual(profile.specialist_source_version_ids, [
    source.source_version_id,
  ])
  const manifest = await read(
    '/source-manifests/' + withReport.source_manifest_version_id,
  )
  assert.ok(manifest.source_version_ids.includes(source.source_version_id))
  const run = await calculate(withReport)
  const external = run.features.filter((f) => f.external_provenance)
  assert.equal(external.length, 1)
  const f = external[0]
  assert.equal(f.metric.value, observation.value)
  assert.equal(f.metric.unit, observation.unit)
  assert.equal(f.observed_at, observation.observed_at)
  assert.equal(f.metric.key, observation.metric_key)
  assert.deepEqual(
    f.geometry,
    scene.entities.find((e) => e.entity_id === 'receiver').geometry,
  )
  const provenance = {
    source_version_id: source.source_version_id,
    source_sha256: sha,
    locator: '/features/0',
    provider: submitted.provider,
    method: submitted.method,
    reported_at: submitted.reported_at,
    scene_revision_id: scene.scene_revision_id,
    frame_version_id: scene.frame_version_id,
    scope_entity_id: observation.scope_entity_id,
  }
  assert.deepEqual(f.external_provenance, provenance)
  await panel
    .getByLabel('관측 시각', { exact: true })
    .selectOption(observation.observed_at)
  const feature = panel.locator(
    '[data-testid=analysis-feature][data-origin=specialist][data-feature-id="' +
      f.feature_id +
      '"]',
  )
  assert.match(await feature.innerText(), /3\.2 hour/)
  await feature.getByText('보고값', { exact: true }).waitFor()
  await button(feature, '분석 위치 보기').click()
  for (const view of ['plan', 'model'])
    assert.equal(
      await page.getByTestId(view).getAttribute('data-feature-id'),
      f.feature_id,
    )
  const [viewer] = await Promise.all([
    context.waitForEvent('page'),
    feature
      .getByRole('link', { name: '전문 결과 원문 /features/0', exact: true })
      .click(),
  ])
  await viewer.getByTestId('specialist-record').waitFor()
  const card = viewer.getByTestId('specialist-record')
  assert.equal(await card.getAttribute('data-record'), '/features/0')
  assert.deepEqual(
    JSON.parse(await card.locator('pre').innerText()),
    observation,
  )
  const anchor = await read('/evidence/' + f.evidence_ids[0])
  assert.equal(anchor.source_version_id, source.source_version_id)
  assert.equal(anchor.locator, '/features/0')
  assert.deepEqual(JSON.parse(anchor.quote), observation)
  assert.ok(
    bytes.toString('utf8').includes(anchor.quote),
    'Anchor quotes exact uploaded bytes',
  )
  assert.equal(
    await viewer
      .getByTestId('evidence-anchor')
      .locator('blockquote')
      .innerText(),
    anchor.quote,
  )
  const ticket = await read(
    '/sources/' + source.source_version_id + '/download',
  )
  const file = await context.request.get(ticket.download_url)
  assert.equal(file.status(), 200)
  assert.deepEqual(await file.body(), bytes)
  await viewer
    .getByTestId('specialist-source')
    .screenshot({ path: dir + '/specialist-source.png' })
  await viewer.close()
  await feature.screenshot({ path: dir + '/specialist-result.png' })
  await selectTab('분석 프로필')
  await panel
    .getByLabel('이전 분석 프로필', { exact: true })
    .selectOption(initial.analysis_profile_version_id)
  const restored = await activate('이전 프로필 다시 활성화')
  assert.equal(
    restored.analysis_profile_version_id,
    initial.analysis_profile_version_id,
  )
  assert.equal(restored.scene_revision_id, initial.scene_revision_id)
  const restoredRun = await calculate(restored)
  assert.equal(
    restoredRun.features.filter((f) => f.external_provenance).length,
    0,
  )
  await panel
    .getByLabel('분석 이력', { exact: true })
    .selectOption(run.analysis_run_id)
  const historical = panel.locator(
    '[data-testid=environment-result][data-analysis-run-id="' +
      run.analysis_run_id +
      '"][data-freshness=stale]',
  )
  await historical.waitFor()
  assert.match(
    await historical.locator('[data-origin=specialist]').innerText(),
    /3\.2 hour/,
  )
  await page.reload()
  await historical.waitFor()
  const old = await read('/analyses/' + run.analysis_run_id)
  assert.deepEqual(old.features, run.features)
  await selectTab('분석 프로필')
  await panel
    .getByLabel('이전 분석 프로필', { exact: true })
    .selectOption(withReport.analysis_profile_version_id)
  await activate('이전 프로필 다시 활성화')
  await page.locator('button.object[data-entity-id="pole"]').click()
  const editing = page.locator('details.editor')
  await editing.locator('summary').click()
  await editing.getByLabel('속성 키').selectOption('height_m')
  await editing.getByLabel('속성 값').fill('6')
  const applying = page.waitForResponse(
    (r) =>
      r.url().includes(prefix + '/branches/') &&
      r.url().endsWith('/apply') &&
      r.request().method() === 'POST',
  )
  await button(editing, '속성 저장').click()
  const applied = await applying
  assert.ok(applied.ok(), await applied.text())
  const changed = await head()
  assert.notEqual(changed.scene_revision_id, initial.scene_revision_id)
  await panel
    .getByText('현재 저장 장면 · ' + changed.scene_revision_id, { exact: true })
    .waitFor()
  const changedRun = await calculate(changed)
  const mismatch = changedRun.features.find(
    (item) =>
      item.external_provenance?.source_version_id === source.source_version_id,
  )
  assert.ok(mismatch)
  assert.deepEqual(
    [
      mismatch.metric.value,
      mismatch.metric.state,
      mismatch.outcome,
      mismatch.geometry,
    ],
    [null, 'unknown', 'unknown', null],
  )
  assert.deepEqual(mismatch.entity_ids, [])
  const obsolete = panel.locator(
    '[data-testid=analysis-feature][data-origin=specialist][data-outcome=unknown]',
  )
  assert.match(await obsolete.innerText(), /현재 장면/)
  assert.equal(await button(obsolete, '분석 위치 보기').count(), 0)
  const [original] = await Promise.all([
    context.waitForEvent('page'),
    obsolete
      .getByRole('link', { name: '전문 결과 원문 /features/0', exact: true })
      .click(),
  ])
  assert.deepEqual(
    JSON.parse(
      await original
        .getByTestId('specialist-record')
        .locator('pre')
        .innerText(),
    ),
    observation,
  )
  await original.close()
  writeFileSync(
    dir + '/specialist-browser.json',
    JSON.stringify(
      {
        project,
        initial,
        withReport,
        restored,
        sourceId: source.source_version_id,
        sha256: sha,
        baseline: baseline.analysis_run_id,
        result: run.analysis_run_id,
        restoredRun: restoredRun.analysis_run_id,
        changedScene: changed.scene_revision_id,
        mismatchedRun: changedRun.analysis_run_id,
        mismatchedMetric: mismatch.metric,
        external: f,
        originalRecord: observation,
        originalQuote: anchor.quote,
        historicalFreshness: old.freshness,
      },
      null,
      2,
    ) + '\n',
  )
  console.log(
    'Verified specialist original, matching scene and scope, profile restoration and immutable history for ' +
      project,
  )
} catch (error) {
  console.error(
    'Specialist viewer feedback:',
    (await page.locator('[role=alert]').allTextContents()).join(' '),
  )
  throw error
} finally {
  await browser.close()
}
