import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
const button = (p, name) => p.getByRole('button', { name, exact: true })
async function posted(page, test, op) {
  const pending = page.waitForResponse(
    (r) => r.request().method() === 'POST' && test(r.url()),
    { timeout: 90000 },
  )
  await op()
  const res = await pending
  assert.ok(res.ok(), (await res.text()).slice(0, 450))
  return res.json()
}
export async function verifyField(page, ctx, out, prepareBaseline) {
  const get = async (path) => {
    const r = await ctx.request.get('/api/v1/projects/' + project + path)
    assert.ok(r.ok())
    return r.json()
  }
  await page.goto('/')
  await page
    .getByLabel('데이터팩 프로젝트명')
    .fill('P4 수목 현장 ' + randomUUID().slice(0, 8))
  await page.getByLabel('시작 장면').selectOption('draft')
  await button(page, '데이터팩으로 프로젝트 만들기').click()
  await page.waitForURL((u) => !!u.searchParams.get('project'))
  const project = new URL(page.url()).searchParams.get('project')
  const pack = await get('/data-packs/landscape-support-v1')
  console.log('Field fixture', project)
  if (prepareBaseline) await prepareBaseline(project)
  await page.goto('/?' + new URLSearchParams({ project, view: 'field' }))
  await button(page, '새 변경 요청').click()
  await page.getByLabel('요청 구분').selectOption('verbal')
  await page.getByLabel('대상 객체').selectOption('T-A')
  await page
    .getByLabel('원본 요청 문장')
    .fill('현장에서 T-A의 승인 개정 근원직경을 반영해 달라는 구두 요청')
  await page.getByLabel('변경 사유').fill('발주 지주 규격과 함께 검토')
  await page.getByLabel('관련 공정 상태').selectOption('ordered')
  const source = pack.files.find((f) => f.name === 'requirements-approved.pdf')
  await page.getByLabel('근거 자료 판본').selectOption(source.source_version_id)
  await page
    .getByLabel('근거 반입 결과')
    .locator('option')
    .nth(1)
    .waitFor({ state: 'attached' })
  await page.getByLabel('근거 반입 결과').selectOption({ index: 1 })
  await page
    .getByLabel('원문 위치')
    .locator('option')
    .nth(1)
    .waitFor({ state: 'attached' })
  await page.getByLabel('원문 위치').selectOption({ index: 1 })
  await button(page, '원문 추가').click()
  const created = await posted(
    page,
    (u) => u.endsWith('/field-changes'),
    () => button(page, '변경 요청 등록').click(),
  )
  const record = page.getByTestId('field-record')
  await record.waitFor()
  const baseline = await get('/branches/branch_main')
  await page.getByTestId('field-action').locator('summary').first().click()
  await page.getByLabel('조치 유형').selectOption('work_ahead')
  await page.getByLabel('신고할 조치 상태').selectOption('reported_done')
  await page
    .getByLabel('조치 내용')
    .fill('선시공 완료로 구두 신고. 현장 사진과 검측 기록 대기.')
  const early = await posted(
    page,
    (u) => u.endsWith('/actions'),
    () => button(page, '현장 조치 기록').click(),
  )
  assert.equal(early.review_status, 'draft')
  assert.equal(early.action_status, 'reported_done')
  assert.equal(early.application, null)
  assert.equal(
    (await get('/branches/branch_main')).head_revision_id,
    baseline.head_revision_id,
  )
  await page.getByRole('link', { name: '배치 스튜디오에서 변경 제안' }).click()
  const proposal = page.getByTestId('proposal-panel')
  await proposal
    .getByLabel('실행 방식', { exact: true })
    .selectOption('local_rules')
  await proposal
    .getByLabel('편집 요청', { exact: true })
    .fill('선택한 수목의 근원직경을 승인된 8cm로 변경해 줘')
  const preview = await posted(
    page,
    (u) => /\/change-sets\/[^/]+\/preview$/.test(u),
    () => button(proposal, '제안 만들기').click(),
  )
  const panel = page.getByTestId('change-impact-panel')
  await panel.locator('summary').first().click()
  await panel.getByLabel('경제·공정 시나리오 지정').check()
  const econ = await get('/economic-inputs/' + pack.input_version_id),
    po = econ.procurement.find((r) => r.provenance_id === 'purchase-order-R2')
  await panel.getByLabel('비교할 발주 행').selectOption(po.item_ref.id)
  for (const [id, role] of Object.entries({
    'plan-before': 'before',
    'plan-after': 'after',
    wrong: 'extra',
    refund: 'extra',
    rebuild: 'extra',
    early: 'extra',
  }))
    await panel
      .getByLabel(id + ' 비용 구분', { exact: true })
      .selectOption(role)
  await panel.getByLabel('A 추가 작업일').fill('3')
  await button(panel, '영향 분석 실행').click()
  const impactPanel = page.getByTestId('change-impact-result')
  await impactPanel.waitFor({ timeout: 90000 })
  const run = await get(
    '/change-impact-runs/' + (await impactPanel.getAttribute('data-run-id')),
  )
  assert.ok(
    run.graph.findings.some(
      (f) => f.target_label === 'PO-A' && f.difference === '0.6',
    ),
  )
  assert.equal(run.economics.potential_avoidance, '1300000')
  await button(impactPanel, '비용 비교').click()
  await impactPanel
    .getByRole('heading', { name: '합성 시나리오의 잠재 회피비용' })
    .waitFor()
  await impactPanel
    .getByRole('link', { name: '현장 요청에 이 영향 분석 연결' })
    .click()
  await page
    .getByLabel('변경 사유')
    .fill('개정 규격과 발주 차이 0.6m를 확인해 승인 요청')
  const revised = await posted(
    page,
    (u) => u.endsWith('/revisions'),
    () => button(page, '새 요청 판본 저장').click(),
  )
  assert.equal(revised.revisions.length, 2)
  assert.equal(revised.action_status, 'reported_done')
  assert.equal(revised.revisions.at(-1).impact_run_id, run.run_id)
  for (const [label, status] of [
    ['검토 제출', 'submitted'],
    ['검토 시작', 'in_review'],
    ['제품 내 검토 승인', 'approved'],
  ]) {
    await page
      .getByLabel('결정 사유')
      .fill('현장 요청과 ' + status + ' 시점의 근거 확인')
    if (status === 'approved') {
      for (const input of await page
        .getByTestId('field-decisions')
        .locator('textarea[aria-label^="영향 판단"]')
        .all())
        await input.fill('발주 원문 유지, 지주 교환 여부를 담당자에게 확인')
    }
    const next = await posted(
      page,
      (u) => u.endsWith('/decisions'),
      () => button(page, label).click(),
    )
    assert.equal(next.review_status, status)
    assert.equal(next.application, null)
  }
  await page.getByText('설계 반영 대기', { exact: false }).first().waitFor()
  assert.equal(
    (await get('/branches/branch_main')).head_revision_id,
    baseline.head_revision_id,
  )
  await page.screenshot({ path: out + '/p4-field-approved.png' })
  const saved = await posted(
    page,
    (u) => u.endsWith('/apply'),
    () => button(page, '승인한 변경 설계에 적용').click(),
  )
  const application = saved.application
  console.log('Approved field receipt', application.receipt.receipt_id)
  assert.equal(
    application.receipt.scene_revision_id,
    preview.candidate_scene_revision_id,
  )
  await page.reload()
  await page.getByText(/설계 반영 완료 · 영수증/).waitFor()
  const scene = await get('/scenes/' + application.receipt.scene_revision_id)
  assert.equal(
    scene.entities
      .find((e) => e.entity_id === 'T-A')
      .properties.find((p) => p.key === 'root_collar_diameter_m').value,
    0.08,
  )
  const pin = page
    .getByTestId('field-decisions')
    .locator('a[data-evidence-id]')
    .first()
  await pin.waitFor()
  const popupPromise = ctx.waitForEvent('page')
  await pin.click()
  const popup = await popupPromise
  await popup.getByTestId('evidence-anchor').waitFor()
  await popup.close()
  for (const revision of await page
    .getByTestId('field-history')
    .locator('summary')
    .all())
    await revision.click()
  await page
    .getByTestId('field-history')
    .getByText('선시공 신고 · 완료 신고')
    .waitFor()
  await page
    .getByTestId('field-history')
    .screenshot({ path: out + '/p4-field-history.png' })
  assert.equal(
    (await get('/change-impact-runs/' + run.run_id)).pins.preview_id,
    preview.preview_id,
  )
  return {
    project_id: project,
    field_id: saved.field_id,
    revision_id: saved.revision_id,
    decision_id: application.decision_id,
    receipt_id: application.receipt.receipt_id,
    impact_run_id: run.run_id,
    request_revisions: saved.revisions.map((r) => r.revision_id),
    status_before_approval: early.review_status,
    action_before_approval: early.action_status,
    final_review: saved.review_status,
    final_field: saved.action_status,
    approved_height_m: '1.2',
    ordered_height_m: '1.8',
    mismatch_m: '0.6',
    root_collar_m: 0.08,
  }
}
