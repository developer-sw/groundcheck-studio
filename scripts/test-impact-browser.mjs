import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { chromium } from 'playwright'
import { checkEconomicForm } from './impact-browser-economic.mjs'

const output = '.local/acceptance'
mkdirSync(output, { recursive: true })
const slug = 'landscape-support-v1'
const prefix = '/api/v1/projects/'
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL: 'http://127.0.0.1:5173',
  viewport: { width: 1450, height: 1000 },
})
const page = await context.newPage()
page.setDefaultTimeout(25000)
const button = (name) => page.getByRole('button', { name, exact: true })
async function api(method, url, body, extra = {}, expected = 200) {
  const response = await context.request.fetch(url, {
    method,
    data: body,
    headers: { 'Idempotency-Key': randomUUID(), ...extra },
  })
  assert.equal(
    response.status(),
    expected,
    method + ' ' + url + ' ' + (await response.text()).slice(0, 400),
  )
  return response.json()
}
async function submit(path, action, code = 201) {
  const pending = page.waitForResponse(
    (r) =>
      r.request().method() !== 'GET' && new URL(r.url()).pathname.endsWith(path),
    { timeout: 90000 },
  )
  await action()
  const r = await pending
  assert.equal(r.status(), code, (await r.text()).slice(0, 500))
  return r.json()
}
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex')
try {
  await page.goto('/')
  const name = 'P1 합성 검토 ' + randomUUID().slice(0, 8)
  await page.getByLabel('데이터팩 프로젝트명').fill(name)
  const created = page.waitForResponse(
    (r) =>
      r.request().method() === 'POST' &&
      r.url().endsWith('/data-packs/' + slug + '/imports'),
    { timeout: 90000 },
  )
  await button('데이터팩으로 프로젝트 만들기').click()
  assert.equal((await created).status(), 201)
  await page.waitForURL((url) => url.searchParams.get('view') === 'impact')
  const project = new URL(page.url()).searchParams.get('project'),
    base = prefix + project,
    br = base + '/branches/branch_main'
  assert.ok(project)
  const pack = await api('GET', base + '/data-packs/' + slug)
  assert.equal(pack.project_id, project)
  await page.getByRole('heading', { name: '관계·업무 기준', exact: true }).waitFor()
  const manifest = JSON.parse(
    readFileSync('fixtures/p1-landscape/manifest.json', 'utf8'),
  )
  assert.equal(
    pack.manifest_sha256,
    sha(readFileSync('fixtures/p1-landscape/manifest.json')),
  )
  for (const file of pack.files)
    assert.equal(
      file.sha256,
      sha(readFileSync('fixtures/p1-landscape/' + file.name)),
    )
  const branch = await api('GET', br),
    contextId = branch.active_review_context_id
  const originalContext = await api('GET', base + '/contexts/' + contextId)
  assert.ok(!Object.hasOwn(branch, 'active_impact_basis_version_id'))
  assert.equal(
    (await api('GET', br + '/impact-basis')).active_impact_basis_version_id,
    null,
  )
  const graph = await api(
    'GET',
    base + '/dependency-graphs/' + pack.graph_version_id,
  )
  assert.ok(graph.edges.every((e) => e.review_status === 'verified'))
  const template = graph.edges.find(
    (e) => e.from_ref.kind === 'scene_entity' && e.to_ref.kind === 'scene_entity',
  )
  const fromRef = template.from_ref,
    toRef = template.to_ref
  const key = (r) => [r.kind, r.version_id, r.id].join('/')
  await page.getByText('관계 후보 입력', { exact: true }).click()
  await page.getByLabel('출발 대상', { exact: true }).selectOption(key(fromRef))
  await page.getByLabel('도착 대상', { exact: true }).selectOption(key(toRef))
  await page.getByLabel('관계 유형', { exact: true }).selectOption('requires_review')
  await page
    .getByLabel('변경 속성', { exact: true })
    .fill(template.trigger_fields[0])
  await page.getByLabel('적용 범위', { exact: true }).fill('브라우저 검수 · ' + name)
  await page
    .getByLabel('원문 근거 ID', { exact: true })
    .fill(template.evidence[0].evidence_id)
  await button('입력 목록에 추가').click()
  const draft = await submit('/dependency-graphs', () =>
    button('후보 그래프 저장').click(),
  )
  assert.equal(draft.edges[0].review_status, 'candidate')
  await page.getByLabel('그래프 버전').selectOption(draft.graph_version_id)
  const reviewed = await submit('/reviews', () => button('관계 확인').click())
  assert.equal(reviewed.edges[0].review_status, 'verified')
  await page.getByLabel('그래프 버전').selectOption(reviewed.graph_version_id)
  const published = await submit('/publish', () =>
    button('확인된 관계만 발행').click(),
  )
  await page.getByLabel('그래프 버전').selectOption(graph.graph_version_id)
  await page.screenshot({ path: output + '/p1-relations.png' })
  const csvPin = graph.edges
    .flatMap((e) => e.evidence)
    .find((pin) =>
      pack.files.some(
        (f) =>
          f.source_version_id === pin.source_version_id &&
          f.name === 'purchase-order.csv',
      ),
    )
  const sourcePage = context.waitForEvent('page')
  await page.locator('a').filter({ hasText: csvPin.evidence_id }).first().click()
  const opened = await sourcePage
  await opened.getByTestId('evidence-anchor').waitFor()
  const anchor = await api('GET', base + '/evidence/' + csvPin.evidence_id)
  assert.ok(
    (await opened.getByTestId('evidence-anchor').innerText()).includes(
      anchor.locator,
    ),
  )
  await opened.screenshot({ path: output + '/p1-source.png' })
  await opened.close()
  await button('부재·출처').click()
  const provenance = await api('GET', base + '/provenance?limit=100')
  const reference = provenance.items.find(
    (p) => p.data_class === 'public_reference' && p.review_status === 'verified',
  )
  await page.getByLabel('출처 버전').selectOption(reference.provenance_id)
  assert.equal(
    await page.getByRole('link', { name: '공식 자료 열기' }).getAttribute('href'),
    reference.origin_url,
  )
  await page.screenshot({ path: output + '/p1-provenance.png' })
  await button('업무 기준').click()
  const economics = await api(
    'GET',
    base + '/economic-inputs/' + pack.input_version_id,
  )
  const inputId = await checkEconomicForm(page, economics)
  const second = await context.newPage()
  await second.goto(page.url())
  const oldSelect = second.getByLabel('조회할 업무 기준')
  await oldSelect.selectOption(pack.impact_basis_version_id)
  await page.getByText('업무 기준 만들기', { exact: true }).click()
  await page.getByLabel('발행한 그래프').selectOption(published.graph_version_id)
  await page
    .getByLabel('같은 매니페스트의 경제 입력')
    .selectOption(pack.input_version_id)
  await page
    .getByLabel('계산 가정 (한 줄에 한 항목)')
    .fill('같은 자료의 별도 검수 기준')
  const basis = await submit('/impact-bases', () => button('업무 기준 저장').click())
  await page
    .getByLabel('조회할 업무 기준')
    .selectOption(basis.impact_basis_version_id)
  const receipt = await submit(
    '/impact-basis',
    () => button('선택한 기준 활성화').click(),
    200,
  )
  const stale = second.waitForResponse(
    (r) => r.request().method() === 'PUT' && r.url().endsWith('/impact-basis'),
  )
  await second.getByRole('button', { name: '선택한 기준 활성화' }).click()
  assert.equal((await stale).status(), 412)
  await second.getByRole('alert').waitFor()
  await second.close()
  await page.reload()
  await page
    .getByTestId('active-impact-basis')
    .getByText(basis.impact_basis_version_id, { exact: true })
    .waitFor()
  assert.deepEqual(
    originalContext,
    await api(
      'GET',
      base + '/contexts/' + (await api('GET', br)).active_review_context_id,
    ),
  )
  assert.equal((await api('GET', br)).head_revision_id, branch.head_revision_id)
  await page.screenshot({ path: output + '/p1-basis.png' })
  // Independent SQL reads the active pointer, typed dependencies and immutable old draft.
  const sql = `SELECT json_build_object('active',b.active_impact_basis_version_id,'scene',b.head_revision_id,
    'context',b.active_review_context_id,'history',(select count(*) from impact_basis_activations where project_id=b.project_id),
    'draft',(select review_status from dependency_edges where project_id=b.project_id and graph_id=:'draft' limit 1),
    'published',(select count(*) from dependency_edges where project_id=b.project_id and graph_id=:'published' and review_status='verified'))
    FROM branches b WHERE project_id=:'pid' AND branch_id='branch_main';`
  const db = JSON.parse(
    execFileSync(
      'docker',
      [
        'compose',
        'exec',
        '-T',
        'db',
        'psql',
        '-XqAt',
        '-U',
        'groundcheck',
        '-d',
        'groundcheck',
        '-v',
        'ON_ERROR_STOP=1',
        '-v',
        'pid=' + project,
        '-v',
        'draft=' + draft.graph_version_id,
        '-v',
        'published=' + published.graph_version_id,
      ],
      { input: sql, encoding: 'utf8' },
    ),
  )
  assert.deepEqual(db, {
    active: basis.impact_basis_version_id,
    scene: branch.head_revision_id,
    context: contextId,
    history: 1,
    draft: 'candidate',
    published: 1,
  })
  await page
    .getByLabel('조회할 업무 기준')
    .selectOption(pack.impact_basis_version_id)
  const restored = await submit(
    '/impact-basis',
    () => button('선택한 기준 활성화').click(),
    200,
  )
  assert.equal(restored.previous_basis_version_id, basis.impact_basis_version_id)
  assert.equal(restored.active_impact_basis_version_id, pack.impact_basis_version_id)
  const oldBranch = await api('GET', br)
  assert.equal(oldBranch.head_revision_id, branch.head_revision_id)
  assert.equal(oldBranch.active_review_context_id, contextId)
  const history = await api('GET', br + '/impact-basis/history')
  assert.deepEqual(
    history.items.map((h) => h.receipt_id),
    [restored.receipt_id, receipt.receipt_id],
  )
  const audit = {
    browser: browser.version(),
    project,
    manifestSha256: pack.manifest_sha256,
    files: pack.files.length,
    scope: manifest.scope,
    graph: {
      draft: draft.graph_version_id,
      reviewed: reviewed.graph_version_id,
      published: published.graph_version_id,
    },
    csv: {
      version: anchor.source_version_id,
      locator: anchor.locator,
      quote: anchor.quote,
    },
    officialRecord: reference.provenance_id,
    economicInput: {
      id: inputId,
      line: economics.cost_lines.find((l) => l.category === 'wrong_order'),
      scheduleState: 'unknown',
    },
    originalScene: branch.head_revision_id,
    contextId,
    receipt: receipt.receipt_id,
    staleTabStatus: 412,
    db,
    restored: restored.active_impact_basis_version_id,
    restoredReceipt: restored.receipt_id,
    externalModelCalls: 0,
  }
  writeFileSync(output + '/p1-browser.json', JSON.stringify(audit, null, 2) + '\n')
  console.log('P1 browser, API and PostGIS passed', project)
} catch (error) {
  await page.screenshot({ path: output + '/p1-failure.png' })
  throw error
} finally {
  await browser.close()
}
