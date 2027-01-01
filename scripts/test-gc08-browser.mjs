// Deterministic sunlight transport races. Only the isolated QA web assets are
// fetched. All API requests use synthetic fixtures, including both drawings.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright'
import {
  emptyBuildingDetails,
  isolatedStudio,
  siteResponses,
} from './site-browser-fixtures.mjs'

const baseURL = process.env.STUDIO_TEST_URL
const productionQA = baseURL === 'http://127.0.0.1:28326'
if (!productionQA) isolatedStudio(baseURL)
assert.equal(process.env.CHROME_CHANNEL, 'chrome')
const bundle = JSON.parse(
  readFileSync(
    new URL('../fixtures/demo_bundle.json', import.meta.url),
    'utf8',
  ),
)
const project = 'sun-race'
const root = '/api/v1/projects/' + project
const revision = 'scene-new'
const archive = root + '/scenes/' + revision
const context = bundle.review_context
const building = {
  ...bundle.scene.entities.find((e) => e.kind === 'building'),
  cad_class: 'building',
}
const hash = (obj) =>
  createHash('sha256').update(JSON.stringify(obj)).digest('hex')
const scene = (id, parent) => ({
  ...bundle.scene,
  project_id: project,
  scene_revision_id: id,
  parent_revision_id: parent,
  entities: [building],
})
const roles = ['base', 'green', 'primary', 'planting', 'facility']
const files = [...roles, 'replacement'].map((source_version_id) => ({
  source_version_id,
  name: source_version_id + '.dxf',
  sha256: hash(source_version_id),
  kind: 'dxf',
  data_policy: 'external_ai_disabled',
}))
const get = new Map([
  [root, { ...bundle.project, project_id: project }],
  [
    root + '/branches/branch_main',
    { ...bundle.branch, project_id: project, head_revision_id: revision },
  ],
  [root + '/membership', { role: 'viewer', user_id: 'local-viewer' }],
  [
    root + '/contexts/' + context.review_context_id,
    { ...context, project_id: project, scene_revision_id: revision },
  ],
  [root + '/catalogs/' + context.catalog_version_id, bundle.catalog],
  [
    root + '/source-manifests/' + context.source_manifest_version_id,
    bundle.source_manifest,
  ],
  [root + '/branches/branch_main/receipts/latest', { receipt: null }],
  [root + '/sources', { items: files, next_cursor: null }],
  ...bundle.evidence.map((a) => [root + '/evidence/' + a.evidence_id, a]),
  ...bundle.sources.map((a) => [root + '/sources/' + a.source_version_id, a]),
  [archive, scene(revision, 'scene-old')],
  [archive + '/facades', { scene_revision_id: revision, buildings: [] }],
  [root + '/scenes/scene-old', scene('scene-old', null)],
])
function landscape(params) {
  return {
    scene_revision_id: revision,
    calibration_id: 'synthetic',
    matrix: [1, 0, 0, 0, 1, 0, 0, 0, 1],
    checks: [],
    drawings: roles.map((role) => ({
      role,
      ...files.find((f) => f.source_version_id === (params.get(role) || role)),
    })),
    layers: {
      trees: [],
      differences: [],
      schedule: [],
      levels: [],
      areas: [],
      fixtures: [],
      lines: [],
      tree_notes: [],
      ground_notes: [],
      bearings: [],
    },
  }
}
function result(body) {
  const { light, locations } = body
  const date = light.mode === 'date'
  const at = (minute) => (minute >= 1000 ? 'night' : 'clear')
  const state = date ? at(light.minute) : 'clear'
  const zone = {
    entity_id: building.entity_id,
    zone_id: null,
    label: building.label,
    roof_m: 24,
    rings: building.geometry.rings,
    evidence_ids: building.evidence_ids,
  }
  function model(mode) {
    return {
      mode,
      revision_id: mode === 'reference' ? body.reference_revision_id : revision,
      zones: [zone],
      rays: locations.map(() => ({
        state,
        hit: null,
        passed: [],
        ties: [],
        reason: null,
      })),
      tree_states: [],
      timeline: date
        ? locations.map(() =>
            Array.from({ length: 600 }, (_, i) => at(i + 480)),
          )
        : [],
      areas: {
        site_m2: 1660,
        excluded_m2: 660,
        ground_m2: 1000,
        shadow_m2: 0,
        clear_m2: state === 'night' ? 0 : 1000,
        night_m2: state === 'night' ? 1000 : 0,
        shadow_polygons: [],
        common_m2: null,
        common_shadow_m2: null,
        other_shadow_m2: null,
        both_shadow_m2: null,
        neither_shadow_m2: null,
        only_shadow_m2: null,
        other_only_shadow_m2: null,
        only_ground_m2: null,
        other_only_ground_m2: null,
        only_ground_polygons: [],
        other_only_ground_polygons: [],
      },
    }
  }
  const azimuth = date
    ? (light.minute + light.north_deg) % 360
    : light.azimuth_deg
  return {
    scene_revision_id: revision,
    calibration_id: body.calibration_id,
    input_hash: hash(body),
    algorithm: 'mock-races',
    assumptions: ['합성 경합 시험'],
    azimuth_deg: azimuth,
    cad_azimuth_deg: azimuth,
    true_azimuth_deg: date ? light.minute % 360 : null,
    elevation_deg: state === 'night' ? -1 : 45,
    locations,
    trees: [],
    models: [
      'zones',
      'maximum',
      ...(body.reference_revision_id ? ['reference'] : []),
    ].map(model),
  }
}

