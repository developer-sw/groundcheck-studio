import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { readFileSync, writeFileSync } from 'node:fs'

const dir = '.local/acceptance'
const fixture = JSON.parse(readFileSync('fixtures/demo_bundle.json', 'utf8'))
const route = fixture.scene.entities.find((e) => e.kind === 'path')
const material = 'synthetic_paving_sample'
const itemPrice = {
  unit_price: 1000,
  unit: 'm2',
  currency: 'KRW',
  as_of: '2026-12-04',
  source: 'Studio 수용 시험용 합성 단가표',
  included_scope: '포장재 공급만 포함. 노무·세금·할증 제외.',
}
const button = (node, name) => node.getByRole('button', { name, exact: true })
const audit = {
  extraction: 'replay',
  edit: 'local_rules',
  calculation: 'PostGIS',
  externalModelCalls: 0,
  stages: [],
}

// Only the new, disposable browser-acceptance project gets this synthetic basis.
export async function configureSpatial(project, snapshot, request, entities) {
  const { ctx, branch } = await snapshot()
  const catalog = await request('GET', '/catalogs/' + ctx.catalog_version_id)
  catalog.catalog_version_id = randomUUID()
  catalog.items.push({
    catalog_item_id: material,
    name: '시험용 보행로 포장재',
    kind: 'material',
    properties: [],
    mesh_asset_id: null,
    evidence_ids: ['ev_demo_brief'],
    price_basis: itemPrice,
  })
  const pack = structuredClone(fixture.rule_pack)
  Object.assign(pack, {
    project_id: project,
    rule_pack_version_id: randomUUID(),
    label: '합성 관로 보호와 토심 검토',
  })
  pack.rules = pack.rules.filter((r) => r.evaluator_key !== 'path_width')
  await request('POST', '/catalogs', catalog)
  await request('POST', '/rule-packs', pack)
  const { project_id, review_context_id, ...pins } = ctx
  await request(
    'PUT',
    '/branches/branch_main/context',
    {
      ...pins,
      base_review_context_id: review_context_id,
      catalog_version_id: catalog.catalog_version_id,
      rule_pack_version_id: pack.rule_pack_version_id,
    },
    { 'If-Match': '"' + branch.branch_version + '"' },
  )
  entities.find((e) => e.entity_id === route.entity_id).catalog_item_id =
    material
  audit.project = project
}

