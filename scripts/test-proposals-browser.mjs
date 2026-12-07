import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

// Run independently with a fresh project, or continue the immediately preceding
// E05 acceptance run in CI. Never mutate a shared demo or an arbitrary project.
const output = '.local/acceptance'
if (!process.argv.includes('--from-requirements'))
  execFileSync(process.execPath, ['scripts/test-requirements-browser.mjs'], {
    stdio: 'inherit',
  })
const e05 = JSON.parse(
  readFileSync(output + '/requirements-browser.json', 'utf8'),
)
const project = e05.project
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL: 'http://127.0.0.1:5173',
  viewport: { width: 1640, height: 1100 },
})
context.setDefaultTimeout(25000)
const page = await context.newPage()
const base = '/api/v1/projects/' + project
const studio = '/?project=' + encodeURIComponent(project)
const panel = page.getByTestId('proposal-panel')
const result = page.getByTestId('proposal-result')
const report = {
  browser: browser.version(),
  project,
  extractionMode: e05.mode,
  changes: [],
  liveCalls: 0,
}
const action = (p, name) => p.getByRole('button', { name, exact: true })
const width = (e, key = 'width_m') =>
  e.properties.find((p) => p.key === key)?.value
async function get(path) {
  const response = await context.request.get(base + path)
  assert.equal(response.status(), 200, path)
  return response.json()
}
async function head() {
  const b = await get('/branches/branch_main')
  const c = await get('/contexts/' + b.active_review_context_id)
  const scene = await get('/scenes/' + b.head_revision_id)
  return { b, c, scene }
}
const entity = (scene, id) => scene.entities.find((e) => e.entity_id === id)
const isPreview = (r) =>
  r.request().method() === 'POST' &&
  /\/change-sets\/[^/]+\/preview$/.test(r.url())
const isApply = (r) =>
  r.request().method() === 'POST' && r.url().endsWith('/apply')
