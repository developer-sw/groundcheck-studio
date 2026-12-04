import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const output = '.local/acceptance'
mkdirSync(output, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL: 'http://127.0.0.1:5173',
  viewport: { width: 1620, height: 1060 },
})
const page = await context.newPage()
page.setDefaultTimeout(25000)
const panel = page.getByTestId('proposal-panel')
const model = page.getByTestId('model')
const mainBranch = '/branches/branch_main'
const report = {
  browser: browser.version(),
  mode: 'local_rules',
  route: [],
  trees: [],
}
const button = (scope, name) => scope.getByRole('button', { name, exact: true })
const property = (entity, key) =>
  entity.properties.find((p) => p.key === key)?.value ?? null
const object = (scene, id) => scene.entities.find((e) => e.entity_id === id)
const same = (actual, expected) =>
  assert.ok(Math.abs(actual - expected) < 0.001, actual + ' vs ' + expected)
const isPreview = (r) =>
  r.request().method() === 'POST' &&
  /\/change-sets\/[^/]+\/preview$/.test(r.url())
const isApply = (r) =>
  r.request().method() === 'POST' && r.url().endsWith('/apply')

async function api(path, data, headers = {}) {
  const res = await context.request.fetch(
    '/api/v1/projects/' + report.project + path,
    {
      method: data === undefined ? 'GET' : 'POST',
      data,
      headers: { 'Idempotency-Key': randomUUID(), ...headers },
    },
  )
  const doc = await res.json()
  assert.ok(res.ok(), path + ' ' + res.status() + ' ' + (doc.code ?? ''))
  return doc
}
async function head() {
  const branch = await api(mainBranch)
  return { branch, scene: await api('/scenes/' + branch.head_revision_id) }
}
async function seed() {
  await page.goto('/')
  await page
    .getByLabel('프로젝트 이름', { exact: true })
    .fill('자연어 치수 의미 QA ' + randomUUID().slice(0, 8))
  await button(page, '프로젝트 만들기').click()
  await page.waitForURL((u) => u.searchParams.has('project'))
  report.project = new URL(page.url()).searchParams.get('project')
  assert.match(report.project, /^[0-9a-f-]{36}$/)
  const { branch, scene } = await head()
  assert.deepEqual(scene.entities, [])
  const fixture = JSON.parse(
    readFileSync('fixtures/demo_bundle.json', 'utf8'),
  ).scene
  const entities = ['route_main', 'tree_001', 'tree_002'].map((id) =>
    structuredClone(object(fixture, id)),
  )
  entities[2].vertical = {
    status: 'unknown',
    z_min_m: null,
    z_max_m: null,
    note: '시험용 표고 미확인',
  }
  const change = await api('/change-sets', {
    project_id: report.project,
    branch_id: branch.branch_id,
    origin: 'manual',
    change_set_id: randomUUID(),
    base_scene_revision_id: branch.head_revision_id,
    base_review_context_id: branch.active_review_context_id,
    evidence_ids: [],
    reason: '합성 경로와 표고 조건이 다른 두 수목의 치수 검토',
    commands: entities.map((entity) => ({
      type: 'add_entity',
      entity,
      requirement_ids: [],
    })),
  })
  const path = '/change-sets/' + change.change_set_id
  const preview = await api(path + '/preview', {})
  await api(
    mainBranch + path + '/apply',
    {
      preview_id: preview.preview_id,
      payload_sha256: preview.payload_sha256,
      candidate_sha256: preview.candidate_sha256,
      base_review_context_id: branch.active_review_context_id,
      acknowledged_finding_ids: [],
    },
    { 'If-Match': '"' + branch.branch_version + '"' },
  )
  const seeded = await head()
  assert.deepEqual(seeded.scene.entities, entities)
  assert.equal(property(entities[0], 'width_m'), 1.5)
  return seeded
}
async function openEditor(id) {
  await page.goto(
    '/?' + new URLSearchParams({ project: report.project, entity: id }),
  )
  await page
    .locator('.object[data-entity-id="' + id + '"][aria-pressed=true]')
    .waitFor()
  await button(page, '자연어 장면 편집').click()
  await panel
    .getByLabel('실행 방식', { exact: true })
    .selectOption('local_rules')
}
async function ask(text) {
  await panel.getByLabel('편집 요청', { exact: true }).fill(text)
  const loaded = page.waitForResponse(
    (r) =>
      r.request().method() === 'GET' &&
      /\/proposals\/[^/?]+$/.test(r.url()) &&
      r.status() === 200,
  )
  await button(panel, '제안 만들기').click()
  const doc = await (await loaded).json()
  await page
    .locator(
      '[data-testid=proposal-result][data-proposal-id="' +
        doc.proposal_id +
        '"]',
    )
    .waitFor()
  assert.equal(doc.fingerprint.execution_mode, 'local_rules')
  return doc
}
async function displayed(id, revision) {
  await page
    .locator(
      '[data-testid=plan][data-scene-revision-id="' + revision + '"] canvas',
    )
    .first()
    .waitFor()
  await page
    .locator(
      '[data-testid=model][data-selected="' +
        id +
        '"][data-scene-revision-id="' +
        revision +
        '"] canvas',
    )
    .waitFor()
}
async function measure(id, revision) {
  await displayed(id, revision)
  const mark = model.locator(
    '.map-caption[data-measured-revision="' + revision + '"]',
  )
  await mark.waitFor({ state: 'attached' })
  const trace = await mark.evaluate((el) => ({
    minimum: el.dataset.meshMinXyz,
    maximum: el.dataset.meshMaxXyz,
    screenBase: el.dataset.baseScreenXy,
    screenTop: el.dataset.topScreenXy,
  }))
  for (const k of Object.keys(trace)) {
    assert.ok(trace[k], k + ' must come from the rendered Three.js group')
    trace[k] = trace[k].split(',').map(Number)
    assert.ok(trace[k].every(Number.isFinite))
  }
  assert.equal(trace.minimum.length, 3)
  assert.equal(trace.maximum.length, 3)
  const [dx, dy, dz] = trace.maximum.map((v, i) => v - trace.minimum[i])
  return {
    revision,
    ...trace,
    height: dz,
    radii: [dx / 2, dy / 2],
    center: trace.minimum.map((v, i) => (v + trace.maximum[i]) / 2),
    screenHeight: Math.hypot(
      ...trace.screenTop.map((v, i) => v - trace.screenBase[i]),
    ),
  }
}
function checkTreeMesh(trace, entity, height) {
  if (height !== null) same(trace.height, height)
  assert.ok(trace.height > 0)
  same(trace.minimum[2], entity.vertical.z_min_m ?? 0)
  trace.radii.forEach((r) => assert.ok(r > 0))
  entity.geometry.coordinates.forEach((n, i) => same(trace.center[i], n))
  assert.ok(trace.screenHeight > 1)
}
function dbTree(entity, revision) {
  const results = execFileSync(
    'docker',
    [
      'compose',
      'exec',
      '-T',
      'db',
      'psql',
      '-XAt',
      '-v',
      'ON_ERROR_STOP=1',
      '-U',
      'groundcheck',
      '-d',
      'groundcheck',
      '-v',
      'pid=' + report.project,
      '-v',
      'rev=' + revision,
      '-v',
      'eid=' + entity,
      '-f',
      '-',
    ],
    {
      encoding: 'utf8',
      input: `SELECT jsonb_build_object('version_id',e.version_id,'properties',e.attributes->'properties',
    'vertical',e.attributes->'vertical','xy', ST_AsGeoJSON(e.shape)::jsonb->'coordinates')
    FROM scene_entities s JOIN entity_versions e USING(project_id,entity_id,version_id)
    WHERE s.project_id=:'pid' AND s.scene_revision_id=:'rev' AND s.entity_id=:'eid';`,
    },
  )
  return JSON.parse(results.trim())
}
async function treeCase(id) {
  await openEditor(id)
  const initial = await head()
  const original = object(initial.scene, id)
  assert.equal(property(original, 'height_m'), null)
  assert.equal(property(original, 'canopy_radius_m'), 2)
  const before = await measure(id, initial.branch.head_revision_id)
  const beforeHeight = before.height
  checkTreeMesh(before, original, null)
  const prefix = output + '/proposal-semantics-' + id
  await model.screenshot({ path: prefix + '-before.png' })
  const text = '수고를 7m로 변경해 줘'
  const [proposal, previewResponse] = await Promise.all([
    ask(text),
    page.waitForResponse(isPreview),
  ])
  assert.equal(proposal.outcome, 'change')
  const [edit] = proposal.edits
  assert.deepEqual(
    [edit.entity_id, edit.property_key, edit.before, edit.after, edit.unit],
    [id, 'height_m', null, 7, 'm'],
  )
  assert.equal(previewResponse.status(), 200)
  const preview = await previewResponse.json()
  assert.deepEqual(proposal.candidate_change_set_ids, [preview.change_set_id])
  const candidate = await api('/scenes/' + preview.candidate_scene_revision_id)
  const target = object(candidate, id)
  assert.equal(property(target, 'height_m'), 7)
  assert.deepEqual(
    {
      ...target,
      properties: target.properties.filter((p) => p.key !== 'height_m'),
    },
    original,
  )
  assert.deepEqual(
    candidate.entities.filter((e) => e.entity_id !== id),
    initial.scene.entities.filter((e) => e.entity_id !== id),
  )
  const after = await measure(id, candidate.scene_revision_id)
  checkTreeMesh(after, target, 7)
  before.radii.forEach((r, i) => same(after.radii[i], r))
  const heightNote = page.getByTestId('tree-height-note')
  assert.match(await heightNote.innerText(), /설계 수고 7 m/)
  assert.ok(
    (await heightNote.innerText()).includes(
      original.vertical.status === 'unknown' ? '표고 미확인' : '표고 가정',
    ),
  )
  assert.deepEqual((await head()).branch, initial.branch)
  await model.screenshot({ path: prefix + '-candidate.png' })
  await panel.screenshot({ path: prefix + '-proposal.png' })
  const initialRow = dbTree(id, initial.scene.scene_revision_id)
  const candidateRow = dbTree(id, candidate.scene_revision_id)
  assert.equal(property(initialRow, 'height_m'), null)
  assert.equal(property(candidateRow, 'height_m'), 7)
  assert.deepEqual(candidateRow.vertical, original.vertical)
  assert.deepEqual(candidateRow.xy, original.geometry.coordinates)
  const saved = page.waitForResponse(isApply)
  await button(panel, '미리보기 승인').click()
  const response = await saved
  assert.equal(response.status(), 200)
  const receipt = await response.json()
  assert.equal(receipt.scene_revision_id, candidate.scene_revision_id)
  await page.reload()
  const reloaded = await measure(id, receipt.scene_revision_id)
  checkTreeMesh(reloaded, target, 7)
  assert.deepEqual((await head()).scene, candidate)
  const inverse = page.waitForResponse(isApply)
  await button(page, '최근 변경 되돌리기').click()
  const undo = await inverse
  assert.equal(undo.status(), 200)
  const undoReceipt = await undo.json()
  const restored = await head()
  assert.equal(undoReceipt.scene_revision_id, restored.scene.scene_revision_id)
  assert.deepEqual(restored.scene.entities, initial.scene.entities)
  checkTreeMesh(
    await measure(id, restored.scene.scene_revision_id),
    original,
    beforeHeight,
  )
  assert.deepEqual(dbTree(id, undoReceipt.scene_revision_id), initialRow)
  for (const [scene, entity, height] of [
    [initial.scene, original, beforeHeight],
    [candidate, target, 7],
  ]) {
    await page.goto(
      '/?' +
        new URLSearchParams({
          project: report.project,
          view: 'scene',
          entity: id,
          revision: scene.scene_revision_id,
        }),
    )
    await page.getByRole('heading', { name: '저장된 장면 버전' }).waitFor()
    checkTreeMesh(await measure(id, scene.scene_revision_id), entity, height)
    assert.deepEqual(await api('/scenes/' + scene.scene_revision_id), scene)
  }
  assert.deepEqual(dbTree(id, candidate.scene_revision_id), candidateRow)
  report.trees.push({
    id,
    request: text,
    edit,
    original: before,
    candidate: after,
    reloaded,
    initialRow,
    candidateRow,
    applied: receipt.scene_revision_id,
    undo: undoReceipt.scene_revision_id,
    restoredOriginalEntityVersion: true,
    originalAndAppliedArchiveChecked: true,
  })
}

