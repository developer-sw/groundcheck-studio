// One new synthetic project. Only the landscape link and layer GETs are mocked.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { chromium } from 'playwright'
import {
  emptyBuildingDetails,
  isolatedStudio,
  siteResponses,
} from './site-browser-fixtures.mjs'

const baseURL = process.env.STUDIO_TEST_URL
isolatedStudio(baseURL)
assert.equal(process.env.CHROME_CHANNEL, 'chrome')
const dxf = execFileSync(process.env.PYTHON || 'python', [
  '-c',
  "import runpy, sys; runpy.run_path('scripts/generate-gc01.py')['drawing']().write(sys.stdout)",
])
const pins = {
  green: 'qa-green',
  primary: 'qa-primary',
  planting: 'qa-planting',
  facility: 'qa-facility',
}
function study(revision) {
  const species = '합성단풍',
    spec = 'H4 W2'
  return {
    scene_revision_id: revision,
    calibration_id: 'synthetic',
    matrix: [1, 0, 0, 0, 1, 0, 0, 0, 1],
    checks: [],
    drawings: Object.entries({ base: 'qa-building', ...pins }).map(
      ([role, source_version_id]) => ({
        role,
        source_version_id,
        name: source_version_id + '.dxf',
        sha256: createHash('sha256')
          .update(role === 'base' ? dxf : source_version_id)
          .digest('hex'),
      }),
    ),
    layers: {
      trees: [
        {
          species,
          spec,
          path: 'tree-A',
          xy: [14, 15],
          height_m: 4,
          width_m: 2,
          symbol_m: 3,
          habit: 'deciduous',
          group: 'group-A',
          block: 'symbol-A',
          raw_name: species,
          schedule: 'row-A',
          match: 'unmatched',
          match_path: null,
          match_xy: null,
        },
      ],
      differences: [
        {
          species,
          spec,
          key: 'diff-A',
          left: ['tree-A'],
          distance_m: 5,
          leaders: [],
          right: [{ path: 'tree-B', xy: [17, 11], raw_name: species }],
        },
      ],
      schedule: [
        { species, spec, path: 'row-A', placed: 1, listed: 1, credited: 2 },
      ],
      levels: [
        { path: 'mark-A', xy: [13, 13], label: 'EL +1.0', inside: true },
      ],
      tree_notes: [],
      ground_notes: [],
      areas: [],
      fixtures: [],
      lines: [],
    },
  }
}

const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({
  baseURL,
  viewport: { width: 1740, height: 1180 },
  serviceWorkers: 'block',
})
context.setDefaultTimeout(20000)
const page = await context.newPage()
const errors = []
page.on('pageerror', (error) => errors.push(error.message))
const click = (name) => page.getByRole('button', { name, exact: true }).click()
const param = (key) => new URL(page.url()).searchParams.get(key)
const requests = []
let endpoint, revision, scope, responses
await context.route('**/*', (route) => {
  const req = route.request(),
    url = new URL(req.url())
  if (url.origin !== baseURL) return route.abort()
  if (
    endpoint &&
    req.method() === 'GET' &&
    url.pathname ===
      endpoint.slice(0, -'/landscape'.length) + '/building-details'
  )
    return route.fulfill({
      json: emptyBuildingDetails(url, responses.connection),
    })
  if (req.method() === 'GET' && url.pathname === endpoint + '-binding') {
    assert.deepEqual(Object.fromEntries(url.searchParams), scope)
    return route.fulfill({ json: responses.connection })
  }
  if (req.method() !== 'GET' || url.pathname !== endpoint)
    return route.continue()
  requests.push(Object.fromEntries(url.searchParams))
  return route.fulfill({ json: responses.layers })
})

