import assert from 'node:assert/strict'
import { writeFileSync } from 'node:fs'

// The caller creates a new synthetic project and publishes approved E05 evidence.
export async function verifyGeneration({
  page,
  project,
  get,
  snapshot,
  dir,
  browser,
}) {
  const before = await snapshot()
  const metadata = await get('')
  assert.match(metadata.name, /^첫날 요구 검수 QA /)
  assert.ok(before.scene.synthetic)
  const locked = before.scene.entities.filter((e) => e.locked)
  assert.ok(locked.length)
  const route = before.scene.entities.find((e) => e.kind === 'path')
  function pavement(scene) {
    const p = scene.entities.find((e) => e.entity_id === route.entity_id)
    const xy = p.geometry.coordinates
    const length = xy
      .slice(1)
      .reduce(
        (total, point, i) =>
          total + Math.hypot(point[0] - xy[i][0], point[1] - xy[i][1]),
        0,
      )
    const width = p.properties.find((p) => p.key === 'width_m').value
    return { length, width, area: length * width }
  }
  assert.deepEqual(pavement(before.scene), {
    length: 130,
    width: 1.5,
    area: 195,
  })
  await page.goto(
    '/?' + new URLSearchParams({ project, entity: route.entity_id }),
  )
  const action = (p, n) => p.getByRole('button', { name: n, exact: true })
  await action(page, '대안 생성·비교').click()
  const panel = page.getByTestId('generation-panel')
  const result = panel.getByTestId('generation-result')
  async function displayed(revision, differences) {
    const review =
      differences > 0
        ? '[data-alternative-diffs="' + differences + '"]'
        : ':not([data-alternative-diffs])'
    for (const view of ['plan', 'model']) {
      await page
        .locator(
          '[data-testid="' +
            view +
            '"][data-scene-revision-id="' +
            revision +
            '"]' +
            review +
            ' canvas',
        )
        .first()
        .waitFor()
    }
  }
  async function saveFrom(button, branch, undoReceipt) {
    const root = '/api/v1/projects/' + project
    const branchPath = root + '/branches/' + branch + '/'
    const steps = []
    const observe = (r) => {
      const path = new URL(r.url()).pathname
      if (r.request().method() === 'POST' && path.startsWith(root + '/')) {
        const step = path.split('/').at(-1)
        if (['undo-proposals', 'preview', 'apply'].includes(step))
          steps.push({
            step,
            status: r.status(),
            receiptId:
              step === 'undo-proposals'
                ? r.request().postDataJSON().receipt_id
                : undefined,
          })
      }
    }
    page.on('response', observe)
    try {
      await button.click({ trial: true })
      const [response] = await Promise.all([
        page.waitForResponse(
          (r) =>
            r.request().method() === 'POST' &&
            new URL(r.url()).pathname.startsWith(branchPath) &&
            r.url().endsWith('/apply'),
        ),
        button.click(),
      ])
      assert.equal(response.status(), 200)
      if (undoReceipt) {
        assert.deepEqual(
          steps.map(({ step }) => step),
          ['undo-proposals', 'preview', 'apply'],
        )
        assert.equal(steps[0].receiptId, undoReceipt)
      }
      return await response.json()
    } catch (error) {
      // The fixture is synthetic. Report only transport and review state on failure.
      const seen =
        steps.map((s) => s.step + '=' + s.status).join(', ') || 'none'
      const alternate = new URL(page.url()).searchParams.has('alternative')
      const state = await page.getByTestId('save-state').textContent()
      throw new Error(
        'Scene save failed: steps=' +
          seen +
          ', candidateLink=' +
          alternate +
          ', saveState=' +
          state,
        { cause: error },
      )
    } finally {
      page.off('response', observe)
    }
  }
  const site = before.scene.entities.find((e) => e.kind === 'site_boundary')
  await panel
    .getByLabel('구역에서 범위 가져오기', { exact: true })
    .selectOption(site.entity_id)
  await action(panel, '구역 내 변경 허용').click()
  // Keep a particular tree explicitly; the saved scene also has compulsory locks.
  const kept = before.scene.entities.find((e) => e.kind === 'tree' && !e.locked)
  await panel
    .getByLabel(kept.label + ' 편집 범위', { exact: true })
    .first()
    .selectOption('keep')
  const start = async () => {
    const pending = page.waitForResponse(
      (r) =>
        r.request().method() === 'POST' && r.url().endsWith('/generations'),
    )
    await action(panel, '공간 대안 생성').click()
    const res = await pending
    assert.equal(res.status(), 202, await res.text())
    const job = await res.json()
    await panel
      .locator(
        '[data-run="' +
          job.job_id +
          '"]:is([data-status="succeeded"],[data-status="failed"],[data-status="cancelled"])',
      )
      .waitFor({ timeout: 150000 })
    const result = await get('/generations/' + job.job_id)
    assert.equal(result.status, 'succeeded', result.warnings.join(' / '))
    return result
  }
  const run = await start()
  assert.equal(run.request.work_area_entity_id, site.entity_id)
  assert.ok(run.alternatives.length >= 2, run.warnings.join(' / '))
  assert.equal(run.fingerprint.execution_mode, 'local_rules')
  assert.deepEqual((await snapshot()).scene, before.scene)
  const revisions = []
  for (const a of run.alternatives) {
    await panel
      .locator('button[data-alternative="' + a.alternative_id + '"]')
      .click()
    for (const key of ['plan', 'model']) {
      const canvas = page.locator(
        '[data-testid="' +
          key +
          '"][data-scene-revision-id="' +
          a.preview.candidate_scene_revision_id +
          '"]',
      )
      await canvas.locator('canvas').first().waitFor()
      assert.equal(
        Number(await canvas.getAttribute('data-alternative-diffs')),
        a.preview.changed_entity_ids.length,
      )
    }
    const scene = await get('/scenes/' + a.preview.candidate_scene_revision_id)
    assert.equal(scene.entities.filter((e) => e.kind === 'tree').length, 8)
    for (const e of [...locked, kept])
      assert.deepEqual(
        scene.entities.find((v) => v.entity_id === e.entity_id),
        e,
      )
    assert.deepEqual(pavement(scene), { length: 130, width: 1.8, area: 234 })
    const row = a.quantity_rows.find((q) => q.category === 'path_paving')
    assert.equal(row.quantity, 234)
    assert.equal(row.baseline_quantity, 195)
    assert.equal(row.delta, 39)
    assert.ok(
      a.analyses.some(
        (f) => f.outcome === 'unknown' && f.metric.missing_inputs.length,
      ),
    )
    revisions.push({ a, scene })
  }
  assert.ok(
    new Set(revisions.map((v) => JSON.stringify(v.scene.entities))).size >= 2,
  )
  // Reweight the same persisted geometry, then reopen the comparison URL.
  await panel
    .locator('summary')
    .filter({ hasText: '비교 가중치와 정규화 기준' })
    .click()
  const compare = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/comparisons'),
  )
  await action(panel, '같은 후보 다시 평가').click()
  const comparison = await (await compare).json()
  assert.equal(comparison.generation_run_id, run.generation_run_id)
  await page.waitForFunction(
    (id) => new URL(location.href).searchParams.get('comparison') === id,
    comparison.comparison_id,
  )
  await page.reload()
  await result.waitFor()
  assert.equal(
    new URL(page.url()).searchParams.get('comparison'),
    comparison.comparison_id,
  )
  const candidate = revisions.find(
    ({ a }) => a.constraint_status !== 'violated',
  )
  const editable = revisions.find(
    ({ a }) =>
      a.alternative_id !== candidate.a.alternative_id &&
      a.commands.some((c) => c.type === 'translate_entity'),
  )
  assert.ok(
    editable,
    'Expected a distinct candidate with a translation to revise',
  )
  await panel
    .locator('button[data-alternative="' + editable.a.alternative_id + '"]')
    .click()
  const review = panel.getByTestId('selected-alternative')
  await review.locator('summary').filter({ hasText: '후보 수정' }).click()
  const move = editable.a.commands.find((c) => c.type === 'translate_entity')
  const axis = move.delta_m[0] !== 0 ? 0 : 1
  await review
    .getByLabel(axis === 0 ? 'Δ X (m)' : 'Δ Y (m)', { exact: true })
    .first()
    .fill(String(move.delta_m[axis] * 0.8))
  const revised = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/revisions'),
  )
  await action(review, '수정 후보 새 버전 생성').click()
  const rr = await revised
  assert.equal(rr.status(), 201, await rr.text())
  const next = await rr.json()
  const child = next.alternatives.find(
    (a) => a.parent_id === editable.a.alternative_id,
  )
  assert.ok(child)
  assert.notEqual(
    child.preview.candidate_scene_revision_id,
    editable.a.preview.candidate_scene_revision_id,
  )
  assert.notEqual(
    child.preview.candidate_sha256,
    editable.a.preview.candidate_sha256,
  )
  const originalComparison = await get(
    '/generations/' +
      run.generation_run_id +
      '/comparisons/' +
      comparison.comparison_id,
  )
  assert.ok(
    originalComparison.scores.some(
      (s) => s.alternative_id === editable.a.alternative_id,
    ),
  )
  assert.ok(
    !originalComparison.scores.some(
      (s) => s.alternative_id === child.alternative_id,
    ),
  )
  assert.deepEqual((await snapshot()).scene, before.scene)
  await panel
    .locator('button[data-alternative="' + candidate.a.alternative_id + '"]')
    .click()
  await page
    .locator(
      '[data-testid=plan][data-scene-revision-id="' +
        candidate.scene.scene_revision_id +
        '"] canvas',
    )
    .first()
    .waitFor()
  await page
    .locator('.views')
    .screenshot({ path: dir + '/p5-synthetic-candidate.png' })
  if (candidate.a.constraint_status === 'unknown')
    await panel.getByLabel('미확인 조건 및 필요한 자료를 검토했습니다.').check()
  const approval = await saveFrom(
    action(panel, '이 후보 승인 및 저장'),
    'branch_main',
  )
  assert.equal(approval.scene_revision_id, candidate.scene.scene_revision_id)
  await panel
    .getByRole('status')
    .filter({ hasText: '승인한 후보를 저장했습니다.' })
    .waitFor()
  assert.ok(!new URL(page.url()).searchParams.has('alternative'))
  await page.reload()
  assert.deepEqual((await snapshot()).scene.entities, candidate.scene.entities)
  await displayed(approval.scene_revision_id, 0)
  const undo = await saveFrom(
    action(page, '최근 변경 되돌리기'),
    'branch_main',
    approval.receipt_id,
  )
  await displayed(undo.scene_revision_id, 0)
  await page.reload()
  const restored = await snapshot()
  assert.deepEqual(restored.scene.entities, before.scene.entities)
  assert.equal(
    restored.ctx.requirement_set_version_id,
    before.ctx.requirement_set_version_id,
  )
  // A new run with no objects allowed must not publish a valid solution.
  if (!(await panel.isVisible())) await action(page, '대안 생성·비교').click()
  if (!(await action(panel, '선택 해제').isVisible()))
    await panel.locator('summary').filter({ hasText: '생성 조건' }).click()
  await action(panel, '선택 해제').click()
  await panel
    .getByLabel(route.label + ' 편집 범위', { exact: true })
    .selectOption('keep')
  const impossible = await start()
  assert.ok(impossible.request.locked_entity_ids.includes(route.entity_id))
  assert.equal(impossible.alternatives.length, 0)
  assert.ok(impossible.warnings.length)
  assert.equal(
    (await snapshot()).scene.scene_revision_id,
    restored.scene.scene_revision_id,
  )
  // Fork this run's old base with its approved width. Applying and undoing on
  // the fork must leave the main branch's exact version and context untouched.
  await page.goto(
    '/?' + new URLSearchParams({ project, generation: run.generation_run_id }),
  )
  await result.waitFor()
  await panel.locator('summary').filter({ hasText: '생성 조건' }).click()
  await panel
    .getByLabel('기준 장면', { exact: true })
    .selectOption('fork:' + run.review_context_id)
  const created = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/branches'),
  )
  await action(panel, '이 시점에서 시험 분기 만들기').click()
  const createdBranch = await created
  assert.equal(createdBranch.status(), 201)
  await page.waitForURL((url) => url.searchParams.has('branch'))
  const currentBranch = () =>
    get('/branches/' + new URL(page.url()).searchParams.get('branch'))
  const trial = await currentBranch()
  assert.notEqual(trial.branch_id, 'branch_main')
  assert.equal(trial.active_review_context_id, run.review_context_id)
  await page
    .locator(
      '[data-testid=active-branch][data-branch="' + trial.branch_id + '"]',
    )
    .waitFor()
  assert.equal(new URL(page.url()).searchParams.get('generation'), null)
  await action(panel, '구역 내 변경 허용').click()
  await panel.getByLabel('최대 후보', { exact: true }).fill('1')
  const trialRun = await start()
  assert.equal(trialRun.branch_id, trial.branch_id)
  const trialChoice = trialRun.alternatives.find(
    (a) => a.constraint_status !== 'violated',
  )
  assert.ok(trialChoice)
  await panel
    .locator('[data-alternative="' + trialChoice.alternative_id + '"]')
    .click()
  await displayed(
    trialChoice.preview.candidate_scene_revision_id,
    trialChoice.preview.changed_entity_ids.length,
  )
  if (trialChoice.constraint_status === 'unknown')
    await panel.getByLabel('미확인 조건 및 필요한 자료를 검토했습니다.').check()
  // Simulate navigating away after the real server commits but before the client
  // consumes the response. Reload must still allow recovery from the frozen link.
  await page.evaluate((branch) => {
    const send = window.fetch
    window.fetch = async function (...args) {
      const reply = await send.apply(this, args)
      if (
        reply.url.endsWith('/apply') &&
        reply.url.includes('/branches/' + branch + '/')
      ) {
        window.fetch = send
        await new Promise((release) =>
          window.addEventListener('pagehide', release, { once: true }),
        )
      }
      return reply
    }
  }, trial.branch_id)
  const trialReceipt = await saveFrom(
    action(panel, '이 후보 승인 및 저장'),
    trial.branch_id,
  )
  assert.equal(trialReceipt.change_set_id, trialChoice.change_set_id)
  assert.equal(
    new URL(page.url()).searchParams.get('alternative'),
    trialChoice.alternative_id,
  )
  await page.reload()
  const branchHead = () => get('/branches/' + trial.branch_id)
  const savedTrial = await branchHead()
  assert.equal(
    savedTrial.head_revision_id,
    trialChoice.preview.candidate_scene_revision_id,
  )
  assert.equal(
    pavement(await get('/scenes/' + savedTrial.head_revision_id)).area,
    234,
  )
  await displayed(
    savedTrial.head_revision_id,
    trialChoice.preview.changed_entity_ids.length,
  )
  assert.equal(await action(page, '최근 변경 되돌리기').isVisible(), false)
  await action(panel, '현재 저장 장면 보기').click()
  await displayed(savedTrial.head_revision_id, 0)
  assert.ok(!new URL(page.url()).searchParams.has('alternative'))
  const latest = await get('/branches/' + trial.branch_id + '/receipts/latest')
  assert.equal(latest.receipt.receipt_id, trialReceipt.receipt_id)
  const undone = await saveFrom(
    action(page, '최근 변경 되돌리기'),
    trial.branch_id,
    trialReceipt.receipt_id,
  )
  await displayed(undone.scene_revision_id, 0)
  await page.reload()
  const afterUndo = await branchHead()
  assert.deepEqual(
    (await get('/scenes/' + afterUndo.head_revision_id)).entities,
    before.scene.entities,
  )
  await page.getByRole('link', { name: '기본안 돌아가기' }).click()
  await page
    .locator('[data-testid=active-branch][data-branch="branch_main"]')
    .waitFor()
  assert.deepEqual(await snapshot(), restored)
  // An evaluated, unadopted child has its own frozen branch and business basis.
  // Forking that context must not resolve it against the active main branch.
  await page.goto(
    '/?' + new URLSearchParams({ project, generation: run.generation_run_id }),
  )
  await result.waitFor()
  await panel.locator('summary').filter({ hasText: '생성 조건' }).click()
  await panel
    .getByLabel('기준 장면', { exact: true })
    .selectOption('fork:' + child.preview.candidate_review_context_id)
  const forkedCandidate = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/branches'),
  )
  await action(panel, '이 시점에서 시험 분기 만들기').click()
  const frozenSource = await forkedCandidate
  assert.equal(frozenSource.status(), 201)
  assert.equal(
    frozenSource.request().postDataJSON().from_branch_id,
    child.alternative_id,
  )
  await page.waitForURL((url) => url.searchParams.has('branch'))
  const candidateTrial = await currentBranch()
  assert.equal(
    candidateTrial.active_review_context_id,
    child.preview.candidate_review_context_id,
  )
  assert.equal(
    candidateTrial.head_revision_id,
    child.preview.candidate_scene_revision_id,
  )
  await page
    .locator(
      '[data-testid=active-branch][data-branch="' +
        candidateTrial.branch_id +
        '"]',
    )
    .waitFor()
  await page
    .locator(
      '[data-testid=plan][data-scene-revision-id="' +
        candidateTrial.head_revision_id +
        '"]',
    )
    .waitFor()
  assert.deepEqual(await snapshot(), restored)
  writeFileSync(
    dir + '/p5-browser.json',
    JSON.stringify(
      {
        project,
        browser,
        mode: run.fingerprint.execution_mode,
        runId: run.generation_run_id,
        actual: revisions.map(({ a, scene }) => ({
          objective: a.objective_profile_id,
          revision: scene.scene_revision_id,
          commands: a.commands.map((c) => c.type),
          ...pavement(scene),
        })),
        baseline: pavement(before.scene),
        restored: pavement(restored.scene),
        treeCount: 8,
        lockedPreserved: locked.length,
        comparison: comparison.comparison_id,
        amendedCandidate: child.alternative_id,
        noSolution: impossible.generation_run_id,
        trialBranch: trial.branch_id,
        trialRun: trialRun.generation_run_id,
        candidateTrial: candidateTrial.branch_id,
        interruptedApprovalRecovered: true,
        mainVersionPreserved: restored.branch.branch_version,
        externalCalls: 0,
      },
      null,
      2,
    ),
  )
}