async function routeCase(text, kind) {
  const id = 'route_main'
  await openEditor(id)
  const before = await head()
  assert.equal(property(object(before.scene, id), 'width_m'), 1.5)
  const result = await ask(text)
  const record = {
    text,
    proposal: result.proposal_id,
    outcome: result.outcome,
    edits: result.edits,
    questions: result.clarification_questions,
    baseScene: before.scene.scene_revision_id,
  }
  if (
    kind === 'negative' ||
    (kind === 'relative' && result.outcome === 'clarification')
  ) {
    assert.ok(
      ['explanation', 'clarification', 'blocked'].includes(result.outcome),
      text + ' ' + JSON.stringify(result.edits),
    )
    assert.deepEqual(result.edits, [])
    assert.deepEqual(result.candidate_change_set_ids, [])
    assert.equal(await button(panel, '미리보기 승인').count(), 0)
    if (kind === 'relative')
      assert.ok(result.clarification_questions.length > 0)
    assert.deepEqual((await head()).branch, before.branch)
  } else {
    const expected = kind === 'absolute' ? 2 : 3.5
    assert.equal(result.outcome, 'change', text + ' ' + result.summary)
    assert.equal(result.edits.length, 1)
    const [edit] = result.edits
    assert.deepEqual(
      [edit.entity_id, edit.property_key, edit.before, edit.after, edit.unit],
      [id, 'width_m', 1.5, expected, 'm'],
    )
    const change = await api(
      '/change-sets/' + result.candidate_change_set_ids[0],
    )
    assert.deepEqual(
      change.commands.map((c) => [c.entity_id, c.property.value]),
      [[id, expected]],
    )
    const row = page.locator(
      '[data-testid=proposal-result][data-proposal-id="' +
        result.proposal_id +
        '"][data-candidate-scene-revision-id]',
    )
    await row.waitFor()
    const candidate = await row.getAttribute('data-candidate-scene-revision-id')
    await displayed(id, candidate)
    assert.equal(
      property(object(await api('/scenes/' + candidate), id), 'width_m'),
      expected,
    )
    assert.deepEqual((await head()).branch, before.branch)
    const saving = page.waitForResponse(isApply)
    await button(panel, '미리보기 승인').click()
    const applied = await saving
    assert.equal(applied.status(), 200)
    assert.equal((await applied.json()).scene_revision_id, candidate)
    assert.equal(
      property(object((await head()).scene, id), 'width_m'),
      expected,
    )
    const restoring = page.waitForResponse(isApply)
    await button(page, '최근 변경 되돌리기').click()
    assert.equal((await restoring).status(), 200)
    assert.deepEqual((await head()).scene.entities, before.scene.entities)
    record.appliedAndUndone = candidate
  }
  await panel.screenshot({
    path: output + '/proposal-semantics-route-' + kind + '.png',
  })
  report.route.push(record)
}

try {
  await seed()
  await routeCase('2m로 바꿔 줘', 'absolute')
  await routeCase('2m로 넓히지 마', 'negative')
  await routeCase('2m 더 늘려 줘', 'relative')
  await treeCase('tree_001')
  await treeCase('tree_002')
  writeFileSync(
    output + '/proposal-semantics.json',
    JSON.stringify(report, null, 2) + '\n',
  )
  console.log(
    'Verified absolute, negative and relative requests, measured 3D tree geometry and PostGIS history.',
    report.project,
  )
} catch (err) {
  await page
    .screenshot({ path: output + '/proposal-semantics-failure.png' })
    .catch(() => {})
  console.error(
    'Acceptance stopped at',
    page.url(),
    (await page.locator('[role=alert]').allTextContents())
      .join(' ')
      .slice(0, 240),
  )
  throw err
} finally {
  await browser.close()
}