async function start(selection) {
  await page.goto(studio + '&entity=' + encodeURIComponent(selection))
  await page
    .locator('.object[data-entity-id="' + selection + '"][aria-pressed=true]')
    .waitFor()
  await action(page, '자연어 장면 편집').click()
  await panel.getByLabel('실행 방식', { exact: true }).selectOption('live')
  await panel.getByTestId('ai-provider').waitFor()
  report.configuredProvider = (await get('/ai-provider')).provider
  await panel
    .getByLabel('실행 방식', { exact: true })
    .selectOption('local_rules')
}
async function ask(text, outcome) {
  await panel.getByLabel('편집 요청', { exact: true }).fill(text)
  const loaded = page.waitForResponse(
    (r) =>
      r.request().method() === 'GET' &&
      /\/proposals\/[^/?]+$/.test(r.url()) &&
      r.status() === 200,
  )
  await action(panel, '제안 만들기').click()
  const proposal = await (await loaded).json()
  assert.equal(
    proposal.outcome,
    outcome,
    JSON.stringify({
      text,
      outcome: proposal.outcome,
      summary: proposal.summary,
      issues: proposal.issues,
    }),
  )
  assert.equal(proposal.fingerprint.execution_mode, 'local_rules')
  assert.equal((await get('/jobs/' + proposal.proposal_id + '/ai-usage')).state, 'no_record')
  await page
    .locator(
      '[data-testid=proposal-result][data-proposal-id="' +
        proposal.proposal_id +
        '"]',
    )
    .waitFor()
  return proposal
}
async function displayed(revision) {
  for (const view of ['plan', 'model']) {
    const el = page.locator(
      '[data-testid=' + view + '][data-scene-revision-id="' + revision + '"]',
    )
    await el.locator('canvas').first().waitFor()
  }
}
async function prepare(text) {
  const [proposal, response] = await Promise.all([
    ask(text, 'change'),
    page.waitForResponse(isPreview),
  ])
  assert.equal(response.status(), 200)
  const preview = await response.json()
  assert.ok(proposal.candidate_change_set_ids.includes(preview.change_set_id))
  await displayed(preview.candidate_scene_revision_id)
  return { proposal, preview }
}
async function approve() {
  const response = page.waitForResponse(isApply)
  await action(panel, '미리보기 승인').click()
  return response
}
async function undo() {
  const response = page.waitForResponse(isApply)
  await action(page, '최근 변경 되돌리기').click()
  const applied = await response
  assert.equal(applied.status(), 200, await applied.text())
  return applied.json()
}
async function repeat(response) {
  const req = response.request(),
    headers = await req.allHeaders()
  return context.request.post(req.url(), {
    headers: {
      'Idempotency-Key': headers['idempotency-key'],
      'If-Match': headers['if-match'],
    },
    data: req.postDataJSON(),
  })
}
async function originalLink(locator, expectedId) {
  const popup = context.waitForEvent('page')
  await locator.click()
  const original = await popup
  await original
    .getByTestId('evidence-anchor')
    .getByText('1.8m', { exact: false })
    .waitFor()
  assert.equal(new URL(original.url()).searchParams.get('evidence'), expectedId)
  await original.close()
}
const requested = '선택한 보행로를 방금 승인한 1.8m 기준에 맞춰 줘'
try {
  const metadata = await get('')
  assert.match(metadata.name, /^첫날 요구 검수 QA /)
  const initial = await head()
  assert.equal(
    initial.b.head_revision_id,
    e05.scene.revision,
    'Expected newly prepared acceptance scene',
  )
  const route = entity(initial.scene, 'route_main')
  const reqSet = await get(
    '/requirement-sets/' + initial.c.requirement_set_version_id,
  )
  const requirement = reqSet.requirements.find((r) =>
    r.values.some((v) => v.key === 'min_width' && v.value === 1.8),
  )
  assert.ok(requirement)
  assert.equal(width(route), 1.5)
  mkdirSync(output, { recursive: true })
  await start(route.entity_id)
  await displayed(initial.b.head_revision_id)
  await page.locator('.workspace').scrollIntoViewIfNeeded()
  await page.screenshot({ path: output + '/proposal-before.png' })

  const explanation = await ask(
    '선택한 보행로의 현재 폭과 확정 기준을 설명해 줘',
    'explanation',
  )
  assert.equal(explanation.candidate_change_set_ids.length, 0)
  const vague = await ask('선택한 보행로를 조금 넓게 해 줘', 'clarification')
  assert.ok(vague.clarification_questions.length)
  const blocked = await ask('선택한 보행로의 폭을 1.2m로 바꿔 줘', 'blocked')
  assert.ok(
    blocked.issues.some(
      (i) =>
        i.entity_id === route.entity_id &&
        i.requirement_ids.includes(requirement.requirement_id),
    ),
  )
  const planned = await prepare(requested)
  const [edit] = planned.proposal.edits
  assert.deepEqual(
    [edit.entity_id, edit.before, edit.after, edit.unit],
    [route.entity_id, 1.5, 1.8, 'm'],
  )
  assert.ok(edit.evidence_ids.includes(requirement.evidence_ids[0]))
  const row = result.getByTestId('proposal-edit').first()
  assert.match(await row.innerText(), /\+0\.3/)
  await originalLink(
    row.locator('a[data-evidence-id="' + requirement.evidence_ids[0] + '"]'),
    requirement.evidence_ids[0],
  )
  await plannedView('현재 장면', initial.b.head_revision_id)
  await plannedView('후보 장면', planned.preview.candidate_scene_revision_id)
  const candidateScene = await get(
    '/scenes/' + planned.preview.candidate_scene_revision_id,
  )
  assert.equal(width(entity(candidateScene, route.entity_id)), edit.after)
  assert.deepEqual((await head()).b, initial.b)
  await panel.screenshot({ path: output + '/proposal-preview.png' })
  const response = await approve()
  assert.equal(response.status(), 200, await response.text())
  const receipt = await response.json(),
    body = response.request().postDataJSON()
  const again = await repeat(response)
  assert.equal(again.status(), 200)
  assert.deepEqual(await again.json(), receipt)
  for (const key of ['preview_id', 'candidate_sha256', 'payload_sha256'])
    assert.equal(body[key], planned.preview[key])
  const applied = await head()
  assert.deepEqual(applied.scene, candidateScene)
  assert.equal(
    applied.b.head_revision_id,
    planned.preview.candidate_scene_revision_id,
  )
  assert.equal(applied.b.branch_version, initial.b.branch_version + 1)
  await page.reload()
  await displayed(applied.b.head_revision_id)
  const inspect = page.getByTestId('inspector')
  await inspect.getByText('1.8 m', { exact: true }).waitFor()
  await page.locator('.workspace').scrollIntoViewIfNeeded()
  await page.screenshot({ path: output + '/proposal-after.png' })
  await undo()
  const restored = await head()
  assert.equal(width(entity(restored.scene, route.entity_id)), 1.5)
  assert.deepEqual(restored.scene.entities, initial.scene.entities)
  assert.equal(
    restored.c.requirement_set_version_id,
    reqSet.requirement_set_version_id,
  )
  assert.deepEqual(
    await get('/requirement-sets/' + restored.c.requirement_set_version_id),
    reqSet,
  )
  report.changes.push({
    entity: route.entity_id,
    before: edit.before,
    after: edit.after,
    delta: Number((edit.after - edit.before).toFixed(6)),
    undo: 1.5,
    mode: planned.proposal.fingerprint,
    proposal: planned.proposal.proposal_id,
    reviewedChange: planned.preview,
    receipt: receipt.receipt_id,
    appliedScene: applied.b.head_revision_id,
    restoredScene: restored.b.head_revision_id,
    requirementSet: reqSet.requirement_set_version_id,
    evidence: requirement.evidence_ids,
    duplicateReceipt: true,
  })
  await page.goto(
    studio + '&view=requirements&version=' + reqSet.requirement_set_version_id,
  )
  const published = page
    .getByTestId('published-version')
    .locator('.req-archive-item')
    .filter({ hasText: requirement.text })
  await originalLink(
    published.getByRole('link', { name: /원문 근거/ }).first(),
    requirement.evidence_ids[0],
  )

  await otherTargets(restored)
  await concurrentEdit(route)
  await ambiguousNames(route)
  writeFileSync(
    output + '/proposals-browser.json',
    JSON.stringify(report, null, 2) + '\n',
  )
  console.log(
    'Passed proposal review, apply, replayed approval, undo and stale approval',
    project,
  )
} catch (err) {
  await page
    .screenshot({ path: output + '/proposal-failure.png' })
    .catch(() => {})
  console.error(
    'Proposal acceptance at',
    page.url(),
    (await page.locator('[role=alert]').allTextContents())
      .join(' ')
      .slice(0, 360),
  )
  throw err
} finally {
  await browser.close()
}