async function runImport(action) {
  const previous = param('job')
  await click(action)
  await page.waitForURL(
    (url) =>
      url.searchParams.has('job') && url.searchParams.get('job') !== previous,
  )
  await page
    .locator('[data-testid=import-job][data-status=succeeded]')
    .waitFor({ timeout: 90000 })
  await page.getByRole('heading', { name: '후보 검수' }).waitFor()
}
async function importBuilding() {
  await page.goto('/')
  await page
    .getByLabel('프로젝트 이름', { exact: true })
    .fill('합성 조경 확인 ' + randomUUID().slice(0, 8))
  await click('프로젝트 만들기')
  await page.waitForURL((url) => url.searchParams.has('project'))
  const project = param('project')
  await page.getByRole('link', { name: '자료 반입', exact: true }).click()
  await page.getByLabel('원본 파일', { exact: true }).setInputFiles({
    name: 'qa-building.dxf',
    mimeType: 'image/vnd.dxf',
    buffer: dxf,
  })
  await page.getByLabel('합성 시연 자료').check()
  await page.getByLabel('반복 CAD 블록을 인스턴스로 반입').check()
  await runImport('업로드 및 반입')
  const mapping = page.locator('.cad-review')
  await mapping.locator('summary').first().click()
  for (const [layer, target] of [
    ['OUTLINE', 'building'],
    ['TEXT', 'building_number'],
    ['LEVEL', 'building_floor'],
  ]) {
    await mapping.getByLabel('레이어').selectOption('REVIEW_' + layer)
    await mapping.getByLabel('장면 분류').selectOption(target)
    await click('매핑 규칙 추가')
  }
  await runImport('CAD 검수 매핑 저장 및 재반입')
  await page.locator('[data-building-review=ready] input').check()
  await click('자료 기준 활성화')
  await page.getByText('현재 검토 맥락에 포함됨').waitFor()
  await click('선택 후보 미리보기')
  const [applied] = await Promise.all([
    page.waitForResponse(
      (r) => r.request().method() === 'POST' && r.url().endsWith('/apply'),
    ),
    click('장면에 적용'),
  ])
  assert.equal(applied.status(), 200)
  const receipt = await applied.json()
  revision = receipt.scene_revision_id
  scope = {
    branch_id: 'branch_main',
    review_context_id: receipt.review_context_id,
  }
  responses = siteResponses(project, scope.review_context_id, study(revision))
  const scene = '/api/v1/projects/' + project + '/scenes/' + revision
  const saved = await (await context.request.get(scene)).json()
  assert.deepEqual(
    saved.entities.map((e) => e.cad_class),
    ['building'],
  )
  endpoint = scene + '/landscape'
  return '/?project=' + project
}

const tools = page.getByTestId('site-tools')
const info = page.getByTestId('site-info')
async function selected(id) {
  for (const view of ['site-tools', 'plan', 'model', 'site-info']) {
    await page
      .locator('[data-testid=' + view + '][data-site-id="' + id + '"]')
      .waitFor()
  }
  await page.waitForURL(
    (url) => (url.searchParams.get('sitePick') || '') === id,
  )
}
async function toggle(name, next) {
  const button = tools.getByRole('button', { name, exact: true })
  await button.click()
  assert.equal(await button.getAttribute('aria-pressed'), String(next))
}

try {
  assert.equal(
    (await (await context.request.get('/api/v1/health')).json()).status,
    'ok',
  )
  const projectURL = await importBuilding()
  await page.goto(projectURL + '&site=' + Object.values(pins).join(','))
  await tools.getByLabel('조경 검색').fill('합성단풍')
  await tools.locator('[data-item="primary/tree-A"]').click()
  await selected('primary/tree-A')
  assert.match(await info.innerText(), /수고 4 m/)
  assert.match(await info.innerText(), /실수량 1주.*인정 2주/)
  await info.locator('summary').click()
  assert.match(await info.innerText(), /관목 자료 없음/)
  await info.locator('summary').click()
  await toggle('차이만', true)
  await tools.getByRole('button', { name: /1 ↔ 1 · 5\.000 m/ }).click()
  await info.locator('[data-point="planting/tree-B"]').click()
  await selected('planting/tree-B')
  assert.match(await info.innerText(), /qa-planting\.dxf/)
  await page.reload()
  await selected('planting/tree-B')
  await toggle('도면 비교', false)
  await toggle('원기호', true)
  await toggle('표고 주석', true)
  await toggle('조경', false)
  await info.waitFor({ state: 'detached' })
  await toggle('조경', true)
  await click('단지 복귀')
  await selected('')
  await page.goto(projectURL)
  await tools.getByLabel('조경 검색').waitFor()
  const scoped = { ...pins, ...scope, comparison: 'false' }
  assert.deepEqual(requests, [scoped, scoped, scoped])
  assert.deepEqual(errors, [])
  console.log(
    'GC06 synthetic Chrome PASS · building import, 3 scoped layer requests, synchronized selection, comparison, reload, toggles and a saved mapping',
  )
} finally {
  await browser.close()
}
