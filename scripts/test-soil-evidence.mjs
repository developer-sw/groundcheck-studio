import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

// Make a private synthetic project for this run. The three native DXF TEXT
// handles are independent source records for survey A, survey B and the species.
const quotes = [
  '합성 조사 A. (0,0)~(10,10) 유효 토심 1.0m.',
  '합성 조사 B. (7,0)~(9,10) 유효 토심 0.6m.',
  '합성 식재 제원. 시료 수목의 필요 근분 깊이 0.8m.',
]
const originals = [
  '주 출입구에서 놀이터까지 보행로 폭 1.5m 이상',
  '기존 수목 8개 유지',
  '관로 깊이 미상',
]
let dxf = readFileSync('fixtures/requirements/brief-draft.dxf', 'utf8')
for (const [i, old] of originals.entries()) {
  assert.ok(dxf.includes(old))
  dxf = dxf.replace(old, quotes[i])
}
const bytes = Buffer.from(dxf, 'utf8')
const hash = createHash('sha256').update(bytes).digest('hex')
const fixture = JSON.parse(readFileSync('fixtures/demo_bundle.json', 'utf8'))
const dir = '.local/acceptance'
mkdirSync(dir, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const client = await browser.newContext({
  baseURL: 'http://127.0.0.1:5173',
  viewport: { width: 1480, height: 1050 },
})
const page = await client.newPage()
page.setDefaultTimeout(30000)
const button = (name) => page.getByRole('button', { name, exact: true })
let project
async function api(method, path, data, headers = {}) {
  const r = await client.request.fetch('/api/v1/projects/' + project + path, {
    method,
    data,
    headers: { 'Idempotency-Key': randomUUID(), ...headers },
  })
  assert.ok(
    r.ok(),
    path + ' ' + r.status() + ' ' + (await r.text()).slice(0, 170),
  )
  return r.json()
}
async function head() {
  const b = await api('GET', '/branches/branch_main')
  return { b, c: await api('GET', '/contexts/' + b.active_review_context_id) }
}
const rect = (x0, y0, x1, y1) => ({
  type: 'polygon',
  rings: [
    [
      [x0, y0],
      [x1, y0],
      [x1, y1],
      [x0, y1],
      [x0, y0],
    ],
  ],
})
const prop = (key, value, id) => ({
  key,
  value,
  unit: 'm',
  state: 'known',
  evidence_ids: [id],
})
function entity(kind, id, label, geom, props, refs) {
  return {
    ...structuredClone(fixture.scene.entities.find((e) => e.kind === kind)),
    entity_id: id,
    label,
    geometry: geom,
    properties: props,
    evidence_ids: refs,
    locked: false,
    catalog_item_id: null,
  }
}
async function add(entities) {
  const { b, c } = await head()
  const change = await api('POST', '/change-sets', {
    change_set_id: randomUUID(),
    project_id: project,
    branch_id: 'branch_main',
    base_scene_revision_id: b.head_revision_id,
    base_review_context_id: c.review_context_id,
    origin: 'manual',
    reason: '합성 토심 회귀 시료 배치',
    commands: entities.map((e) => ({
      type: 'add_entity',
      entity: e,
      requirement_ids: [],
    })),
    evidence_ids: [...new Set(entities.flatMap((e) => e.evidence_ids))],
  })
  const {
    preview_id,
    candidate_sha256,
    payload_sha256,
    base_review_context_id,
  } = await api('POST', '/change-sets/' + change.change_set_id + '/preview')
  return api(
    'POST',
    '/branches/branch_main/change-sets/' + change.change_set_id + '/apply',
    {
      preview_id,
      candidate_sha256,
      payload_sha256,
      base_review_context_id,
      acknowledged_finding_ids: [],
    },
    { 'If-Match': '"' + b.branch_version + '"' },
  )
}
async function report() {
  await page.goto('/?project=' + project)
  const toggle = button('검사·수량')
  await toggle.waitFor()
  if ((await toggle.getAttribute('aria-expanded')) !== 'true')
    await toggle.click()
  const queued = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/checks'),
  )
  await button('검사 실행').click()
  const job = await (await queued).json()
  const panel = page.locator(
    '[data-testid="check-result"][data-run-id="' + job.job_id + '"]',
  )
  await panel.waitFor({ timeout: 60000 })
  const run = await api('GET', '/checks/' + job.job_id)
  // Read the persisted worker output from PostgreSQL independently of the API.
  const sql =
    "SELECT document->'findings' FROM spatial_results WHERE project_id=:'pid' AND run_id=:'rid';"
  const saved = execFileSync(
    'docker',
    [
      'compose',
      'exec',
      '-T',
      'db',
      'psql',
      '-XAt',
      '-U',
      'groundcheck',
      '-d',
      'groundcheck',
      '-v',
      'ON_ERROR_STOP=1',
      '-v',
      'pid=' + project,
      '-v',
      'rid=' + job.job_id,
      '-f',
      '-',
    ],
    { encoding: 'utf8', input: sql },
  )
  assert.deepEqual(JSON.parse(saved), run.findings)
  return { run, panel }
}