const current = siteResponses(
  project,
  context.review_context_id,
  landscape(new URLSearchParams()),
)
const nextContext = 'review-replacement'
get.set(root + '/contexts/' + nextContext, {
  ...context,
  project_id: project,
  scene_revision_id: revision,
  review_context_id: nextContext,
})
const next = landscape(new URLSearchParams({ primary: 'replacement' }))
const replacement = siteResponses(project, nextContext, next)
const candidate = siteResponses(project, context.review_context_id, next, true)
get.set(
  root + '/scenes/scene-old/landscape-binding',
  siteResponses(project, 'review-old', {
    ...current.layers,
    scene_revision_id: 'scene-old',
  }).connection,
)

const browser = await chromium.launch({ channel: 'chrome' })
const ctx = await browser.newContext({
  baseURL,
  serviceWorkers: 'block',
  viewport: { width: 1650, height: 1170 },
})
ctx.setDefaultTimeout(15000)
const page = await ctx.newPage()
const errors = []
page.on('pageerror', (e) => errors.push(e.message))
// Deliberately emulate a transport which can still resolve after the
// application's AbortSignal. The SDK receives the late response itself.
await page.addInitScript(() => {
  const send = window.fetch.bind(window)
  const logs = [],
    gates = []
  window.race = { logs, release: (i) => gates[i]() }
  window.fetch = async (input, init) => {
    const req = new Request(input, init)
    if (!req.url.endsWith('/sunlight')) return send(req)
    const entry = { index: logs.length }
    logs.push(entry)
    req.signal.addEventListener(
      'abort',
      () => {
        entry.cancelled = true
      },
      { once: true },
    )
    const gate = new Promise((resolve) => {
      gates[entry.index] = resolve
    })
    const res = await send(
      new Request(req, { signal: new AbortController().signal }),
    )
    entry.status = res.status
    entry.content = await res.clone().json()
    await gate
    entry.delivered = performance.now()
    return res
  }
})
let fail = false
const issued = []
await ctx.route('**/*', (route) => {
  const req = route.request(),
    url = new URL(req.url()),
    path = url.pathname
  if (url.origin !== baseURL) return route.abort()
  if (req.method() === 'GET') {
    if (!path.startsWith('/api/')) {
      if (!productionQA || path === '/' || path.startsWith('/assets/'))
        return route.continue()
      return route.abort()
    }
    const stored =
      url.searchParams.get('review_context_id') === nextContext
        ? replacement
        : current
    if (path === archive + '/building-details')
      return route.fulfill({
        json: emptyBuildingDetails(url, stored.connection),
      })
    if (path === archive + '/landscape-binding')
      return route.fulfill({ json: stored.connection })
    if (path === archive + '/landscape') {
      const data =
        url.searchParams.get('comparison') === 'true' ? candidate : stored
      assert.equal(
        url.searchParams.get('primary'),
        data.connection.binding.primary,
      )
      return route.fulfill({ json: data.layers })
    }
    if (get.has(path))
      return route.fulfill({
        json: get.get(path),
        headers: { etag: '"sample"' },
      })
  }
  if (req.method() === 'POST' && path === archive + '/landscape-binding') {
    const request = req.postDataJSON()
    assert.equal(request.action, 'check')
    assert.deepEqual(request.binding, candidate.connection.binding)
    return route.fulfill({ json: candidate.connection })
  }
  if (req.method() === 'POST' && path === archive + '/sunlight') {
    const body = req.postDataJSON()
    issued.push(body)
    if (fail) {
      fail = false
      return route.fulfill({
        status: 503,
        json: {
          code: 'MOCK_TRANSIENT',
          message: '합성 응답 실패',
          request_id: 'race',
          retryable: true,
          details: [],
        },
      })
    }
    return route.fulfill({ json: result(body) })
  }
  errors.push(req.method() + ' ' + path)
  return route.abort()
})
const tools = page.getByTestId('sun-tools')
const click = (name) => tools.getByRole('button', { name, exact: true }).click()
const field = (name) => tools.getByLabel(name, { exact: true })
const at = (time) => field('태양 시각').fill(time)
const events = () => page.evaluate(() => window.race.logs)
const paint = () =>
  page.evaluate(
    () =>
      new Promise((done) =>
        requestAnimationFrame(() =>
          requestAnimationFrame(() => requestAnimationFrame(done)),
        ),
      ),
  )