function independentlyMeasure(project, revision, quantityRun) {
  const sql = `SELECT jsonb_build_object('length',ST_Length(e.shape),'width',(p->>'value')::numeric,
    'area',ST_Length(e.shape)*(p->>'value')::numeric,'vertices',ST_AsGeoJSON(e.shape)::json->'coordinates',
    'widthEvidence',p->'evidence_ids','storedBasis',(
      SELECT row->'evidence_basis' FROM spatial_results sr CROSS JOIN LATERAL jsonb_array_elements(sr.document->'rows') row
      WHERE sr.project_id=:'pid' AND sr.run_id=:'rid' AND row->>'category'='path_paving' AND (row->'entity_ids') ? :'eid'))
    FROM scene_entities s JOIN entity_versions e USING(project_id,entity_id,version_id)
    CROSS JOIN LATERAL jsonb_array_elements(e.attributes->'properties') p
    WHERE s.project_id=:'pid' AND s.scene_revision_id=:'rev' AND s.entity_id=:'eid' AND p->>'key'='width_m';`
  const data = JSON.parse(
    execFileSync(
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
        'pid=' + project,
        '-v',
        'rev=' + revision,
        '-v',
        'eid=' + route.entity_id,
        '-v',
        'rid=' + quantityRun,
        '-f',
        '-',
      ],
      { encoding: 'utf8', input: sql },
    ),
  )
  const hand = data.vertices
    .slice(1)
    .reduce(
      (sum, p, i) =>
        sum +
        Math.hypot(p[0] - data.vertices[i][0], p[1] - data.vertices[i][1]),
      0,
    )
  assert.equal(hand, 130)
  assert.equal(hand, data.length)
  assert.equal(hand * data.width, data.area)
  return { ...data, handLength: hand, handArea: hand * data.width }
}
async function sourceDocument(page, evidenceId) {
  const api = '/api/v1/projects/' + audit.project
  const read = async (path) => {
    const response = await page.request.get(api + path)
    assert.equal(response.status(), 200, path)
    return response.json()
  }
  const anchor = await read('/evidence/' + evidenceId)
  const source = await read('/sources/' + anchor.source_version_id)
  const { download_url } = await read(
    '/sources/' + anchor.source_version_id + '/download',
  )
  const response = await page.request.get(download_url)
  assert.equal(response.status(), 200)
  const bytes = await response.body()
  assert.equal(createHash('sha256').update(bytes).digest('hex'), source.sha256)
  return { anchor, source, bytes }
}
function readDxfText(bytes, handle) {
  const lines = bytes.toString('utf8').split(/\r?\n/)
  let type = null,
    identifier = null,
    text = null
  for (let i = 0; i + 1 < lines.length; i += 2) {
    const code = lines[i].trim(),
      value = lines[i + 1].trim()
    if (code === '0') {
      if (type === 'TEXT' && identifier === handle) return text
      type = value
      identifier = null
      text = null
    } else if (code === '5') identifier = value
    else if (code === '1') text = value
  }
  return null
}
async function proveSourceLink(page, link, evidenceId, width) {
  await link.first().waitFor()
  assert.equal(
    await link.count(),
    1,
    'One direct link in this provenance group',
  )
  const opening = page.context().waitForEvent('page')
  await link.click()
  const viewer = await opening
  try {
    await viewer.getByTestId('evidence-anchor').waitFor()
    assert.equal(new URL(viewer.url()).searchParams.get('evidence'), evidenceId)
    const { anchor, source, bytes } = await sourceDocument(viewer, evidenceId)
    const details = {
      evidenceId,
      source: source.source_version_id,
      file: source.name,
      sha256: source.sha256,
      locator: anchor.locator,
    }
    if (source.kind === 'dxf') {
      // The intake deliberately gives the draft and revision the same filename.
      // The downloaded original's digest identifies the precise revision.
      assert.equal(source.name, '조경 요구서.dxf')
      assert.equal(
        source.sha256,
        createHash('sha256')
          .update(readFileSync('fixtures/requirements/brief-revised.dxf'))
          .digest('hex'),
      )
      assert.equal(anchor.locator_type, 'dxf_entity')
      assert.equal(anchor.locator, '30')
      const text = readDxfText(bytes, anchor.locator)
      assert.equal(text, anchor.quote)
      assert.ok(text.includes(width + 'm'))
      await viewer
        .getByTestId('evidence-anchor')
        .getByText(text, { exact: true })
        .waitFor()
      const drawing = viewer.getByTestId('drawing-source')
      await drawing
        .locator('g.selected[data-source-key="30"]')
        .waitFor({ state: 'attached' })
      assert.equal(
        await drawing.locator('select').inputValue(),
        anchor.candidate_id,
      )
      return { ...details, elementType: 'TEXT', value: width, quote: text }
    }
    assert.equal(source.name, 'demo_scene_source.json')
    const raw = JSON.parse(bytes.toString('utf8'))
    const i = raw.entities.findIndex((e) => e.entity_id === route.entity_id)
    const j = raw.entities[i].properties.findIndex((p) => p.key === 'width_m')
    const prop = raw.entities[i].properties[j]
    assert.equal(prop.value, width)
    assert.equal(prop.unit, 'm')
    const pointer = '/entities/' + i + '/properties/' + j
    const excerpt = viewer.getByTestId('source-property')
    await excerpt.getByText(new RegExp(width + ' m')).waitFor()
    assert.equal(await excerpt.getAttribute('data-source-pointer'), pointer)
    return { ...details, pointer, value: prop.value, unit: prop.unit }
  } finally {
    await viewer.close()
  }
}

