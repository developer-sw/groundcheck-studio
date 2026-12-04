import assert from 'node:assert/strict'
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
  viewport: { width: 1520, height: 1020 },
})
const page = await context.newPage()
context.setDefaultTimeout(25000)
const button = (name) => page.getByRole('button', { name, exact: true })
const evidence = { browser: browser.version(), checks: [] }
let project
async function api(method, path, data, headers = {}) {
  const res = await context.request.fetch(
    '/api/v1/projects/' + project + path,
    { method, data, headers: { 'Idempotency-Key': randomUUID(), ...headers } },
  )
  assert.ok(
    res.ok(),
    path + ' ' + res.status() + ' ' + (await res.text()).slice(0, 320),
  )
  return res.json()
}
const get = (path) => api('GET', path)
async function create() {
  await page.goto('/')
  await page
    .getByLabel('프로젝트 이름', { exact: true })
    .fill('최종 조건 비교 QA ' + randomUUID().slice(0, 8))
  await button('프로젝트 만들기').click()
  await page.waitForURL((u) => u.searchParams.has('project'))
  project = new URL(page.url()).searchParams.get('project')
  assert.match(project, /^[0-9a-f-]{36}$/)
  const b = await get('/branches/branch_main')
  const original = await get('/scenes/' + b.head_revision_id)
  assert.deepEqual(original.entities, [])
  const trees = JSON.parse(readFileSync('fixtures/demo_bundle.json', 'utf8'))
    .scene.entities.filter((e) => e.kind === 'tree')
    .slice(0, 2)
  const change = await api('POST', '/change-sets', {
    project_id: project,
    branch_id: 'branch_main',
    change_set_id: randomUUID(),
    base_scene_revision_id: b.head_revision_id,
    base_review_context_id: b.active_review_context_id,
    origin: 'manual',
    commands: trees.map((entity) => ({
      type: 'add_entity',
      entity,
      requirement_ids: [],
    })),
    evidence_ids: [],
    reason: '서로 다른 합성 수목 범위 확인',
  })
  const preview = await api(
    'POST',
    '/change-sets/' + change.change_set_id + '/preview',
  )
  const receipt = await api(
    'POST',
    '/branches/branch_main/change-sets/' + change.change_set_id + '/apply',
    {
      preview_id: preview.preview_id,
      payload_sha256: preview.payload_sha256,
      candidate_sha256: preview.candidate_sha256,
      base_review_context_id: b.active_review_context_id,
      acknowledged_finding_ids: [],
    },
    { 'If-Match': '"' + b.branch_version + '"' },
  )
  await page.getByRole('link', { name: '자료 반입', exact: true }).click()
  return {
    trees: trees.map((e) => e.entity_id),
    scene: receipt.scene_revision_id,
  }
}
async function upload(file) {
  const f = page.getByLabel('원본 파일', { exact: true })
  await f.setInputFiles({
    name: '보행·수목 조건.dxf',
    mimeType: 'image/vnd.dxf',
    buffer: readFileSync('fixtures/requirements/' + file),
  })
  await page.getByLabel('합성 시연 자료').check()
  const [reply] = await Promise.all([
    page.waitForResponse(
      (r) =>
        r.url().endsWith('/uploads/finalize') &&
        r.request().method() === 'POST',
    ),
    button('업로드 및 반입').click(),
  ])
  const source = await reply.json()
  await page.waitForURL(
    (u) => u.searchParams.get('source') === source.source_version_id,
  )
  await page
    .locator('[data-testid=import-job][data-status=succeeded]')
    .waitFor({ timeout: 90000 })
  return source.source_version_id
}
async function extract(sourceIds) {
  await page.goto('/?' + new URLSearchParams({ project, view: 'requirements' }))
  for (const id of sourceIds)
    await page.locator('[data-source-id="' + id + '"]').check()
  await page.getByLabel('추출 방식', { exact: true }).selectOption('replay')
  const [resp] = await Promise.all([
    page.waitForResponse(
      (r) =>
        r.url().endsWith('/requirement-extractions') &&
        r.request().method() === 'POST',
    ),
    button('추출 시작').click(),
  ])
  const job = (await resp.json()).job_id
  await page.waitForURL((u) => u.searchParams.get('run') === job)
  await page
    .locator('[data-testid=extraction-job][data-status=succeeded]')
    .waitFor({ timeout: 75000 })
  const run = await get('/requirement-extractions/' + job)
  const rows = await Promise.all(
    run.requirement_candidate_ids.map((id) =>
      get('/requirement-candidates/' + id),
    ),
  )
  await card(rows[0]).waitFor()
  return rows
}
const card = (c) =>
  page.locator('[data-candidate-id="' + c.requirement_candidate_id + '"]')
