import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const generation = process.argv.includes('--generation')
const baseURL = process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173'
const dir = '.local/acceptance'
const spatial = process.argv.includes('--spatial')
  ? await import('./spatial-acceptance.mjs')
  : null
mkdirSync(dir, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL,
  viewport: { width: 1540, height: 1080 },
})
const page = await context.newPage()
page.setDefaultTimeout(25000)
const button = (label) => page.getByRole('button', { name: label, exact: true })
const hash = (bytes) => createHash('sha256').update(bytes).digest('hex')
const report = {
  browser: browser.version(),
  mode: 'replay',
  runs: [],
  documents: [],
  versions: [],
}
let project
async function request(method, path, data, headers = {}) {
  const res = await context.request.fetch(
    '/api/v1/projects/' + project + path,
    { method, data, headers: { 'Idempotency-Key': randomUUID(), ...headers } },
  )
  const doc = await res.json()
  assert.ok(
    res.ok(),
    path + ' returned ' + res.status() + ' ' + (doc.code ?? ''),
  )
  return doc
}
const get = (path) => request('GET', path)
async function snapshot() {
  const branch = await get('/branches/branch_main')
  const ctx = await get('/contexts/' + branch.active_review_context_id)
  return { branch, ctx, scene: await get('/scenes/' + branch.head_revision_id) }
}
async function seedDesign() {
  let before = await snapshot()
  assert.equal(before.scene.entities.length, 0)
  const baseline = JSON.parse(
    readFileSync('fixtures/demo_bundle.json', 'utf8'),
  ).scene
  const entities = generation
    ? baseline.entities
    : baseline.entities.filter((e) =>
        ['tree', 'utility', 'path', 'zone'].includes(e.kind),
      )
  if (spatial || generation) {
    const setup = spatial ?? (await import('./spatial-acceptance.mjs'))
    await setup.configureSpatial(project, snapshot, request, entities)
    before = await snapshot()
    if (generation) {
      const profile = JSON.parse(
        readFileSync('fixtures/demo_bundle.json', 'utf8'),
      ).analysis_profile
      const saved = await request('POST', '/analysis-profiles', {
        ...profile,
        project_id: project,
        analysis_profile_version_id: randomUUID(),
      })
      const { project_id, review_context_id, ...pins } = before.ctx
      await request(
        'PUT',
        '/branches/branch_main/context',
        {
          ...pins,
          base_review_context_id: review_context_id,
          analysis_profile_version_id: saved.analysis_profile_version_id,
        },
        { 'If-Match': '"' + before.branch.branch_version + '"' },
      )
      before = await snapshot()
    }
  }
  const change = await request('POST', '/change-sets', {
    change_set_id: randomUUID(),
    project_id: project,
    branch_id: 'branch_main',
    origin: 'manual',
    base_scene_revision_id: before.branch.head_revision_id,
    base_review_context_id: before.ctx.review_context_id,
    commands: entities.map((entity) => ({
      type: 'add_entity',
      entity,
      requirement_ids: [],
    })),
    evidence_ids: [],
    reason: '합성 첫날 요구 검수 시험 배치',
  })
  const preview = await request(
    'POST',
    '/change-sets/' + change.change_set_id + '/preview',
  )
  await request(
    'POST',
    '/branches/branch_main/change-sets/' + change.change_set_id + '/apply',
    {
      preview_id: preview.preview_id,
      candidate_sha256: preview.candidate_sha256,
      payload_sha256: preview.payload_sha256,
      base_review_context_id: before.ctx.review_context_id,
      acknowledged_finding_ids: [],
    },
    { 'If-Match': '"' + before.branch.branch_version + '"' },
  )
  const { scene } = await snapshot()
  assert.equal(scene.entities.filter((e) => e.kind === 'tree').length, 8)
  assert.equal(
    scene.entities.find((e) => e.kind === 'utility').vertical.z_min_m,
    null,
  )
  return scene
}
async function upload(name) {
  const bytes = readFileSync('fixtures/requirements/' + name)
  await page.getByLabel('원본 파일', { exact: true }).setInputFiles({
    name: '조경 요구서.dxf',
    mimeType: 'image/vnd.dxf',
    buffer: bytes,
  })
  await page.getByLabel('합성 시연 자료').check()
  const created = page.waitForResponse(
    (r) =>
      r.request().method() === 'POST' && r.url().endsWith('/uploads/finalize'),
  )
  await button('업로드 및 반입').click()
  const source = await (await created).json()
  assert.equal(source.sha256, hash(bytes))
  await page.waitForURL(
    (u) => u.searchParams.get('source') === source.source_version_id,
  )
  await page
    .locator('[data-testid=import-job][data-status=succeeded]')
    .waitFor({ timeout: 90000 })
  report.documents.push({
    fixture: name,
    id: source.source_version_id,
    sha256: source.sha256,
  })
  return source.source_version_id
}
async function extract(ids, mode = 'replay') {
  const checkboxes = page.locator('input[data-source-id]')
  await checkboxes.first().waitFor()
  for (const checkbox of await checkboxes.all())
    await checkbox.setChecked(
      ids.includes(await checkbox.getAttribute('data-source-id')),
    )
  await page.getByRole('combobox', { name: /추출 방식/ }).selectOption(mode)
  const started = page.waitForResponse(
    (r) =>
      r.request().method() === 'POST' &&
      r.url().endsWith('/requirement-extractions'),
  )
  await button('추출 시작').click()
  const response = await started
  assert.equal(response.status(), 202)
  const job = (await response.json()).job_id
  await page.waitForFunction(
    (id) =>
      document.querySelector('select[aria-label="추출 실행 선택"]')?.value ===
        id || new URL(location.href).searchParams.get('run') === id,
    job,
  )
  await page
    .locator('[data-testid=extraction-job][data-status=succeeded]')
    .waitFor({ timeout: 75000 })
  const result = await get('/requirement-extractions/' + job)
  assert.equal(result.fingerprint.execution_mode, mode)
  const usage = await get('/jobs/' + job + '/ai-usage')
  assert.equal(usage.mode, mode)
  assert.equal(usage.state, 'no_record')
  await page
    .getByTestId('ai-usage')
    .getByText(/실행 모드·사용량/)
    .waitFor()
  assert.deepEqual([...result.source_version_ids].sort(), [...ids].sort())
  const candidates = await Promise.all(
    result.requirement_candidate_ids.map((cid) =>
      get('/requirement-candidates/' + cid),
    ),
  )
  await page
    .locator(
      '[data-candidate-id="' + candidates[0].requirement_candidate_id + '"]',
    )
    .waitFor()
  report.runs.push({
    job,
    accounting: usage.state,
    ...result.fingerprint,
    inputs: ids,
    candidates: candidates.length,
  })
  return candidates
}
const row = (c) =>
  page.locator('[data-candidate-id="' + c.requirement_candidate_id + '"]')