async function panelFor(page) {
  const panel = page.getByTestId('analysis-panel')
  const toggle = button(page, '검사·수량')
  await toggle.waitFor()
  if ((await toggle.getAttribute('aria-expanded')) !== 'true')
    await toggle.click()
  await panel.waitFor()
  return panel
}
async function run(page, panel, kind, contextId) {
  const clicked = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/' + kind),
  )
  await button(panel, kind === 'checks' ? '검사 실행' : '수량 산출').click()
  const response = await clicked
  assert.equal(response.status(), 202, await response.text())
  const job = await response.json()
  assert.equal(job.review_context_id, contextId)
  const result = panel.locator('[data-run-id="' + job.job_id + '"]')
  await result.first().waitFor({ timeout: 40000 })
  const loaded = await page.request.get(
    '/api/v1/projects/' + audit.project + '/' + kind + '/' + job.job_id,
  )
  assert.equal(loaded.status(), 200, await loaded.text())
  return loaded.json()
}
async function compare(
  page,
  ctx,
  tag,
  width,
  min,
  expectedFreshness,
  baseline,
) {
  const panel = await panelFor(page)
  const list = panel.getByLabel('비교 기준', { exact: true })
  if (baseline) await list.selectOption(baseline)
  const check = await run(page, panel, 'checks', ctx)
  const finding = check.findings.find(
    (f) =>
      f.entity_ids.includes(route.entity_id) &&
      f.requirement_ids?.length &&
      f.unit === 'm' &&
      f.threshold_value === min,
  )
  assert.ok(finding, 'width finding for approved requirement')
  assert.equal(finding.measured_value, width)
  assert.equal(finding.outcome, width >= min ? 'pass' : 'fail')
  assert.ok(Math.abs(finding.delta - (width - min)) < 1e-8)
  assert.ok(finding.evidence_ids.length)
  await panel
    .locator(
      '[data-finding-id="' +
        finding.finding_id +
        '"][data-outcome="' +
        finding.outcome +
        '"]',
    )
    .waitFor()
  assert.equal(check.freshness, expectedFreshness)
  const qty = await run(page, panel, 'quantities', ctx)
  const area = qty.rows.find(
    (r) =>
      r.category === 'path_paving' && r.entity_ids.includes(route.entity_id),
  )
  const trees = qty.rows.find((r) => r.category === 'tree')
  const db = independentlyMeasure(
    audit.project,
    check.context.scene_revision_id,
    qty.quantity_run_id,
  )
  assert.deepEqual(check.context, qty.context)
  assert.equal(area.quantity, db.handArea)
  assert.equal(db.width, width)
  assert.deepEqual(area.evidence_basis, db.storedBasis)
  assert.deepEqual(
    [...area.evidence_basis.width_evidence_ids].sort(),
    [...db.widthEvidence].sort(),
  )
  assert.deepEqual(
    [...new Set(Object.values(area.evidence_basis).flat())].sort(),
    [...area.evidence_ids].sort(),
  )
  assert.equal(trees.quantity, 8)
  assert.equal(trees.subtotal, null)
  assert.equal(trees.price_state, 'unknown')
  assert.equal(area.subtotal, db.handArea * itemPrice.unit_price)
  assert.deepEqual(
    [area.price_date, area.price_scope, area.price_source, area.currency],
    [
      itemPrice.as_of,
      itemPrice.included_scope,
      itemPrice.source,
      itemPrice.currency,
    ],
  )
  const visibleRow = panel
    .locator('[data-testid=quantity-row][data-category=path_paving]')
    .first()
  await visibleRow.waitFor()
  assert.ok((await visibleRow.innerText()).includes('130'))
  const stage = {
    tag,
    check: check.check_run_id,
    quantity: qty.quantity_run_id,
    context: check.context,
    freshness: check.freshness,
    inputHash: check.fingerprint.input_sha256,
    finding,
    area,
    trees,
    db,
  }
  if (['candidate', 'saved', 'undo'].includes(tag)) {
    const approved = await page.request.get(
      '/api/v1/projects/' +
        audit.project +
        '/requirement-sets/' +
        check.context.requirement_set_version_id,
    )
    assert.equal(approved.status(), 200)
    const req = (await approved.json()).requirements.find(
      (r) =>
        finding.requirement_ids.includes(r.requirement_id) &&
        r.values.some((v) => v.key === 'min_width' && v.value === 1.8),
    )
    assert.ok(req)
    const revisedId = req.evidence_ids[0]
    const inputIds = area.evidence_basis.width_evidence_ids
    const widthSource =
      tag === 'undo'
        ? route.properties.find((p) => p.key === 'width_m').evidence_ids[0]
        : revisedId
    assert.ok(inputIds.includes(widthSource))
    const widthLinks = visibleRow.locator('[data-evidence-basis=width_m]')
    stage.widthSource = await proveSourceLink(
      page,
      widthLinks.locator('a[data-evidence-id="' + widthSource + '"]'),
      widthSource,
      width,
    )
    if (tag === 'undo') {
      assert.deepEqual(
        inputIds,
        route.properties.find((p) => p.key === 'width_m').evidence_ids,
      )
      assert.equal(
        await widthLinks
          .locator('a[data-evidence-id="' + revisedId + '"]')
          .count(),
        0,
      )
      await button(panel, '검사 결과').click()
      const criterion = panel.locator(
        '[data-testid=finding][data-finding-id="' +
          finding.finding_id +
          '"] [data-evidence-basis=requirement] a[data-evidence-id="' +
          revisedId +
          '"]',
      )
      stage.thresholdSource = await proveSourceLink(
        page,
        criterion,
        revisedId,
        min,
      )
      assert.notEqual(stage.widthSource.source, stage.thresholdSource.source)
      await button(panel, '수량 결과').click()
    }
  }
  audit.stages.push(stage)
  return { check, qty, stage }
}
export async function draftSpatial(context, ctx) {
  const page = await context.newPage()
  try {
    await page.goto('/?project=' + audit.project + '&entity=' + route.entity_id)
    await compare(page, ctx, 'draft', 1.5, 1.5, 'current')
  } finally {
    await page.close()
  }
}