try {
  await page.goto('/')
  await page
    .getByLabel('프로젝트 이름', { exact: true })
    .fill('합성 토심 자료 대조 ' + randomUUID().slice(0, 8))
  await button('프로젝트 만들기').click()
  await page.waitForURL((url) => url.searchParams.has('project'))
  project = new URL(page.url()).searchParams.get('project')
  await page.getByRole('link', { name: '자료 반입', exact: true }).click()
  await page
    .getByLabel('원본 파일', { exact: true })
    .setInputFiles({
      name: '합성 토심 조사와 식재 제원.dxf',
      mimeType: 'image/vnd.dxf',
      buffer: bytes,
    })
  await page.getByLabel('합성 시연 자료').check()
  const stored = page.waitForResponse(
    (r) =>
      r.request().method() === 'POST' && r.url().endsWith('/uploads/finalize'),
  )
  await button('업로드 및 반입').click()
  const src = await (await stored).json()
  assert.equal(src.sha256, hash)
  await page
    .getByTestId('import-job')
    .and(page.locator('[data-status="succeeded"]'))
    .waitFor({ timeout: 90000 })
  const jid = new URL(page.url()).searchParams.get('job')
  const items = (await api('GET', '/imports/' + jid + '/candidates')).items
  const anchors = []
  for (const [i, quote] of quotes.entries()) {
    const handle = String(30 + i)
    const row = items.find((v) => v.feature?.key === handle)
    assert.ok(row, 'DXF handle ' + handle)
    const anchor = await api('GET', '/evidence/' + row.feature.evidence_id)
    assert.equal(anchor.source_version_id, src.source_version_id)
    assert.equal(anchor.quote, quote)
    anchors.push(anchor.evidence_id)
  }
  const [surveyA, surveyB, root] = anchors
  const { b, c } = await head()
  const manifest = await api(
    'GET',
    '/source-manifests/' + c.source_manifest_version_id,
  )
  manifest.source_manifest_version_id = randomUUID()
  manifest.source_version_ids.push(src.source_version_id)
  await api('POST', '/source-manifests', manifest)
  const pack = {
    ...structuredClone(fixture.rule_pack),
    project_id: project,
    rule_pack_version_id: randomUUID(),
    label: '합성 식재 유효토심 검토',
    rules: [
      {
        ...fixture.rule_pack.rules.find(
          (r) => r.evaluator_key === 'soil_depth',
        ),
        parameters: [],
        evidence_ids: [],
      },
    ],
  }
  await api('POST', '/rule-packs', pack)
  const { project_id, review_context_id, ...pins } = c
  await api(
    'PUT',
    '/branches/branch_main/context',
    {
      ...pins,
      base_review_context_id: review_context_id,
      rule_pack_version_id: pack.rule_pack_version_id,
      source_manifest_version_id: manifest.source_manifest_version_id,
    },
    { 'If-Match': '"' + b.branch_version + '"' },
  )
  const trees = [
    ['tree_pass', 3],
    ['tree_missing', 13],
    ['tree_conflict', 8],
  ].map(([id, x]) =>
    entity(
      'tree',
      id,
      id,
      { type: 'point', coordinates: [x, 3] },
      [prop('rootball_depth_m', 0.8, root)],
      [root],
    ),
  )
  await add([
    ...trees,
    entity(
      'zone',
      'soil_a',
      '조사 A',
      rect(0, 0, 10, 10),
      [prop('soil_depth_m', 1, surveyA)],
      [surveyA],
    ),
    entity(
      'zone',
      'soil_b',
      '조사 B',
      rect(7, 0, 9, 10),
      [prop('soil_depth_m', 0.6, surveyB)],
      [surveyB],
    ),
  ])
  const first = await report()
  await add([
    entity('zone', 'playground', '합성 놀이터', rect(0, 0, 15, 10), [], []),
  ])
  const second = await report()
  const stages = []
  for (const { run, panel } of [first, second]) {
    const byTree = (id) =>
      run.findings.find(
        (f) => f.evaluator_key === 'soil_depth' && f.entity_ids.includes(id),
      )
    const good = byTree('tree_pass'),
      missing = byTree('tree_missing'),
      conflict = byTree('tree_conflict')
    assert.deepEqual(
      [good.outcome, good.measured_value, good.threshold_value, good.delta],
      ['pass', 1, 0.8, 0.2],
    )
    assert.deepEqual(good.evidence_ids, [root, surveyA].sort())
    assert.deepEqual(
      [missing.outcome, missing.measured_value, missing.evidence_ids],
      ['unknown', null, [root]],
    )
    assert.ok(missing.missing_inputs.some((v) => v.includes('토심 조사구역')))
    assert.deepEqual(
      [conflict.outcome, conflict.measured_value, conflict.evidence_ids],
      ['unknown', null, [root, surveyA, surveyB].sort()],
    )
    assert.ok(
      conflict.missing_inputs.some(
        (v) => v.includes('상충') && v.includes('0.6 m') && v.includes('1 m'),
      ),
    )
    assert.ok(run.findings.every((f) => !f.entity_ids.includes('playground')))
    if (run === second.run) {
      for (const f of [good, missing, conflict]) {
        const card = panel.locator('[data-finding-id="' + f.finding_id + '"]')
        await card.waitFor()
        assert.equal(await card.getAttribute('data-outcome'), f.outcome)
        assert.deepEqual(
          (
            await card
              .locator('a[data-evidence-id]')
              .evaluateAll((links) => links.map((a) => a.dataset.evidenceId))
          ).sort(),
          f.evidence_ids,
        )
        if (f === good)
          assert.match(
            await card.innerText(),
            /계산값 1 m.*기준 0\.8 m.*차이 \+0\.2 m/,
          )
        if (f === conflict) {
          for (const id of [surveyA, surveyB]) {
            const opened = client.waitForEvent('page')
            await card.locator('a[data-evidence-id="' + id + '"]').click()
            const sourcePage = await opened
            await sourcePage
              .getByTestId('evidence-anchor')
              .getByText(quotes[anchors.indexOf(id)], { exact: true })
              .waitFor({ timeout: 35000 })
            await sourcePage.close()
          }
        }
      }
      await panel.screenshot({ path: dir + '/soil-evidence.png' })
    }
    stages.push({
      context: run.review_context_id,
      scene: run.context.scene_revision_id,
      check: run.check_run_id,
      model: run.fingerprint.engine_version,
      results: [good, missing, conflict],
    })
  }
  writeFileSync(
    dir + '/soil-evidence.json',
    JSON.stringify(
      {
        project,
        browser: browser.version(),
        source: src.source_version_id,
        sha256: hash,
        anchors,
        stages,
      },
      null,
      2,
    ) + '\n',
  )
  console.log(
    'Soil survey overlap, missing sources, conflicting sources and immutable DB results verified.',
    project,
  )
} finally {
  await browser.close()
}