const measured = (cs, key, value) =>
  cs.find((c) =>
    c.requirement.values.some((v) => v.key === key && v.value === value),
  )
async function inspectEvidence(card, id, source, phrase) {
  const popup = context.waitForEvent('page')
  await card
    .getByRole('link', { name: '원문 근거 1', exact: true })
    .first()
    .click()
  const viewer = await popup
  await viewer
    .getByTestId('evidence-anchor')
    .getByText(phrase, { exact: false })
    .waitFor()
  assert.equal(new URL(viewer.url()).searchParams.get('evidence'), id)
  const anchor = await get('/evidence/' + id)
  assert.equal(anchor.source_version_id, source)
  assert.equal(anchor.locator, '30')
  await viewer.close()
}
async function decide(
  c,
  action,
  note,
  { include = false, replace, text } = {},
) {
  const card = row(c)
  if (replace) await card.getByLabel('대체할 기존 요구').selectOption(replace)
  if (text) await card.getByLabel('요구 문장').fill(text)
  await card.getByLabel('검토 사유').fill(note)
  const finished = page.waitForResponse(
    (r) =>
      r.url().endsWith('/' + c.requirement_candidate_id + '/review') &&
      r.request().method() === 'PUT',
  )
  await card.getByRole('button', { name: action, exact: true }).click()
  const resp = await finished
  assert.equal(resp.status(), 200, JSON.stringify(await resp.json()))
  const decision = await resp.json()
  if (include)
    await card.locator('[data-review-id="' + decision.review_id + '"]').check()
  return decision
}
async function publish(reason) {
  await page.getByLabel('발행 사유', { exact: true }).fill(reason)
  const [resp] = await Promise.all([
    page.waitForResponse(
      (r) =>
        r.request().method() === 'POST' &&
        r.url().endsWith('/requirement-sets'),
    ),
    button('승인 요구 발행').click(),
  ])
  assert.equal(resp.status(), 201, JSON.stringify(await resp.json()))
  const set = await resp.json(),
    id = set.requirement_set_version_id
  await page
    .locator('[data-testid=published-version][data-version-id="' + id + '"]')
    .waitFor()
  const { ctx } = await snapshot()
  assert.equal(ctx.requirement_set_version_id, id)
  report.versions.push({
    context: ctx.review_context_id,
    id,
    previous: set.previous_set_version_id,
    decisionIds: set.review_ids,
    reason,
  })
  return set
}
async function runGenerationAcceptance(scene) {
  const revision = await upload('brief-revised.dxf')
  await page.getByRole('link', { name: '배치 스튜디오', exact: true }).click()
  await page.getByRole('link', { name: '요구사항 검수', exact: true }).click()
  const reviewed = await extract([revision])
  const width = measured(reviewed, 'min_width', 1.8),
    trees = measured(reviewed, 'retained_tree_count', 8)
  assert.ok(width && trees)
  await decide(width, '승인', '대안 비교의 합성 최소 폭', { include: true })
  await decide(trees, '승인', '수목 8주 유지', { include: true })
  await publish('대안 비교에 적용할 합성 도면의 요구 확정')
  assert.deepEqual((await snapshot()).scene, scene)
  const { verifyGeneration } = await import('./generation-acceptance.mjs')
  await verifyGeneration({
    page,
    project,
    get,
    snapshot,
    dir,
    browser: browser.version(),
  })
}
async function runRequirementsAcceptance(scene) {
  const draft = await upload('brief-draft.dxf'),
    revision = await upload('brief-revised.dxf')
  assert.notEqual(draft, revision)
  await page.getByRole('link', { name: '배치 스튜디오', exact: true }).click()
  await page.getByRole('link', { name: '요구사항 검수', exact: true }).click()
  const initial = await snapshot()
  console.log('Reviewing draft from its exact source version')
  const first = await extract([draft])
  const widthA = measured(first, 'min_width', 1.5),
    tree = measured(first, 'retained_tree_count', 8),
    pipe = measured(first, 'pipe_depth', null)
  assert.ok(widthA && tree && pipe)
  await inspectEvidence(row(widthA), widthA.evidence_ids[0], draft, '1.5m')
  await decide(widthA, '승인', '초안의 구간과 최소 폭 확인', { include: true })
  await decide(tree, '승인', '기존 수목 수량 대조', {
    include: true,
    text: '기존 수목 8개를 유지한다.',
  })
  await decide(pipe, '보류', '현장 측량 후 관로 깊이 확인')
  assert.deepEqual(await snapshot(), initial)
  const setA = await publish('초안의 보행 폭과 기존 수목 유지 확정')
  assert.equal(setA.requirements.length, 2)
  if (spatial) await spatial.draftSpatial(context, report.versions[0].context)
  const revised = await extract([revision])
  const widthB = measured(revised, 'min_width', 1.8)
  assert.ok(widthB && !measured(revised, 'min_width', 1.5))
  await inspectEvidence(row(widthB), widthB.evidence_ids[0], revision, '1.8m')
  const baseline = await snapshot()
  console.log(
    'Reviewing two cited competing widths and recording the replacement',
  )
  const both = await extract([draft, revision])
  const old = measured(both, 'min_width', 1.5),
    next = measured(both, 'min_width', 1.8)
  assert.ok(old.conflict_candidate_ids.includes(next.requirement_candidate_id))
  assert.ok(next.conflict_candidate_ids.includes(old.requirement_candidate_id))
  await inspectEvidence(row(old), old.evidence_ids[0], draft, '1.5m')
  await inspectEvidence(row(next), next.evidence_ids[0], revision, '1.8m')
  await row(next).scrollIntoViewIfNeeded()
  await page.screenshot({ path: dir + '/requirement-conflict.png' })
  await decide(old, '거절', '동일 구간의 개정본을 채택')
  await decide(next, '승인', '개정본의 1.8m 이상으로 초안의 1.5m 결정을 대체', {
    include: true,
    replace: widthA.requirement.requirement_id,
  })
  assert.deepEqual(await snapshot(), baseline)
  const setB = await publish('같은 구간의 최소 폭 1.8m를 승인')
  assert.equal(setB.requirements.length, 2)
  assert.ok(
    setB.requirements.some(
      (r) => r.supersedes_requirement_id === widthA.requirement.requirement_id,
    ),
  )
  assert.deepEqual(
    setA,
    await get('/requirement-sets/' + setA.requirement_set_version_id),
  )
  await page.reload()
  await page
    .getByRole('combobox', { name: /요구사항 버전/ })
    .selectOption(setA.requirement_set_version_id)
  const historical = page.locator(
    '[data-testid=published-version][data-version-id="' +
      setA.requirement_set_version_id +
      '"]',
  )
  await historical.waitFor()
  await inspectEvidence(historical, widthA.evidence_ids[0], draft, '1.5m')
  await page.getByRole('link', { name: '배치 스튜디오', exact: true }).click()
  await page.locator('[data-testid=plan] canvas').first().waitFor()
  await page.locator('[data-testid=model] canvas').waitFor()
  assert.deepEqual((await snapshot()).scene, scene)
  report.scene = {
    revision: scene.scene_revision_id,
    entities: scene.entities.length,
    trees: 8,
    pipeDepth: 'unknown',
    sha256: hash(JSON.stringify(scene)),
  }
  writeFileSync(
    dir + '/requirements-browser.json',
    JSON.stringify(report, null, 2) + '\n',
  )
  if (spatial) await spatial.finishSpatial(context, snapshot, request)
  console.log(
    'Passed Korean requirement review',
    project,
    setA.requirement_set_version_id,
    setB.requirement_set_version_id,
  )
}
try {
  await page.goto('/')
  await page
    .getByLabel('프로젝트 이름', { exact: true })
    .fill('첫날 요구 검수 QA ' + randomUUID().slice(0, 8))
  await button('프로젝트 만들기').click()
  await page.waitForURL((u) => u.searchParams.has('project'))
  project = new URL(page.url()).searchParams.get('project')
  report.project = project
  const scene = await seedDesign()
  await page.reload()
  await page.getByRole('link', { name: '자료 반입', exact: true }).click()
  if (generation) await runGenerationAcceptance(scene)
  else await runRequirementsAcceptance(scene)
} catch (err) {
  await page
    .screenshot({ path: dir + '/requirements-failure.png' })
    .catch(() => {})
  console.error(
    'Browser feedback:',
    (await page.locator('[role=alert]').allTextContents())
      .join(' ')
      .slice(0, 400),
  )
  throw err
} finally {
  await browser.close()
}