const checkbox = (d) => page.locator('[data-review-id="' + d.review_id + '"]')
const basket = () => page.getByTestId('publish-condition-check')
function observedPair(lower, upper, expected) {
  const measure = (d) => {
    const v = d.requirement.values[0]
    assert.ok(v.unit === 'm' || v.unit === 'mm')
    return {
      reviewId: d.review_id,
      requirementId: d.requirement.requirement_id,
      amount: v.value,
      unit: v.unit,
      operator: v.operator ?? (v.key.startsWith('min_') ? 'gte' : 'lte'),
      metres: v.value * (v.unit === 'mm' ? 0.001 : 1),
    }
  }
  const pair = [measure(lower), measure(upper)]
  assert.deepEqual(
    pair.map((v) => v.metres),
    expected,
  )
  return pair
}
async function approve(c, note) {
  const section = card(c)
  await section.getByLabel('검토 사유', { exact: true }).fill(note)
  const [res] = await Promise.all([
    page.waitForResponse(
      (r) =>
        r.request().method() === 'PUT' &&
        r.url().endsWith(c.requirement_candidate_id + '/review'),
    ),
    section.getByRole('button', { name: '승인', exact: true }).click(),
  ])
  assert.equal(res.status(), 200, await res.text())
  return res.json()
}
async function check(container, kind, against) {
  if (kind === 'clear')
    await container.locator('[data-comparison=clear]').waitFor()
  else
    await container
      .locator(
        '[data-conflict-kind="' +
          kind +
          '"]' +
          (against ? '[data-against="' + against + '"]' : ''),
      )
      .first()
      .waitFor()
}
async function cannotPublish(decisions, kind) {
  await check(basket(), kind)
  await page
    .getByLabel('발행 사유', { exact: true })
    .fill('충돌이 있는 조합 확인')
  assert.equal(await button('승인 요구 발행').isDisabled(), true)
  const b = await get('/branches/branch_main')
  const res = await context.request.post(
    '/api/v1/projects/' + project + '/requirement-sets',
    {
      headers: {
        'Idempotency-Key': randomUUID(),
        'If-Match': '"' + b.branch_version + '"',
      },
      data: {
        base_review_context_id: b.active_review_context_id,
        items: decisions.map((d) => d.requirement),
        review_ids: decisions.map((d) => d.review_id),
        reason: '충돌 조합 거부 검증',
      },
    },
  )
  assert.equal(res.status(), 409, await res.text())
  assert.deepEqual(await get('/branches/branch_main'), b)
  return (await res.json()).code
}
async function publish(reason) {
  await check(basket(), 'clear')
  await page.getByLabel('발행 사유', { exact: true }).fill(reason)
  const [res] = await Promise.all([
    page.waitForResponse(
      (r) =>
        r.request().method() === 'POST' &&
        r.url().endsWith('/requirement-sets'),
    ),
    button('승인 요구 발행').click(),
  ])
  assert.equal(res.status(), 201, await res.text())
  const v = await res.json()
  await page
    .locator('[data-version-id="' + v.requirement_set_version_id + '"]')
    .waitFor()
  return v
}
async function scope(c, id, checked) {
  const details = card(c)
    .locator('details')
    .filter({ has: page.locator('summary', { hasText: '적용 범위' }) })
  if (!(await details.evaluate((e) => e.open)))
    await details.locator('summary').click()
  await details
    .getByRole('checkbox', { name: new RegExp(id) })
    .setChecked(checked)
}
try {
  const { trees, scene } = await create()
  evidence.project = project
  evidence.scene = scene
  const draft = await upload('brief-draft.dxf'),
    revision = await upload('brief-revised.dxf')
  const both = await extract([draft, revision])
  const width = (rows, n) =>
    rows.find((c) =>
      c.requirement.values.some((v) => v.key === 'min_width' && v.value === n),
    )
  const a = width(both, 1.5),
    b = width(both, 1.8)
  const tree = both.find((c) => c.requirement.topic === '유지')
  assert.ok(a.conflict_candidate_ids.includes(b.requirement_candidate_id))
  await card(b).getByText('추출 당시 충돌 후보', { exact: true }).waitFor()
  const approvedA = await approve(a, '초안 하한 1.5m 검토'),
    approvedB = await approve(b, '개정 하한 1.8m 검토')
  await checkbox(approvedA).check()
  await checkbox(approvedB).check()
  evidence.checks.push({
    case: 'competing revisions',
    server: await cannotPublish([approvedA, approvedB], 'version_choice'),
  })
  await checkbox(approvedB).uncheck()
  await scope(tree, trees[0], true)
  const keep = await approve(tree, '첫 번째 합성 수목을 유지하도록 범위를 확정')
  await checkbox(keep).check()
  const first = await publish('초안 하한 1.5m와 첫 번째 수목 유지')
  const revised = await extract([revision]),
    upper = width(revised, 1.8),
    remove = revised.find((c) => c.requirement.topic === '유지')
  const form = card(upper),
    assessment = form.getByTestId('final-condition-check')
  await check(assessment, 'version_choice', 'active_requirement')
  await form
    .getByLabel('요구 문장', { exact: true })
    .fill('검토 상한 1.2 m 이하')
  await form.getByLabel('값 1 항목', { exact: true }).fill('max_width')
  await form.getByLabel('값 1 경계', { exact: true }).selectOption('lte')
  await form.getByLabel('값 1 단위', { exact: true }).selectOption('mm')
  await form.getByLabel('값 1 입력', { exact: true }).fill('1200')
  await check(assessment, 'incompatible', 'active_requirement')
  const impossible = await approve(upper, '기존 하한과 검토 상한의 불일치 확인')
  await checkbox(impossible).check()
  evidence.checks.push({
    case: '1500mm minimum vs 1200mm maximum',
    server: await cannotPublish([impossible], 'incompatible'),
  })
  await form.getByLabel('값 1 입력', { exact: true }).fill('1800')
  await form
    .getByLabel('요구 문장', { exact: true })
    .fill('검토 상한 1.8 m 이하')
  await check(assessment, 'clear')
  evidence.checks.push({
    case: '1.5m minimum and 1800mm maximum',
    compatible: true,
  })
  await form.getByLabel('값 1 입력', { exact: true }).fill('1500')
  await form.getByLabel('값 1 경계', { exact: true }).selectOption('lt')
  await form
    .getByLabel('요구 문장', { exact: true })
    .fill('검토 상한 1.5 m 미만')
  await check(assessment, 'incompatible', 'active_requirement')
  await form.getByLabel('값 1 경계', { exact: true }).selectOption('lte')
  await form
    .getByLabel('요구 문장', { exact: true })
    .fill('검토 상한 1.5 m 이하')
  await check(assessment, 'clear')
  const exact = await approve(upper, '공통 경계 1.5m를 양쪽에 포함')
  await checkbox(exact).check()
  evidence.checks.push({
    case: 'equal boundary',
    exclusive: 'incompatible',
    inclusive: 'compatible',
  })
  const r = card(remove)
  await r.getByLabel('요구 문장', { exact: true }).fill('지정 수목 삭제')
  await r.getByLabel('주제', { exact: true }).fill('삭제')
  await r.getByRole('button', { name: '값 삭제', exact: true }).click()
  await scope(remove, trees[0], true)
  await check(
    r.getByTestId('final-condition-check'),
    'incompatible',
    'active_requirement',
  )
  const sameTree = await approve(
    remove,
    '합성 검토자 수정 · 동일 수목 유지와 삭제를 대조',
  )
  await checkbox(sameTree).check()
  evidence.checks.push({
    case: 'keep/remove same tree',
    server: await cannotPublish([sameTree, exact], 'incompatible'),
  })
  await basket().scrollIntoViewIfNeeded()
  await page.screenshot({ path: output + '/reviewed-conflicts.png' })
  await scope(remove, trees[0], false)
  await scope(remove, trees[1], true)
  await check(r.getByTestId('final-condition-check'), 'clear')
  const distinct = await approve(remove, '삭제 범위를 두 번째 합성 수목에 한정')
  await checkbox(distinct).check()
  await form.getByLabel('값 1 입력', { exact: true }).fill('1800')
  await form
    .getByLabel('요구 문장', { exact: true })
    .fill('검토 상한 1.8 m 이하')
  const allowedUpper = await approve(upper, '최소 1.5m에서 최대 1.8m까지 허용')
  await checkbox(allowedUpper).check()
  const second = await publish('양립 가능한 보행 폭 경계와 다른 수목 범위 확정')
  evidence.checks.push({
    case: 'minimum 1.5m and maximum 1.8m',
    observed: observedPair(approvedA, allowedUpper, [1.5, 1.8]),
    published: second.requirement_set_version_id,
  })
  assert.ok(
    second.requirements.some(
      (v) => v.requirement_id === keep.requirement.requirement_id,
    ),
  )
  assert.ok(
    second.requirements.some(
      (v) => v.requirement_id === distinct.requirement.requirement_id,
    ),
  )
  assert.equal(second.requirements.length, 4)
  evidence.checks.push({
    case: 'keep/remove disjoint tree scopes',
    scopes: [
      keep.requirement.scope_entity_ids,
      distinct.requirement.scope_entity_ids,
    ],
    published: second.requirement_set_version_id,
  })
  await r.locator('summary').filter({ hasText: '후보 결정 이력' }).click()
  await r
    .locator('[data-decision-id="' + sameTree.review_id + '"]')
    .getByText('합성 검토자 수정 · 동일 수목 유지와 삭제를 대조', {
      exact: true,
    })
    .waitFor()
  // These two raw candidates still point to each other as extraction-time
  // conflicts. Their reviewed bounds on a separate walkway are authoritative.
  const repeat = await extract([draft, revision]),
    lo = width(repeat, 1.8),
    hi = width(repeat, 1.5)
  assert.ok(hi.conflict_candidate_ids.includes(lo.requirement_candidate_id))
  const lowerCard = card(lo),
    upperCard = card(hi)
  await lowerCard.getByLabel('대상', { exact: true }).fill('동문 보행로')
  await lowerCard
    .getByLabel('요구 문장', { exact: true })
    .fill('동문 보행로 폭 1.8m 이상')
  const lower18 = await approve(lo, '동문 보행로의 하한을 검토')
  await checkbox(lower18).check()
  await upperCard.getByLabel('대상', { exact: true }).fill('동문 보행로')
  await upperCard
    .getByLabel('요구 문장', { exact: true })
    .fill('동문 보행로 폭 1.5m 이하')
  await upperCard.getByLabel('값 1 항목', { exact: true }).fill('max_width')
  await upperCard.getByLabel('값 1 경계', { exact: true }).selectOption('lte')
  await upperCard.getByLabel('값 1 단위', { exact: true }).selectOption('mm')
  await upperCard.getByLabel('값 1 입력', { exact: true }).fill('1500')
  await check(
    upperCard.getByTestId('final-condition-check'),
    'incompatible',
    'candidate',
  )
  const upper15 = await approve(hi, '하한보다 낮은 상한은 발행할 수 없음')
  await checkbox(upper15).check()
  evidence.checks.push({
    case: 'minimum 1.8m and maximum 1.5m',
    observed: observedPair(lower18, upper15, [1.8, 1.5]),
    server: await cannotPublish([lower18, upper15], 'incompatible'),
  })
  await page
    .locator('section.req-section')
    .filter({ has: basket() })
    .screenshot({ path: output + '/reviewed-conflicts.png' })
  await upperCard.getByLabel('값 1 입력', { exact: true }).fill('1800')
  await upperCard
    .getByLabel('요구 문장', { exact: true })
    .fill('동문 보행로 폭 1.8m 이하')
  await check(upperCard.getByTestId('final-condition-check'), 'clear')
  await upperCard.getByText('추출 당시 충돌 후보', { exact: true }).waitFor()
  const upper18 = await approve(
    hi,
    '동문 보행로의 상한을 1.8m로 수정해 공동 경계를 허용',
  )
  await checkbox(upper18).check()
  const third = await publish('동문 보행로 하한 1.8m 및 상한 1.8m 확정')
  assert.equal(third.requirements.length, 6)
  for (const decision of [lower18, upper18])
    assert.ok(third.review_ids.includes(decision.review_id))
  evidence.checks.push({
    case: 'minimum 1.8m and maximum 1.8m',
    observed: observedPair(lower18, upper18, [1.8, 1.8]),
    published: third.requirement_set_version_id,
    originalWarning: hi.conflict_candidate_ids,
    correctedCandidate: hi.requirement_candidate_id,
  })
  assert.deepEqual(
    await get('/requirement-sets/' + third.requirement_set_version_id),
    third,
  )
  const currentVersion = page.locator(
    '[data-version-id="' + third.requirement_set_version_id + '"]',
  )
  const publishedLower = currentVersion
    .locator('.req-archive-item')
    .filter({ hasText: '동문 보행로 폭 1.8m 이상' })
    .first()
  const finalPopup = context.waitForEvent('page')
  await publishedLower
    .getByRole('link', { name: '원문 근거 1', exact: true })
    .first()
    .click()
  const finalViewer = await finalPopup
  await finalViewer
    .getByTestId('evidence-anchor')
    .getByText('1.8m', { exact: false })
    .waitFor()
  const finalAnchor = await get(
    '/evidence/' + new URL(finalViewer.url()).searchParams.get('evidence'),
  )
  assert.equal(finalAnchor.source_version_id, revision)
  assert.equal(finalAnchor.locator, '30')
  await finalViewer.close()
  await page
    .getByLabel('요구사항 버전', { exact: true })
    .selectOption(first.requirement_set_version_id)
  await page.reload()
  const historical = page.locator(
    '[data-version-id="' + first.requirement_set_version_id + '"]',
  )
  await historical.getByText('과거 버전', { exact: true }).waitFor()
  const old = historical
    .locator('.req-archive-item')
    .filter({ hasText: approvedA.requirement.text })
    .first()
  const popup = context.waitForEvent('page')
  await old
    .getByRole('link', { name: '원문 근거 1', exact: true })
    .first()
    .click()
  const viewer = await popup
  await viewer
    .getByTestId('evidence-anchor')
    .getByText('1.5m', { exact: false })
    .waitFor()
  const historicalAnchor = await get(
    '/evidence/' + new URL(viewer.url()).searchParams.get('evidence'),
  )
  assert.equal(historicalAnchor.source_version_id, draft)
  assert.equal(historicalAnchor.locator, '30')
  evidence.anchors = { current: finalAnchor, historical: historicalAnchor }
  assert.deepEqual(
    await get('/requirement-sets/' + first.requirement_set_version_id),
    first,
  )
  assert.equal((await get('/branches/branch_main')).head_revision_id, scene)
  evidence.versions = [
    first.requirement_set_version_id,
    second.requirement_set_version_id,
    third.requirement_set_version_id,
  ]
  evidence.historyVerified = true
  writeFileSync(
    output + '/reviewed-conflicts.json',
    JSON.stringify(evidence, null, 2) + '\n',
  )
  console.log(JSON.stringify(evidence))
} catch (e) {
  await page
    .screenshot({ path: output + '/reviewed-conflicts-failure.png' })
    .catch(() => {})
  console.error(
    'Current project',
    project,
    'UI feedback',
    await page.locator('[role=alert]').allTextContents(),
  )
  throw e
} finally {
  await browser.close()
}