async function send(action, error = false) {
  const i = issued.length
  fail = error
  await action()
  await page.waitForFunction((i) => window.race.logs[i]?.content, i)
  assert.equal((await events())[i].status, error ? 503 : 200)
  assert.equal(issued.length, i + 1)
  return i
}
async function release(i) {
  await page.evaluate((i) => window.race.release(i), i)
  await page.waitForFunction((i) => window.race.logs[i].delivered, i)
  await paint()
}
async function expectCurrent(i) {
  const fingerprint = hash(issued[i])
  await page
    .locator(
      '[data-testid="sun-tools"][data-status="ready"][data-input="' +
        fingerprint +
        '"]',
    )
    .waitFor()
  const panel = page.getByTestId('sun-results')
  assert.ok((await panel.textContent()).includes(fingerprint))
  if (issued[i].light.mode === 'date') {
    const [h, m] = (await field('태양 시각').inputValue())
      .split(':')
      .map(Number)
    assert.equal(h * 60 + m, issued[i].light.minute)
  }
}
async function show(i) {
  await release(i)
  await expectCurrent(i)
  return i
}
async function empty(status) {
  await page
    .locator('[data-testid="sun-tools"][data-status="' + status + '"]')
    .waitFor()
  assert.equal(await tools.getAttribute('data-input'), null)
  assert.equal(await page.getByTestId('sun-results').count(), 0)
}
try {
  await page.goto(
    '/?' +
      new URLSearchParams({
        project,
        view: 'scene',
        display: 'plan',
        revision,
        site: roles.slice(1).join(','),
      }),
  )
  await show(await send(() => click('건물 일조')))
  await click('날짜 가정')
  await field('태양 날짜').fill('2029-05-08')
  await field('가정 위도').fill('41.2')
  await field('가정 경도').fill('10')
  await field('시간대').fill('Europe/Rome')
  await field('진북 가정').selectOption('axis')
  const confirm = () => field('위치·진북 가정 확인').check()
  await show(await send(confirm))
  const early = await send(() => at('10:03'))
  const later = await send(() => at('10:05'), true)
  const latest = await show(await send(() => at('10:04')))
  await release(later)
  await expectCurrent(latest)
  await release(early)
  await expectCurrent(latest)
  const sequence = await events()
  assert.ok(
    sequence[latest].delivered < sequence[later].delivered &&
      sequence[later].delivered < sequence[early].delivered,
  )

  // Previously completed A, completed B, then A again. A cache hit is not
  // authorization to show the old result while its replacement is held.
  await show(await send(() => at('10:08')))
  const returning = await send(() => at('10:04'), true)
  assert.deepEqual(issued[returning], issued[latest])
  await paint()
  await empty('waiting')
  await release(returning)
  await empty('failed')
  await show(await send(() => click('다시 계산')))

  // All three input events are in the same animation frame. Unlike the
  // previous sequence, only one request must reach the transport.
  const scrub = await show(
    await send(() =>
      field('태양 시각').evaluate((el) => {
        const set = Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          'value',
        ).set
        for (const value of ['10:15', '10:17', '10:16']) {
          set.call(el, value)
          el.dispatchEvent(new Event('input', { bubbles: true }))
        }
      }),
    ),
  )
  assert.equal(issued[scrub].light.minute, 616)
  assert.equal(issued.length, scrub + 1)

  const old = await send(() => at('10:11'))
  const fault = await send(() => at('10:12'), true)
  await release(fault)
  await empty('failed')
  await release(old)
  await empty('failed')
  const retry = await show(await send(() => click('다시 계산')))
  assert.deepEqual(issued[retry], issued[fault])
  const a = await send(() => at('13:00'))
  const b = await send(() => at('13:01'))
  const same = await show(await send(() => at('13:00')))
  assert.deepEqual(issued[same], issued[a])
  await release(a)
  await release(b)
  await expectCurrent(same)

  const previous = await send(() => at('13:07'))
  const compare = await show(
    await send(() => field('비교 장면').selectOption('scene-old')),
  )
  await release(previous)
  await expectCurrent(compare)
  assert.equal(issued[compare].reference_revision_id, 'scene-old')
  assert.equal(issued[compare].reference_review_context_id, 'review-old')
  assert.deepEqual(issued[compare].light, issued[previous].light)

  const beforeNorth = await send(() => at('13:17'))
  await field('진북 가정').selectOption('custom')
  await field('가정 북쪽 각도').fill('20')
  await empty('waiting')
  const north = await show(await send(confirm))
  await release(beforeNorth)
  await expectCurrent(north)
  assert.equal(issued[north].light.north_deg, 20)

  await page.getByRole('button', { name: '연결 판본', exact: true }).click()
  const beforeDrawing = await send(() => at('13:20'))
  await page
    .getByLabel('교목 판본', { exact: true })
    .selectOption('replacement')
  await page.getByTestId('connection-check').click()
  await page.getByRole('button', { name: '저장 없이 비교' }).click()
  await page
    .locator('[data-testid="site-tools"][data-status="comparison"]')
    .waitFor()
  // An alternate file chosen by a viewer cannot start a design study.
  await release(beforeDrawing)
  assert.equal(issued.length, beforeDrawing + 1)
  assert.equal(await page.getByTestId('sun-results').count(), 0)
  await page.getByTestId('connection-toggle').click()
  const resumed = await show(
    await send(() => page.getByTestId('connection-toggle').click()),
  )
  assert.equal(issued[resumed].drawing_ids[2], 'primary')
  assert.deepEqual(issued[resumed].light, issued[beforeDrawing].light)

  const off = await send(() => at('13:30'))
  await click('건물 일조')
  await release(off)
  await empty('off')
  const back = await show(await send(() => click('건물 일조')))
  assert.deepEqual(issued[back], issued[off])
  assert.ok((await events()).every((e) => e.delivered))

  // Only a separately saved review context can change the input set. Delay
  // delivery in the original tab until the replacement result is visible.
  const oldReading = await send(() => at('13:34'))
  const second = await ctx.newPage()
  second.on('pageerror', (e) => errors.push(e.message))
  await second.goto(
    '/?' +
      new URLSearchParams({
        project,
        view: 'scene',
        revision,
        branch: 'branch_main',
        reviewContext: nextContext,
      }),
  )
  await second.getByRole('button', { name: '건물 일조' }).click()
  const bar = second.getByTestId('sun-tools')
  await second
    .locator('[data-testid="sun-tools"][data-status="ready"]')
    .waitFor()
  const rebind = issued.at(-1)
  assert.equal(rebind.drawing_ids[2], 'replacement')
  assert.equal(rebind.review_context_id, nextContext)
  assert.deepEqual(rebind.light, issued[0].light)
  await release(oldReading)
  assert.equal(await bar.getAttribute('data-input'), hash(rebind))
  await expectCurrent(oldReading)
  assert.deepEqual(errors, [])
  assert.ok((await events()).every((e) => e.delivered))
  console.log(
    'GC08 synthetic Chrome PASS · controlled late success/error, retry, A→B→A, revision, north, drawing, off/on',
  )
} finally {
  if (errors.length) console.error(errors)
  await browser.close()
}
