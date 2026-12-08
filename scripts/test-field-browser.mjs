import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'
import { verifyField } from './field-change-acceptance.mjs'
import { prepareAsBuilt } from './asbuilt-fixture.mjs'

const out = process.env.P7_TEST_OUTPUT || '.local/acceptance'
mkdirSync(out, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL: process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173',
  viewport: { width: 1520, height: 1000 },
})
context.setDefaultTimeout(30000)
const page = await context.newPage()
const button = (p, name) => p.getByRole('button', { name, exact: true })
const http = (method, regex) =>
  page.waitForResponse(
    (r) => r.request().method() === method && regex.test(r.url()),
    { timeout: 90000 },
  )
const json = async (p) => {
  const response = await p
  assert.ok(
    response.ok(),
    response.status() + ' ' + (await response.text()).slice(0, 450),
  )
  return response.json()
}
const screen = page.getByTestId('asbuilt-panel'),
  editor = screen.getByTestId('mapping-editor')
async function approve(project) {
  await page.goto(
    '/?' + new URLSearchParams({ project, view: 'field', area: 'asbuilt' }),
  )
  const view = screen.getByTestId('design-approval')
  await view.locator('summary').click()
  await button(view, '현재 설계 검사 확인').click()
  await view
    .getByLabel('설계 기준 승인 사유')
    .fill('제출된 합성 설계 판본과 검사 결과 검토')
  for (const checkbox of await view.getByRole('checkbox').all())
    await checkbox.check()
  const response = http('POST', /\/approvals$/)
  await button(view, '설계 기준 승인 기록').click()
  const approval = await json(response)
  await screen.getByLabel('최종 승인 설계').selectOption(approval.approval_id)
  return approval
}
async function openMapping(scope, parent) {
  await editor.locator('summary').click()
  if (parent) await editor.getByLabel('이전 제출 판본').selectOption(parent)
  await editor.getByLabel('검토 범위', { exact: true }).fill(scope)
}
async function addFile(file, role, coverage = 'complete') {
  await editor.getByLabel('준공 원본 판본').selectOption(file.id)
  await editor.getByLabel('준공 반입 결과').selectOption(file.run)
  await editor.getByLabel('업무 자료 유형').selectOption(role)
  await editor.getByLabel('제출 범위 완전성').selectOption(coverage)
  await button(editor, '검토 자료 추가').click()
}
async function mapEntry(
  file,
  field,
  entities,
  key,
  match = 'reviewed',
  column,
) {
  const entry = editor.getByTestId('mapping-entry')
  await entry.getByLabel('대응 자료').selectOption(file.id)
  await entry.getByLabel('비교 속성').fill(field)
  await entry.getByLabel('대응할 승인 객체').selectOption(entities)
  if (key)
    await entry
      .getByLabel('준공 원문 위치')
      .selectOption(file.features[key].evidence_id)
  await entry.getByLabel('대응 판정').selectOption(match)
  if (match === 'candidate')
    await entry
      .getByLabel('확인 질문')
      .fill('동일 명칭 수목의 대상 ID와 수종을 확인해 주세요.')
  if (column) await entry.getByLabel('수량표·명세서 열 이름').fill(column)
  await entry.getByLabel('허용 오차', { exact: true }).fill('0')
  await entry
    .getByLabel('허용 오차 근거')
    .fill('합성 도면과 전체 수량표의 정답은 단위 변환 후 정확히 일치해야 함')
  await entry
    .getByLabel('대응 검토 근거')
    .fill('원본 요소 ' + key + ' 및 승인 대상 검토')
  await button(entry, '대응 항목 추가').click()
}
async function publish(note) {
  await editor.getByLabel('제출·매핑 검수 사유').fill(note)
  const posted = http('POST', /\/as-built-mappings$/)
  await button(editor, '검수한 매핑 판본 등록').click()
  const mapping = await json(posted)
  await screen.getByLabel('검수된 준공 매핑').selectOption(mapping.mapping_id)
  return mapping
}
async function runReview() {
  const created = http('POST', /\/as-built-reviews$/)
  await button(screen, '준공도서 자동 검토 실행').click()
  const job = await json(created)
  const result = screen.locator(
    '[data-testid="asbuilt-result"][data-run-id="' + job.job_id + '"]',
  )
  await result.waitFor({ timeout: 90000 })
  const r = await context.request.get(
    '/api/v1/projects/' + job.project_id + '/as-built-reviews/' + job.job_id,
  )
  assert.ok(r.ok(), await r.text())
  return r.json()
}
async function openLink(locator, kind, image) {
  const popup = context.waitForEvent('page')
  await locator.first().click()
  const tab = await popup
  try {
    if (kind === 'source') {
      await tab.getByTestId('evidence-anchor').waitFor()
      if (image)
        await tab
          .getByTestId('evidence-anchor')
          .screenshot({ path: out + '/' + image })
      return {
        evidence_id: new URL(tab.url()).searchParams.get('evidence'),
        visible: await tab.getByTestId('evidence-anchor').innerText(),
      }
    }
    for (const panel of ['plan', 'model'])
      await tab
        .locator(
          '[data-testid="' + panel + '"][data-selected="' + kind + '"] canvas',
        )
        .first()
        .waitFor()
    if (image) await tab.screenshot({ path: out + '/' + image })
    return { entity: kind }
  } finally {
    await tab.close()
  }
}
async function main() {
  let route, baselineApproval
  const field = await verifyField(page, context, out, async (project) => {
    route = await prepareAsBuilt(context, project)
    const api = route.request
    const branch = await api('GET', '/branches/branch_main')
    const active = await api('GET', '/branches/branch_main/impact-basis')
    const oldBasis = await api(
      'GET',
      '/impact-bases/' + active.active_impact_basis_version_id,
    )
    const oldGraph = await api(
      'GET',
      '/dependency-graphs/' + oldBasis.graph_version_id,
    )
    // Reconfirm the same synthetic relationships for the new design scene.
    // The pack's immutable economic sources are still the business manifest.
    const edges = oldGraph.edges.map(
      ({ reviewer, reviewed_at, review_status, ...input }) => {
        for (const ref of [input.from_ref, input.to_ref]) {
          if (ref.kind === 'scene_entity')
            ref.version_id = branch.head_revision_id
        }
        return input
      },
    )
    const draft = await api('POST', '/dependency-graphs', {
      review_context_id: branch.active_review_context_id,
      graph_version_id: randomUUID(),
      source_manifest_version_id: oldBasis.source_manifest_version_id,
      edges,
    })
    const checked = await api(
      'POST',
      '/dependency-graphs/' + draft.graph_version_id + '/reviews',
      {
        graph_version_id: randomUUID(),
        decisions: edges.map((e) => ({
          edge_id: e.edge_id,
          review_status: 'verified',
        })),
      },
    )
    const published = await api(
      'POST',
      '/dependency-graphs/' + checked.graph_version_id + '/publish',
      { graph_version_id: randomUUID() },
    )
    const basis = await api('POST', '/impact-bases', {
      graph_version_id: published.graph_version_id,
      impact_basis_version_id: randomUUID(),
      input_version_id: oldBasis.input_version_id,
      source_manifest_version_id: oldBasis.source_manifest_version_id,
      scope: oldBasis.scope,
      assumptions: oldBasis.assumptions,
    })
    await api(
      'PUT',
      '/branches/branch_main/impact-basis',
      { impact_basis_version_id: basis.impact_basis_version_id },
      { 'If-Match': '"' + branch.branch_version + '"' },
    )
    baselineApproval = await approve(project)
  })
  assert.equal(field.project_id, route.project)
  const facilityReceipt = await route.locateFacility()
  const files = await route.importSubmissions()
  // Verify the accepted field decision and actual Apply receipt can be used in a dossier for the same project.
  const approvedTree = await approve(field.project_id)
  const pack = await (
    await context.request.get(
      '/api/v1/projects/' +
        field.project_id +
        '/data-packs/landscape-support-v1',
    )
  ).json()
  const source = pack.files.find((f) => f.name === 'as-built-quantities.csv')
  const reports = (
    await (
      await context.request.get(
        '/api/v1/projects/' + field.project_id + '/jobs?limit=200',
      )
    ).json()
  ).items
  const parse = reports.find(
    (j) =>
      j.type === 'source_import' &&
      j.source_version_id === source.source_version_id &&
      j.result_id,
  )
  const features = (
    await (
      await context.request.get(
        '/api/v1/projects/' +
          field.project_id +
          '/imports/' +
          parse.result_id +
          '/candidates?limit=200',
      )
    ).json()
  ).items
  const spec = {
    id: source.source_version_id,
    run: parse.result_id,
    features: Object.fromEntries(
      features.filter((c) => c.feature).map((c) => [c.feature.key, c.feature]),
    ),
  }
  await openMapping('합성 A 식재구역')
  await addFile(spec, 'specification')
  await mapEntry(
    spec,
    'height_m',
    ['S-A'],
    'R2C4',
    'reviewed',
    'recorded_height_m',
  )
  await publish('현장 승인 이력과 별도 준공 자료 검토')
  await screen
    .getByLabel('조경 변경 승인·적용 영수증')
    .selectOption(field.decision_id)
  const treeRun = await runReview()
  assert.equal(treeRun.pins.approval_id, approvedTree.approval_id)
  const support = treeRun.findings.find(
    (f) => f.field === 'height_m' && f.entity_ids.includes('S-A'),
  )
  assert.equal(support.status, 'mismatch')
  assert.deepEqual(
    [support.expected, support.observed, support.delta, support.unit],
    ['1.2', '1.8', '0.6', 'm'],
  )
  assert.ok(
    treeRun.pins.applied_changes.some(
      (c) =>
        c.receipt_id === field.receipt_id &&
        c.revision_id === field.revision_id,
    ),
  )
  await screen.getByRole('link', { name: '관련 변경 요청·현장 조치' }).waitFor()
  field.asbuilt_run = treeRun.run_id
  field.support_height_comparison = {
    expected: support.expected,
    observed: support.observed,
    delta: support.delta,
    unit: support.unit,
  }
  const approval = approvedTree
  await page.reload()
  await screen.getByLabel('최종 승인 설계').selectOption(approval.approval_id)
  async function submit(revision, partial, parent) {
    const drawing =
        files[
          partial ? 'asbuilt-partial.dxf' : 'asbuilt-r' + revision + '.dxf'
        ],
      quantities = files['north-quantities-r' + revision + '.csv']
    await openMapping('north-sector', parent)
    await addFile(drawing, 'drawing')
    await addFile(quantities, 'quantity', partial ? 'partial' : 'complete')
    await mapEntry(drawing, 'width_m', ['route_main'], '30')
    await mapEntry(drawing, 'position', ['facility_p4'], '31')
    await mapEntry(drawing, 'position', ['tree_001'], '32')
    await mapEntry(drawing, 'depth_m', ['utility_001'], '33')
    await mapEntry(
      drawing,
      'species',
      ['tree_001', 'tree_002'],
      '32',
      'candidate',
    )
    await mapEntry(
      quantities,
      'quantity',
      route.trees,
      'R2C3',
      'reviewed',
      'quantity',
    )
    const mapping = await publish(
      partial
        ? '일부 수량표 제출 범위 확인'
        : '준공 판본과 대상별 허용오차 검수',
    )
    await screen
      .getByLabel('조경 변경 승인·적용 영수증')
      .selectOption(field.decision_id)
    const run = await runReview()
    assert.ok(
      run.pins.applied_changes.some((c) => c.receipt_id === field.receipt_id),
    )
    return { mapping, run }
  }
  const first = await submit(1, false)
  console.log('First as-built review', first.run.run_id)
  const find = (r, field, id) =>
    r.findings.find(
      (f) => f.field === field && (!id || f.entity_ids.includes(id)),
    )
  const a = find(first.run, 'width_m'),
    q = find(first.run, 'quantity'),
    m = find(first.run, 'position', 'facility_p4'),
    tree = find(first.run, 'position', 'tree_001')
  assert.equal(a.status, 'mismatch')
  assert.equal(Math.abs(Number(a.delta)), Number((1.8 - 1.5).toFixed(1)))
  assert.equal(q.status, 'mismatch')
  assert.equal(Math.abs(Number(q.delta)), 8 - 7)
  assert.equal(m.kind, 'change_omitted')
  assert.equal(tree.status, 'pass')
  assert.equal(find(first.run, 'depth_m').status, 'unknown')
  assert.ok(
    ['unknown', 'needs_review'].includes(find(first.run, 'species').status),
  )
  const result = screen.getByTestId('asbuilt-result')
  const visible = result.locator(
    'details[data-finding-id="' + a.finding_id + '"]',
  )
  await visible.locator('summary').click()
  await visible.scrollIntoViewIfNeeded()
  await page.screenshot({ path: out + '/p4-asbuilt-mismatch.png' })
  const sourcePair = []
  for (const [group, anchor, image] of [
    [
      'design-sources',
      route.design.features['30'].evidence_id,
      'p4-design-source.png',
    ],
    [
      'asbuilt-sources',
      files['asbuilt-r1.dxf'].features['30'].evidence_id,
      'p4-asbuilt-source.png',
    ],
  ]) {
    const opened = await openLink(
      visible
        .getByTestId(group)
        .locator('a[data-evidence-id="' + anchor + '"]'),
      'source',
      image,
    )
    assert.equal(opened.evidence_id, anchor)
    sourcePair.push(opened)
  }
  await openLink(
    visible.getByRole('link', { name: 'route_main 승인 장면 2D·3D' }),
    'route_main',
    'p4-asbuilt-location.png',
  )
  await visible.getByLabel('처리 상태').selectOption('resolved')
  await visible
    .getByLabel('처리 사유')
    .fill('수정 도면 접수 요청. 최초 계산값 보존.')
  const processed = http('POST', /\/notes$/)
  await button(visible, '검토 처리 기록').click()
  const noted = await json(processed)
  assert.deepEqual(noted.findings, first.run.findings)
  const partial = await submit(1, true, first.mapping.mapping_id)
  assert.equal(find(partial.run, 'quantity').status, 'unknown')
  assert.equal(find(partial.run, 'width_m').status, 'unknown')
  const fixed = await submit(2, false, partial.mapping.mapping_id)
  for (const [f, id] of [
    ['width_m', 'route_main'],
    ['position', 'facility_p4'],
    ['quantity', null],
  ])
    assert.equal(find(fixed.run, f, id).status, 'pass')
  const old = await route.request(
    'GET',
    '/as-built-reviews/' + first.run.run_id,
  )
  assert.equal(old.freshness, 'stale')
  assert.equal(old.notes.at(-1).state, 'resolved')
  assert.deepEqual(old.findings, first.run.findings)
  await page.reload()
  await screen.getByLabel('조회할 준공 검토').selectOption(fixed.run.run_id)
  await screen
    .getByTestId('asbuilt-result')
    .locator('details[data-field="width_m"] summary')
    .click()
  await screen
    .getByTestId('asbuilt-result')
    .screenshot({ path: out + '/p4-asbuilt-corrected.png' })
  await screen.getByLabel('조회할 준공 검토').selectOption(first.run.run_id)
  await screen
    .locator('[data-testid="asbuilt-result"][data-freshness="stale"]')
    .waitFor()
  await page.goto(
    '/?' +
      new URLSearchParams({
        project: route.project,
        view: 'exports',
        context: fixed.run.pins.review_context_id,
      }),
  )
  await page.getByLabel('보고서 유형').selectOption('as_built')
  await page.getByText('포함할 기록·레이어·항목 선택', { exact: true }).click()
  await page.getByLabel(fixed.run.run_id, { exact: true }).check()
  const submitted = http('POST', /\/exports$/)
  await button(page, '고정 판본 출력 요청').click()
  const exportJob = await json(submitted)
  const download = page
    .getByRole('button', { name: 'PDF 다운로드', exact: true })
    .first()
  await download.waitFor({ timeout: 120000 })
  const [file] = await Promise.all([
    page.waitForEvent('download'),
    download.click(),
  ])
  const stream = await file.createReadStream(),
    chunks = []
  for await (const chunk of stream) chunks.push(chunk)
  const pdf = Buffer.concat(chunks)
  assert.equal(pdf.subarray(0, 5).toString(), '%PDF-')
  const exportStatus = await route.request('GET', '/jobs/' + exportJob.job_id)
  const artifact = await route.request(
    'GET',
    '/artifacts/' + exportStatus.result_id,
  )
  const sha = createHash('sha256').update(pdf).digest('hex')
  assert.equal(sha, artifact.sha256)
  assert.equal(artifact.review_context_id, fixed.run.pins.review_context_id)
  assert.ok(JSON.stringify(artifact.input_manifest).includes(fixed.run.run_id))
  writeFileSync(out + '/p7-at48-c-asbuilt.pdf', pdf)
  const data = {
    initial_planning_approval: baselineApproval.approval_id,
    artifact: {
      job_id: exportJob.job_id,
      sha256: sha,
      bytes: pdf.length,
      review_context_id: artifact.review_context_id,
    },
    browser: browser.version(),
    platform: process.platform,
    live_calls: 0,
    field,
    asbuilt: {
      project_id: route.project,
      approval_id: approval.approval_id,
      selection_receipt: route.approved.receipt_id,
      mapping_ids: [first.mapping.mapping_id, fixed.mapping.mapping_id],
      run_ids: [first.run.run_id, fixed.run.run_id],
      partial_run_id: partial.run.run_id,
      facility_apply_receipt: facilityReceipt.receipt_id,
      source_files: [route.design, route.register, ...Object.values(files)].map(
        ({ id, name, sha, run }) => ({
          id,
          name,
          sha256: sha,
          import_result: run,
        }),
      ),
      evidence: sourcePair,
      first: first.run.findings.map(
        ({ field, status, expected, observed, delta, unit }) => ({
          field,
          status,
          expected,
          observed,
          delta,
          unit,
        }),
      ),
      corrected: fixed.run.coverage,
      historic_status: old.freshness,
    },
  }
  writeFileSync(out + '/p4-browser.json', JSON.stringify(data, null, 2) + '\n')
  console.log(
    'Passed Windows/Chromium field and as-built workflows',
    field.project_id,
    route.project,
  )
}
try {
  await main()
} catch (e) {
  await page
    .screenshot({ path: out + '/p4-browser-failure.png' })
    .catch(() => {})
  console.error(
    'Field browser failure',
    page.url(),
    await page.getByRole('alert').allTextContents(),
  )
  throw e
} finally {
  await browser.close()
}