async function plannedView(name, revision) {
  await action(panel, name).click()
  await displayed(revision)
}

async function otherTargets(baseline) {
  const [first, second] = baseline.scene.entities.filter(
    (e) => e.kind === 'tree' && !e.locked,
  )
  await start(first.entity_id)
  const group = panel.getByRole('group', { name: '요청 대상' })
  await group
    .locator('[data-entity-id="' + second.entity_id + '"] input[type=checkbox]')
    .check()
  const both = await prepare('선택한 두 수목의 수관 반경을 각각 2.7m로 바꿔 줘')
  assert.deepEqual(
    both.proposal.edits.map((e) => e.entity_id).sort(),
    [first.entity_id, second.entity_id].sort(),
  )
  const firstRow = result.locator(
    '[data-testid=proposal-edit][data-entity-id="' + first.entity_id + '"]',
  )
  const secondRow = result.locator(
    '[data-testid=proposal-edit][data-entity-id="' + second.entity_id + '"]',
  )
  await firstRow.getByLabel('제안 값').fill('2.4')
  await secondRow.getByLabel('해당 변경 포함').uncheck()
  assert.equal(await action(panel, '미리보기 승인').isEnabled(), false)
  const newPreview = page.waitForResponse(isPreview)
  const newProposal = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/revisions'),
  )
  await action(panel, '수정한 제안 미리보기').click()
  const revised = await (await newPreview).json()
  const revision = await (await newProposal).json()
  assert.equal(revision.parent_proposal_id, both.proposal.proposal_id)
  assert.equal(revision.fingerprint.execution_mode, 'manual')
  assert.notEqual(revised.change_set_id, both.preview.change_set_id)
  assert.notEqual(revised.payload_sha256, both.preview.payload_sha256)
  assert.notEqual(
    revised.candidate_scene_revision_id,
    both.preview.candidate_scene_revision_id,
  )
  await displayed(revised.candidate_scene_revision_id)
  const response = await approve()
  assert.equal(response.status(), 200, await response.text())
  const applied = await head()
  assert.equal(
    width(entity(applied.scene, first.entity_id), 'canopy_radius_m'),
    2.4,
  )
  assert.deepEqual(entity(applied.scene, second.entity_id), second)
  await page.reload()
  await undo()
  assert.deepEqual((await head()).scene.entities, baseline.scene.entities)
  report.changes.push({
    entity: first.entity_id,
    key: 'canopy_radius_m',
    originalProposal: 2.7,
    reviewedValue: 2.4,
    proposalMode: both.proposal.fingerprint.execution_mode,
    revisionMode: revision.fingerprint.execution_mode,
    excluded: second.entity_id,
    originalHash: both.preview.payload_sha256,
    reviewedHash: revised.payload_sha256,
    appliedScene: applied.b.head_revision_id,
    undo: true,
  })
}

