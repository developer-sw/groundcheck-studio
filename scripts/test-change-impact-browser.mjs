import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const integrated = process.argv.includes('--integration')
const output = process.env.P7_TEST_OUTPUT || '.local/acceptance'
mkdirSync(output, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL: process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173',
  viewport: { width: 1560, height: 1020 },
})
context.setDefaultTimeout(45000)
const page = await context.newPage()
const button = (p, name) => p.getByRole('button', { name, exact: true })
const sourceHash = (bytes) => createHash('sha256').update(bytes).digest('hex')
const sceneEntity = (scene, id) => scene.entities.find((e) => e.entity_id === id)
const property = (entity, key) => entity.properties.find((p) => p.key === key)?.value
const proposal = page.getByTestId('proposal-panel'),
  panel = page.getByTestId('change-impact-panel')
const report = page.getByTestId('change-impact-result')
let project
async function get(path) {
  const r = await context.request.get('/api/v1/projects/' + project + path)
  assert.equal(r.status(), 200, path + ' ' + (await r.text()).slice(0, 240))
  return r.json()
}
async function bytesHash(version) {
  const { download_url } = await get('/sources/' + version + '/download')
  const file = await context.request.get(download_url)
  assert.equal(file.status(), 200)
  return sourceHash(await file.body())
}
async function displayed(revision, id) {
  for (const name of ['plan', 'model']) {
    const target = page.locator(
      '[data-testid="' +
        name +
        '"][data-scene-revision-id="' +
        revision +
        '"][data-selected="' +
        id +
        '"]',
    )
    await target.locator('canvas').first().waitFor()
  }
}
// Selecting via an issue link alone does not prove that adjacent anchors
// remain pickable. Hit each real canvas, first clearing the prior selection.
async function pickAnchor(scene, id, other) {
  const { geometry } = sceneEntity(scene, id)
  assert.equal(geometry.type, 'point')
  const [x, y] = geometry.coordinates
  const plan = page.getByTestId('plan')
  const model = page.getByTestId('model')
  const clear = async () => {
    await page.locator('button[data-entity-id="' + other + '"]').click()
    await displayed(scene.scene_revision_id, other)
  }
  await clear()
  const position = await plan.evaluate(({ dataset: d }, [px, py]) => ({
    x: Number(d.originX) + px * Number(d.scale),
    y: Number(d.originY) - py * Number(d.scale),
  }), [x, y])
  await plan.locator('canvas').first().click({ position })
  await displayed(scene.scene_revision_id, id)
  await page.waitForFunction(([px, py]) => {
    const v = document.querySelector('[data-testid=model] [data-anchor-xyz]')
    const a = v?.dataset.anchorXyz.split(',').map(Number)
    return a && a[0] === px && a[1] === py
  }, [x, y])
  const projected = await model.locator('[data-anchor-xyz]').evaluate(({ dataset: d }) => ({
    x: Number(d.screenX), y: Number(d.screenY),
  }))
  await clear()
  await model.locator('canvas').first().click({ position: projected })
  await displayed(scene.scene_revision_id, id)
}
async function showEvidence(row, regex, match, filename) {
  const link = row.getByRole('link', { name: regex }).first()
  const id = await link.getAttribute('data-evidence-id')
  const popup = context.waitForEvent('page')
  await link.click()
  const original = await popup
  try {
    const anchor = original.getByTestId('evidence-anchor')
    await anchor.waitFor()
    const data = await get('/evidence/' + id)
    assert.equal(new URL(original.url()).searchParams.get('evidence'), id)
    assert.ok((await anchor.innerText()).includes(data.locator))
    assert.match(data.quote, match)
    await anchor.scrollIntoViewIfNeeded()
    if (filename) await original.screenshot({ path: output + '/' + filename })
    return {
      evidence_id: id,
      source_version_id: data.source_version_id,
      locator: data.locator,
      quote: data.quote,
    }
  } finally {
    await original.close()
  }
}
async function calculate(days) {
  await panel.getByLabel('A 추가 작업일').fill(String(days))
  const received = page.waitForResponse(
    (r) =>
      r.request().method() === 'GET' &&
      /\/change-impact-runs\/[^/?]+$/.test(r.url()),
    { timeout: 80000 },
  )
  await button(panel, '영향 분석 실행').click()
  const response = await received
  assert.equal(response.status(), 200, await response.text())
  const result = await response.json()
  await page
    .locator(
      '[data-testid="change-impact-result"][data-run-id="' + result.run_id + '"]',
    )
    .waitFor()
  assert.equal(result.freshness, 'candidate')
  return result
}
async function sceneAndHead() {
  const branch = await get('/branches/branch_main')
  return { branch, scene: await get('/scenes/' + branch.head_revision_id) }
}
try {
  await page.goto('/')
  await page
    .getByLabel('데이터팩 프로젝트명')
    .fill('P3 연관 변경 QA ' + randomUUID().slice(0, 8))
  await page.getByLabel('시작 장면').selectOption('draft')
  const creation = page.waitForResponse(
    (r) =>
      r.request().method() === 'POST' &&
      r.url().endsWith('/data-packs/landscape-support-v1/imports'),
    { timeout: 90000 },
  )
  await button(page, '데이터팩으로 프로젝트 만들기').click()
  const created = await creation
  assert.equal(created.status(), 201)
  await page.waitForURL(
    (url) =>
      url.searchParams.get('view') === 'impact' && url.searchParams.has('project'),
  )
  project = new URL(page.url()).searchParams.get('project')
  const pack = await get('/data-packs/landscape-support-v1')
  const inputs = integrated ? await (await import('./p7-landscape-requirements.mjs'))
    .reviewLandscapeRequirements({page,context,project,pack}) : null
  const before = await sceneAndHead()
  const tree = sceneEntity(before.scene, 'T-A')
  assert.equal(property(tree, 'root_collar_diameter_m'), 0.2)
  assert.equal(property(tree, 'dbh_m'), null)
  assert.equal(sceneEntity(before.scene, 'T-B').label, tree.label)
  const order = pack.files.find((f) => f.name === 'purchase-order.csv')
  const expectedHash = sourceHash(
    readFileSync('fixtures/p1-landscape/purchase-order.csv'),
  )
  assert.equal(await bytesHash(order.source_version_id), expectedHash)
  const active = await get('/branches/branch_main/impact-basis')
  assert.equal(active.active_impact_basis_version_id, inputs?.basisId ?? pack.impact_basis_version_id)

  await page.goto('/?' + new URLSearchParams({ project, entity: 'T-A' }))
  await displayed(before.scene.scene_revision_id, 'T-A')
  await button(page, '자연어 장면 편집').click()
  await proposal.getByLabel('실행 방식', { exact: true }).selectOption('local_rules')
  await proposal
    .getByLabel('편집 요청', { exact: true })
    .fill('선택한 수목의 근원직경을 승인된 8cm로 변경해 줘')
  const prepared = page.waitForResponse(
    (r) =>
      r.request().method() === 'POST' &&
      /\/change-sets\/[^/]+\/preview$/.test(r.url()),
  )
  await button(proposal, '제안 만들기').click()
  const previewResponse = await prepared
  assert.equal(previewResponse.status(), 200, await previewResponse.text())
  const preview = await previewResponse.json()
  const candidateRevision = preview.candidate_scene_revision_id
  await displayed(candidateRevision, 'T-A')
  const e06id = await page
    .getByTestId('proposal-result')
    .getAttribute('data-proposal-id')
  const e06 = await get('/proposals/' + e06id)
  assert.equal(e06.fingerprint.execution_mode, 'local_rules')
  assert.equal((await get('/jobs/' + e06id + '/ai-usage')).state, 'no_record')
  await button(proposal, '현재 장면').click()
  await displayed(before.scene.scene_revision_id, 'T-A')
  await button(proposal, '후보 장면').click()
  await displayed(candidateRevision, 'T-A')

  await panel.locator('summary').first().click()
  await panel.getByLabel('경제·공정 시나리오 지정').check()
  const economic = await get('/economic-inputs/' + pack.input_version_id)
  const po = economic.procurement.find(
    (r) => r.provenance_id === 'purchase-order-R2',
  )
  await panel.getByLabel('비교할 발주 행').selectOption(po.item_ref.id)
  for (const [id, role] of Object.entries({
    'plan-before': 'before',
    'plan-after': 'after',
    wrong: 'extra',
    refund: 'extra',
    rebuild: 'extra',
    early: 'extra',
  }))
    await panel.getByLabel(id + ' 비용 구분', { exact: true }).selectOption(role)
  const one = await calculate(1)
  const durations = [2, 4, 1]
  const finish = (a) => Math.max(durations[0] + a, durations[1]) + durations[2]
  assert.deepEqual(
    [
      Number(one.schedule.baseline.finish_days),
      Number(one.schedule.candidate.finish_days),
    ],
    [finish(0), finish(1)],
  )
  assert.equal(Number(one.schedule.finish_delta_days), 0)
  const second = await calculate(3)
  assert.notEqual(one.run_id, second.run_id)
  assert.equal(
    one.pins.candidate_scene_revision_id,
    second.pins.candidate_scene_revision_id,
  )
  const found = second.graph.findings.find(
    (f) => f.status === 'mismatch' && f.target_label === 'PO-A',
  )
  assert.ok(found)
  assert.deepEqual(
    [found.expected, found.observed, found.difference, found.unit],
    ['1.2', '1.8', '0.6', 'm'],
  )
  assert.equal(found.target.id, po.item_ref.id)
  assert.ok(found.entity_ids.includes('S-A') && found.entity_ids.includes('T-A'))
  assert.ok(
    found.paths.some(
      (p) =>
        p.source_entity_id === 'T-A' && p.steps.some((s) => s.to_ref.id === 'S-A'),
    ),
  )
  assert.ok(
    second.graph.findings.some(
      (f) =>
        f.target_label === 'Q-A' ||
        f.target.kind === 'quantity_row' ||
        f.evidence.some(
          (pin) =>
            pack.files.find(
              (file) => file.source_version_id === pin.source_version_id,
            )?.name === 'planting-quantities.csv',
        ),
    ),
  )
  assert.ok(
    !second.graph.findings.some(
      (f) => f.target_label === 'PO-B' && f.status === 'mismatch',
    ),
  )
  const mismatch = report.locator(
    'details[data-impact-status="mismatch"][data-target-label="PO-A"]',
  )
  const direct = report
    .locator('.impact-line')
    .filter({ hasText: '0.2 → 0.08 m' })
    .first()
  await direct.waitFor()
  await showEvidence(direct, /requirements-draft\.pdf/, /20\s*cm/)
  await showEvidence(direct, /requirements-approved\.pdf/, /8\s*cm/)
  await direct.scrollIntoViewIfNeeded()
  await page.screenshot({ path: output + '/p3-change.png' })
  await mismatch.getByText('0.6 m', { exact: true }).waitFor()
  const sources = []
  sources.push(
    await showEvidence(
      mismatch,
      /purchase-order\.csv.*R2C4/,
      /1\.8/,
      'p3-order.png',
    ),
  )
  sources.push(
    await showEvidence(
      mismatch,
      /(?:support-spec|requirements-approved)\.pdf/,
      /1\.2|1200|120\s*cm/,
    ),
  )
  assert.equal(sources[0].source_version_id, order.source_version_id)
  await mismatch.screenshot({ path: output + '/p3-relations.png' })
  for (const id of ['T-A', 'S-A']) {
    await button(mismatch, id + ' 후보 2D·3D 선택').click()
    await displayed(candidateRevision, id)
  }
  await page.getByTestId('plan').scrollIntoViewIfNeeded()
  await page.screenshot({ path: output + '/p3-scene.png' })

  const cost = second.economics
  const late = 1000000 - 200000 + 600000,
    early = 100000
  assert.deepEqual(
    [
      Number(cost.normal_before.total),
      Number(cost.normal_after.total),
      Number(cost.normal_change),
    ],
    [120000, 100000, 100000 - 120000],
  )
  assert.deepEqual(
    [
      Number(cost.late.total),
      Number(cost.early.total),
      Number(cost.potential_avoidance),
    ],
    [late, early, late - early],
  )
  const schedule = second.schedule
  assert.deepEqual(
    [
      Number(schedule.baseline.finish_days),
      Number(schedule.candidate.finish_days),
      Number(schedule.finish_delta_days),
    ],
    [finish(0), finish(3), finish(3) - finish(0)],
  )
  await button(report, '비용 비교').click()
  await report.getByRole('heading', {name: '합성 시나리오의 잠재 회피비용', exact: true}).waitFor()
  await report
    .getByTestId('impact-avoidance')
    .getByText('1,300,000 KRW', { exact: true })
    .waitFor()
  await report
    .getByTestId('impact-money')
    .screenshot({ path: output + '/p3-costs.png' })
  await button(report, '공정 분석').click()
  await report.getByText('5일 → 6일', { exact: true }).waitFor()
  await report
    .getByRole('link', { name: /schedule\.csv.*R2/ })
    .first()
    .waitFor()
  await report
    .getByTestId('impact-schedule')
    .screenshot({ path: output + '/p3-schedule.png' })
  const historyLink = await report
    .getByRole('link', { name: '이 분석 이력 열기' })
    .getAttribute('href')
  assert.deepEqual((await sceneAndHead()).branch, before.branch)

  const comparison = integrated ? await (await import('./p7-landscape-output.mjs'))
    .compareAlternatives({context,project,branch:before.branch,scene:before.scene,impact:second,output}) : null
  const applied = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/apply'),
  )
  await button(proposal, '미리보기 승인').click()
  const saved = await applied
  assert.equal(saved.status(), 200, await saved.text())
  const receipt = await saved.json()
  await page.reload()
  const after = await sceneAndHead()
  const savedTree = sceneEntity(after.scene, 'T-A')
  assert.equal(after.branch.head_revision_id, candidateRevision)
  assert.equal(property(savedTree, 'root_collar_diameter_m'), 0.08)
  assert.equal(property(savedTree, 'dbh_m'), null)
  for (const other of before.scene.entities.filter((e) => e.entity_id !== 'T-A'))
    assert.deepEqual(sceneEntity(after.scene, other.entity_id), other)
  assert.equal(await bytesHash(order.source_version_id), expectedHash)

  await page.goto('/?' + new URLSearchParams({ project, entity: 'T-A' }))
  await displayed(candidateRevision, 'T-A')
  await pickAnchor(after.scene, 'T-A', 'T-B')
  await pickAnchor(after.scene, 'S-A', 'T-B')

  if (integrated) {
    const pdf = await (await import('./p7-landscape-output.mjs'))
      .exportReport({page,context,project,branch:after.branch,impact:second,output})
    writeFileSync(output+'/at48-a.json',JSON.stringify({project,inputs,comparison,pdf,
      receipt:receipt.receipt_id, revision:after.branch.head_revision_id,
      proposal:e06id, preview:preview.preview_id, impact:second.run_id,
      costs:cost,schedule, modes:['fixture_replay','local_rules','developer_automation']},null,2))
  }
  await page.goto(historyLink)
  await report.getByText('현재 저장 기준', { exact: true }).waitFor()
  await button(page, '업무 기준').click()
  const switchBasis = page.waitForResponse(
    (r) => r.request().method() === 'PUT' && r.url().endsWith('/impact-basis'),
  )
  await button(page, '활성 기준 해제').click()
  assert.equal((await switchBasis).status(), 200)
  await page.goto(historyLink)
  await report.getByText('과거 기준', { exact: true }).waitFor()
  for (const frozen of [one, second])
    assert.deepEqual(await get('/change-impact-runs/' + frozen.run_id), {
      ...frozen,
      freshness: 'stale',
    })
  const data = {
    browser: browser.version(),
    platform: process.platform,
    project,
    run_ids: [one.run_id, second.run_id],
    mode: e06.fingerprint.execution_mode,
    live_calls: 0,
    receipt: receipt.receipt_id,
    base_revision: before.branch.head_revision_id,
    candidate_revision: candidateRevision,
    preview: preview.preview_id,
    basis: second.pins.impact_basis_version_id,
    base_quantity: second.pins.base_quantity_run_id,
    candidate_quantity: second.pins.candidate_quantity_run_id,
    tree: { id: 'T-A', root_collar_m: [0.2, 0.08], dbh_m: null },
    related: found.entity_ids,
    order: {
      id: found.target_label,
      approved_m: found.expected,
      ordered_m: found.observed,
      difference_m: found.difference,
      unchanged_sha256: expectedHash,
      sources,
    },
    krw: {
      before: cost.normal_before.total,
      after: cost.normal_after.total,
      normal_change: cost.normal_change,
      early: cost.early.total,
      late: cost.late.total,
      synthetic_potential: cost.potential_avoidance,
    },
    days: [
      schedule.baseline.finish_days,
      one.schedule.candidate.finish_days,
      schedule.candidate.finish_days,
    ],
    freshness: ['candidate', 'current', 'stale'],
  }
  writeFileSync(output + '/p3-browser.json', JSON.stringify(data, null, 2) + '\n')
  console.log(JSON.stringify(data, null, 2))
} catch (error) {
  console.error('P3 browser stage', {
    project,
    url: page.url(),
    alert: (await page.getByRole('alert').allTextContents()).join(' | '),
    status: (await page.getByRole('status').allTextContents()).join(' | '),
  })
  throw error
} finally {
  await browser.close()
}