export async function finishSpatial(context, snapshot, request) {
  const page = await context.newPage()
  page.setDefaultTimeout(35000)
  const url = '/?project=' + audit.project + '&entity=' + route.entity_id
  const proposal = page.getByTestId('proposal-panel')
  async function screen(name) {
    const panel = page.getByTestId('analysis-panel')
    await panel.scrollIntoViewIfNeeded()
    await page.screenshot({
      path: dir + '/spatial-' + name + '.png',
      fullPage: true,
    })
    if (['before', 'after'].includes(name))
      await page
        .locator('.workspace .views')
        .screenshot({ path: dir + '/spatial-plan-' + name + '.png' })
    if (['before', 'candidate', 'after'].includes(name))
      await panel
        .locator('[data-testid=quantity-row][data-category=path_paving]')
        .first()
        .screenshot({ path: dir + '/spatial-area-' + name + '.png' })
  }
  try {
    audit.browser = context.browser().version()
    await page.goto(url)
    const initial = await snapshot()
    const base = initial.ctx.review_context_id
    const revised = await compare(page, base, 'revised', 1.5, 1.8, 'current')
    assert.equal(
      revised.stage.context.scene_revision_id,
      audit.stages[0].context.scene_revision_id,
    )
    assert.notEqual(
      revised.stage.context.requirement_set_version_id,
      audit.stages[0].context.requirement_set_version_id,
    )
    await screen('before')
    const reviewPanel = await panelFor(page)
    await button(reviewPanel, '검사 결과').click()
    const failedWidth = reviewPanel.locator(
      '[data-finding-id="' + revised.stage.finding.finding_id + '"]',
    )
    const approved = await request(
      'GET',
      '/requirement-sets/' + initial.ctx.requirement_set_version_id,
    )
    const widthReq = approved.requirements.find((r) =>
      revised.stage.finding.requirement_ids.includes(r.requirement_id),
    )
    const opened = context.waitForEvent('page')
    await failedWidth
      .locator('a[data-evidence-id="' + widthReq.evidence_ids[0] + '"]')
      .click()
    const source = await opened
    await source
      .getByTestId('evidence-anchor')
      .getByText('1.8m', { exact: false })
      .waitFor()
    await source.close()
    await button(failedWidth, '이슈 만들기').click()
    await reviewPanel
      .getByLabel('이슈 제목', { exact: true })
      .fill('개정 폭 0.3m 부족')
    await reviewPanel
      .getByLabel('이슈 설명', { exact: true })
      .fill('개정 원문과 비교하여 후보를 재검토한다.')
    const issueResponse = page.waitForResponse(
      (r) => r.request().method() === 'POST' && r.url().endsWith('/issues'),
    )
    await button(reviewPanel, '이슈 등록').click()
    const created = await (await issueResponse).json()
    const issue = reviewPanel
      .getByTestId('analysis-issue')
      .filter({ hasText: '개정 폭 0.3m 부족' })
    await button(issue, '이슈 수정').click()
    await issue
      .getByLabel('이슈 상태', { exact: true })
      .selectOption('acknowledged')
    await issue
      .getByLabel('처리 사유', { exact: true })
      .fill('담당자가 개정 원문을 확인함.')
    const decisionResponse = page.waitForResponse(
      (r) =>
        r.request().method() === 'PATCH' &&
        r.url().endsWith('/issues/' + created.issue_id),
    )
    await button(issue, '이슈 저장').click()
    const decision = await (await decisionResponse).json()
    assert.equal(decision.status, 'acknowledged')
    assert.deepEqual(
      (await request('GET', '/checks/' + revised.check.check_run_id)).findings,
      revised.check.findings,
    )
    audit.issue = { id: created.issue_id, history: decision.history }
    await button(page, '자연어 장면 편집').click()
    await proposal
      .getByLabel('실행 방식', { exact: true })
      .selectOption('local_rules')
    await proposal
      .getByLabel('편집 요청', { exact: true })
      .fill('선택한 보행로를 방금 승인한 1.8m 기준에 맞춰 줘')
    const previewResponse = page.waitForResponse(
      (r) => r.request().method() === 'POST' && r.url().endsWith('/preview'),
    )
    await button(proposal, '제안 만들기').click()
    const preview = await (await previewResponse).json()
    assert.ok(preview.candidate_review_context_id)
    for (const view of ['plan', 'model'])
      await page
        .locator(
          '[data-testid=' +
            view +
            '][data-scene-revision-id="' +
            preview.candidate_scene_revision_id +
            '"] canvas',
        )
        .first()
        .waitFor()
    const candidate = await compare(
      page,
      preview.candidate_review_context_id,
      'candidate',
      1.8,
      1.8,
      'candidate',
      base,
    )
    assert.equal(candidate.stage.area.delta, 39)
    const quick = proposal.getByTestId('local-findings')
    await quick
      .locator('[data-evaluator-key=path_width][data-outcome=pass]')
      .first()
      .waitFor()
    await screen('candidate')
    const applied = page.waitForResponse(
      (r) => r.request().method() === 'POST' && r.url().endsWith('/apply'),
    )
    await button(proposal, '미리보기 승인').click()
    assert.equal((await applied).status(), 200)
    await page.reload()
    const saved = await snapshot()
    assert.equal(
      saved.ctx.scene_revision_id,
      preview.candidate_scene_revision_id,
    )
    await compare(
      page,
      saved.ctx.review_context_id,
      'saved',
      1.8,
      1.8,
      'current',
      base,
    )
    await screen('after')
    const reverted = page.waitForResponse(
      (r) => r.request().method() === 'POST' && r.url().endsWith('/apply'),
    )
    await button(page, '최근 변경 되돌리기').click()
    assert.equal((await reverted).status(), 200)
    await page.reload()
    const restored = await snapshot()
    assert.equal(
      restored.ctx.requirement_set_version_id,
      initial.ctx.requirement_set_version_id,
    )
    const undone = await compare(
      page,
      restored.ctx.review_context_id,
      'undo',
      1.5,
      1.8,
      'current',
      base,
    )
    await screen('undo')
    const planar = undone.check.findings.find(
      (f) =>
        f.evaluator_key === 'planar_utility_clearance' && f.outcome === 'fail',
    )
    const vertical = undone.check.findings.find(
      (f) =>
        f.evaluator_key === 'utility_vertical_clearance' &&
        f.outcome === 'unknown',
    )
    assert.ok(planar && vertical?.missing_inputs.length)
    const tree = planar.entity_ids.find((id) =>
      restored.scene.entities.some(
        (e) => e.entity_id === id && e.kind === 'tree',
      ),
    )
    await button(page.getByTestId('analysis-panel'), '검사 결과').click()
    const card = page.locator('[data-finding-id="' + planar.finding_id + '"]')
    await card
      .getByRole('button', { name: /대상 객체 보기/ })
      .first()
      .click()
    for (const view of ['plan', 'model'])
      await page
        .locator('[data-testid=' + view + '][data-selected="' + tree + '"]')
        .waitFor()
    audit.utility = { tree, planar, vertical }
    const change = await request('POST', '/change-sets', {
      change_set_id: randomUUID(),
      project_id: audit.project,
      branch_id: 'branch_main',
      origin: 'manual',
      base_scene_revision_id: restored.ctx.scene_revision_id,
      base_review_context_id: restored.ctx.review_context_id,
      reason: '수목 두 그루 이동 검증',
      commands: restored.scene.entities
        .filter((e) => e.kind === 'tree')
        .slice(0, 2)
        .map((e) => ({
          type: 'translate_entity',
          entity_id: e.entity_id,
          delta_m: [1, 3, 0],
          requirement_ids: [],
        })),
      evidence_ids: [],
    })
    const mv = await request(
      'POST',
      '/change-sets/' + change.change_set_id + '/preview',
    )
    await request(
      'POST',
      '/branches/branch_main/change-sets/' + change.change_set_id + '/apply',
      {
        preview_id: mv.preview_id,
        payload_sha256: mv.payload_sha256,
        candidate_sha256: mv.candidate_sha256,
        base_review_context_id: restored.ctx.review_context_id,
        acknowledged_finding_ids: [],
      },
      { 'If-Match': '"' + restored.branch.branch_version + '"' },
    )
    await page.reload()
    const moved = await snapshot()
    const final = await compare(
      page,
      moved.ctx.review_context_id,
      'moved',
      1.5,
      1.8,
      'current',
      restored.ctx.review_context_id,
    )
    assert.equal(final.stage.trees.moved_entity_ids.length, 2)
    assert.equal(final.stage.trees.delta, 0)
    const previous = await request(
      'GET',
      '/checks/' + revised.check.check_run_id,
    )
    assert.equal(previous.freshness, 'stale')
    assert.deepEqual(previous.findings, revised.check.findings)
    await screen('moved')
    const panel = page.getByTestId('analysis-panel')
    await button(panel, '적용 규칙').click()
    await button(panel, '규칙 편집').click()
    const editor = panel.locator(
      '[data-testid=rule-editor][data-evaluator-key=planar_utility_clearance]',
    )
    await editor.getByLabel('기준값', { exact: true }).fill('0.5')
    await editor.getByRole('checkbox', { name: new RegExp(tree) }).check()
    await panel
      .getByLabel('포장면적 산식', { exact: true })
      .selectOption('polygon_only')
    await panel
      .getByRole('group', { name: '수량 산출 제외 객체' })
      .getByRole('checkbox', { name: new RegExp(tree) })
      .check()
    await panel
      .getByLabel('제외 사유', { exact: true })
      .fill('기존 수목 한 그루는 신규 구매 수량에서 제외')
    const activated = page.waitForResponse(
      (r) => r.request().method() === 'PUT' && r.url().endsWith('/context'),
    )
    await button(panel, '규칙 버전 활성화').click()
    assert.equal((await activated).status(), 200)
    const changed = await snapshot()
    assert.equal(changed.ctx.scene_revision_id, moved.ctx.scene_revision_id)
    assert.notEqual(
      changed.ctx.rule_pack_version_id,
      moved.ctx.rule_pack_version_id,
    )
    await page.reload()
    const updatedRun = await run(
      page,
      await panelFor(page),
      'checks',
      changed.ctx.review_context_id,
    )
    const matches = updatedRun.findings.filter(
      (f) => f.evaluator_key === 'planar_utility_clearance',
    )
    assert.ok(
      matches.length &&
        matches.every(
          (f) => f.entity_ids.includes(tree) && f.threshold_value === 0.5,
        ),
    )
    audit.changedRule = {
      check: updatedRun.check_run_id,
      context: changed.ctx,
      scope: [tree],
      outcomes: matches,
    }
    await panel
      .getByLabel('비교 기준', { exact: true })
      .selectOption(moved.ctx.review_context_id)
    const newTakeoff = await run(
      page,
      panel,
      'quantities',
      changed.ctx.review_context_id,
    )
    const changedTrees = newTakeoff.rows.find((r) => r.category === 'tree')
    const changedArea = newTakeoff.rows.find(
      (r) => r.category === 'path_paving',
    )
    assert.deepEqual(newTakeoff.excluded_entity_ids, [tree])
    assert.equal(newTakeoff.path_area_method, 'polygon_only')
    assert.equal(changedTrees.quantity, 7)
    assert.equal(changedTrees.delta, -1)
    assert.deepEqual(changedTrees.removed_entity_ids, [])
    assert.equal(changedArea.quantity, null)
    assert.equal(changedArea.subtotal, null)
    audit.changedTakeoff = {
      run: newTakeoff.quantity_run_id,
      trees: changedTrees,
      area: changedArea,
      excluded: newTakeoff.excluded_entity_ids,
    }
    writeFileSync(
      dir + '/spatial-browser.json',
      JSON.stringify(audit, null, 2) + '\n',
    )
    console.log(
      'Verified spatial design, PostGIS area, utility inputs, scoped price and tree moves for',
      audit.project,
    )
  } catch (error) {
    await page
      .screenshot({ path: dir + '/spatial-failure.png', fullPage: true })
      .catch(() => {})
    throw error
  } finally {
    await page.close()
  }
}