async function concurrentEdit(route) {
  await start(route.entity_id)
  const baseline = await head()
  const stale = await prepare(requested)
  const second = await context.newPage()
  await second.goto(studio + '&entity=' + route.entity_id)
  await second.locator('summary').filter({ hasText: '객체 편집' }).click()
  await second
    .getByLabel('변경 이유', { exact: true })
    .fill('두 번째 탭에서 보행로 측량 중 잠금')
  const write = second.waitForResponse(isApply)
  await action(second, '잠금').click()
  const lockedResponse = await write
  assert.equal(lockedResponse.status(), 200)
  const locked = await head()
  assert.equal(entity(locked.scene, route.entity_id).locked, true)
  await page.waitForFunction(
    (version) =>
      Number(
        document
          .querySelector('[data-testid=branch-version]')
          ?.getAttribute('data-version'),
      ) === version,
    locked.b.branch_version,
  )
  assert.equal(await action(panel, '미리보기 승인').isEnabled(), false)
  const conflict = await context.request.post(
    base +
      '/branches/branch_main/change-sets/' +
      stale.preview.change_set_id +
      '/apply',
    {
      headers: {
        'Idempotency-Key': randomUUID(),
        'If-Match': '"' + baseline.b.branch_version + '"',
      },
      data: {
        preview_id: stale.preview.preview_id,
        candidate_sha256: stale.preview.candidate_sha256,
        payload_sha256: stale.preview.payload_sha256,
        base_review_context_id: stale.preview.base_review_context_id,
        acknowledged_finding_ids: [],
      },
    },
  )
  assert.ok([409, 412].includes(conflict.status()))
  assert.deepEqual((await head()).b, locked.b)
  await start(route.entity_id)
  const refusal = await ask(requested, 'blocked')
  assert.ok(
    refusal.issues.some(
      (i) => i.entity_id === route.entity_id && i.reason.includes('잠'),
    ),
  )
  await undo()
  assert.equal(width(entity((await head()).scene, route.entity_id)), 1.5)
  report.concurrent = {
    manualAction: 'lock',
    tabCount: 2,
    stalePreview: stale.preview.preview_id,
    response: conflict.status(),
    error: (await conflict.json()).code,
    staleApprovalDisabled: true,
    lockedIssue: refusal.issues,
    preservedRevision: locked.b.head_revision_id,
    manualLockUndone: true,
  }
  await second.close()
}

async function ambiguousNames(route) {
  const before = await head()
  const label = '동문 시범 보행로'
  const candidates = [0, 1].map(() => ({
    ...route,
    entity_id: randomUUID(),
    label,
    locked: false,
  }))
  async function post(path, body, headers = {}) {
    const response = await context.request.post(base + path, {
      data: body,
      headers: { 'Idempotency-Key': randomUUID(), ...headers },
    })
    assert.ok(response.ok(), path + ' ' + response.status())
    return response.json()
  }
  const changes = await post('/change-sets', {
    change_set_id: randomUUID(),
    project_id: project,
    branch_id: before.b.branch_id,
    origin: 'manual',
    base_scene_revision_id: before.b.head_revision_id,
    base_review_context_id: before.c.review_context_id,
    reason: '동명이 있는 두 경로를 구별하는 브라우저 시험',
    commands: candidates.map((entity) => ({
      type: 'add_entity',
      entity,
      requirement_ids: [],
    })),
    evidence_ids: [],
  })
  const preview = await post(
    '/change-sets/' + changes.change_set_id + '/preview',
  )
  await post(
    '/branches/branch_main/change-sets/' + changes.change_set_id + '/apply',
    {
      preview_id: preview.preview_id,
      payload_sha256: preview.payload_sha256,
      candidate_sha256: preview.candidate_sha256,
      base_review_context_id: before.c.review_context_id,
      acknowledged_finding_ids: [],
    },
    { 'If-Match': '"' + before.b.branch_version + '"' },
  )
  await start(route.entity_id)
  const group = panel.getByRole('group', { name: '요청 대상' })
  for (const checkbox of await group.locator('input:checked').all())
    await checkbox.uncheck()
  const question = await ask(label + ' 폭을 2.2m로 변경해 줘', 'clarification')
  assert.ok(question.clarification_questions.length)
  await group
    .locator(
      '[data-entity-id="' + candidates[1].entity_id + '"] input[type=checkbox]',
    )
    .check()
  await panel
    .getByLabel('질문에 대한 답변', { exact: true })
    .fill('선택한 보행로 하나의 폭을 2.2m로 변경해 줘')
  const finished = page.waitForResponse(isPreview)
  await action(panel, '답변으로 다시 제안').click()
  const selected = await (await finished).json()
  const changed = await get('/change-sets/' + selected.change_set_id)
  assert.deepEqual(
    changed.commands.map((c) => [c.entity_id, c.property.value]),
    [[candidates[1].entity_id, 2.2]],
  )
  // Asking and answering leave both original widths intact.
  const bound = await head()
  assert.deepEqual(
    candidates.map((e) => width(entity(bound.scene, e.entity_id))),
    [1.5, 1.5],
  )
  report.ambiguity = {
    label,
    options: candidates.map((e) => e.entity_id),
    chosen: candidates[1].entity_id,
    questions: question.clarification_questions,
    reviewedValue: 2.2,
  }
  await page.reload()
  await undo()
  assert.deepEqual((await head()).scene.entities, before.scene.entities)
}
