// Browser-only UI regression. Every project API call is intercepted; no server fixture is created.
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
isolatedStudio(baseURL)
assert.equal(process.env.CHROME_CHANNEL, 'chrome')
const hash = (x) => createHash('sha256').update(JSON.stringify(x)).digest('hex')
const bundle = JSON.parse(
  readFileSync(
    new URL('../fixtures/demo_bundle.json', import.meta.url),
    'utf8',
  ),
)
const base = bundle.scene
const building = {
  ...base.entities.find((e) => e.kind === 'building'),
  cad_class: 'building',
}
const project = 'mock-sun'
const revision = 'scene-B'
const archive = (id) => ({
  ...base,
  project_id: project,
  scene_revision_id: id,
  parent_revision_id: id === revision ? 'scene-A' : null,
  entities: [building],
})
const band = {
  band_id: 'band-A',
  insert_handle: 'A',
  definition_id: 'B',
  block_handle: 'C',
  handle: 'D',
  evidence_id: building.evidence_ids[0],
  axis: 'X',
  source_width_m: 12,
  points: [
    [10, 50],
    [22, 50],
    [22, 51],
    [10, 51],
    [10, 50],
  ],
  breaks_m: [],
  floor_handle: 'F',
  floors: 8,
  warnings: [],
  pieces: [
    {
      piece_id: 'piece-A',
      zone_id: null,
      wall: [
        [10, 50],
        [22, 50],
      ],
      normal: [0, -1],
      start_m: 0,
      end_m: 12,
      gap_m: 0,
      base_m: 0,
      floors: 8,
      floor_height_m: 3,
    },
  ],
}
const facades = {
  scene_revision_id: revision,
  buildings: [{ entity_id: building.entity_id, bands: [band], warnings: [] }],
}
const drawings = ['base', 'green', 'primary', 'planting', 'facility'].map(
  (role) => ({
    role,
    source_version_id: role,
    name: role + '.dxf',
    sha256: hash(role),
  }),
)
const species = '합성목',
  spec = 'H3 W2',
  primary = 'primary/tree-A',
  secondary = 'planting/tree-B'
const xy = { [primary]: [12, 76], [secondary]: [8, 76] }
const site = {
  scene_revision_id: revision,
  calibration_id: 'sample',
  matrix: [1, 0, 0, 0, 1, 0, 0, 0, 1],
  checks: [],
  drawings,
  layers: {
    trees: [
      {
        species,
        spec,
        path: 'tree-A',
        xy: xy[primary],
        height_m: 3,
        width_m: 2,
        symbol_m: 2,
        habit: 'deciduous',
        group: 'G',
        block: 'symbol',
        raw_name: species,
        schedule: 'row',
        match: 'unmatched',
        match_path: null,
        match_xy: null,
      },
    ],
    differences: [
      {
        species,
        spec,
        key: 'pair',
        left: ['tree-A'],
        distance_m: 4,
        leaders: [],
        right: [{ path: 'tree-B', xy: xy[secondary], raw_name: species }],
      },
    ],
    schedule: [
      { species, spec, path: 'row', placed: 1, listed: 1, credited: 1 },
    ],
    levels: [],
    tree_notes: [],
    ground_notes: [],
    areas: [],
    fixtures: [],
    lines: [],
    bearings: [
      {
        role: 'base',
        space: 'model',
        path: 'N',
        definition: 'north',
        rotations_deg: [-15],
        twist_deg: null,
        cad_azimuth_deg: 15,
      },
    ],
  },
}
function result(body) {
  const light = body.light,
    calendar = light.mode === 'date'
  const locations = body.locations.map(({ key }) => ({ key, xy: xy[key] }))
  const zone = {
    entity_id: building.entity_id,
    zone_id: null,
    label: building.label,
    roof_m: 24,
    rings: building.geometry.rings,
    evidence_ids: building.evidence_ids,
  }
  const blocker = zone.entity_id + '/'
  function model(mode) {
    const count = mode === 'maximum' ? 20 : 10
    const state = (key, i) =>
      i >= 570
        ? 'night'
        : i < 2
          ? 'unknown'
          : key === primary && i >= 60 && i < 60 + count
            ? blocker
            : 'clear'
    const at = (key) => state(key, calendar ? light.minute - 480 : 60)
    return {
      mode,
      revision_id: mode === 'reference' ? 'scene-A' : revision,
      zones: [zone],
      rays: locations.map(({ key }) => {
        const hit =
          at(key) === blocker
            ? {
                entity_id: zone.entity_id,
                zone_id: null,
                xy: [12, 72],
                distance_m: 4,
                ray_m: 4,
                roof_m: 24,
              }
            : null
        return {
          state: hit ? 'blocked' : at(key),
          hit,
          passed: [],
          ties: [],
          reason: null,
        }
      }),
      timeline: calendar
        ? locations.map(({ key }) =>
            Array.from({ length: 600 }, (_, i) => state(key, i)),
          )
        : [],
      tree_states: [at(primary), at(secondary)],
      areas: {
        site_m2: 10000,
        excluded_m2: 660,
        ground_m2: 9340,
        shadow_m2: 720,
        clear_m2: 8620,
        night_m2: 0,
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
  const azimuth = light.azimuth_deg ?? 180
  return {
    scene_revision_id: revision,
    calibration_id: site.calibration_id,
    input_hash: hash(body),
    algorithm: 'mock-ui',
    assumptions: ['합성 화면 시험'],
    azimuth_deg: azimuth,
    cad_azimuth_deg: azimuth,
    true_azimuth_deg: calendar ? azimuth - light.north_deg : null,
    elevation_deg: light.elevation_deg ?? 45,
    locations,
    trees: [primary, secondary],
    models: [
      'zones',
      'maximum',
      ...(body.reference_revision_id ? ['reference'] : []),
    ].map(model),
  }
}
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({
  baseURL,
  serviceWorkers: 'block',
  viewport: { width: 1650, height: 1170 },
})
context.setDefaultTimeout(15000)
const page = await context.newPage()
const errors = [],
  requests = []
page.on('pageerror', (e) => errors.push(e.message))
const deferred = () => {
  let resolve
  const promise = new Promise((r) => {
    resolve = r
  })
  return { promise, resolve }
}
const slow = deferred(),
  release = deferred(),
  finished = deferred()
const scenePath = '/api/v1/projects/' + project + '/scenes/'
const root = '/api/v1/projects/' + project
const ctx = bundle.review_context
const anchor = bundle.evidence.find(
  (x) => x.evidence_id === building.evidence_ids[0],
)
const endpoints = new Map([
  [root, { ...bundle.project, project_id: project }],
  [
    root + '/branches/branch_main',
    { ...bundle.branch, project_id: project, head_revision_id: revision },
  ],
  [root + '/membership', { role: 'viewer', user_id: 'local-viewer' }],
  [
    root + '/contexts/' + ctx.review_context_id,
    { ...ctx, project_id: project, scene_revision_id: revision },
  ],
  [
    root + '/source-manifests/' + ctx.source_manifest_version_id,
    { ...bundle.source_manifest, project_id: project },
  ],
  [
    root + '/catalogs/' + ctx.catalog_version_id,
    { ...bundle.catalog, project_id: project },
  ],
  [root + '/branches/branch_main/receipts/latest', { receipt: null }],
  [root + '/evidence/' + anchor.evidence_id, anchor],
  [
    root + '/sources/' + anchor.source_version_id,
    bundle.sources.find(
      (x) => x.source_version_id === anchor.source_version_id,
    ),
  ],
  [scenePath + revision, archive(revision)],
  [scenePath + 'scene-A', archive('scene-A')],
  [scenePath + revision + '/facades', facades],
])
for (const id of [revision, 'scene-A']) {
  const pair = siteResponses(project, 'review-' + id, {
    ...site,
    scene_revision_id: id,
  })
  endpoints.set(scenePath + id + '/landscape-binding', pair.connection)
  endpoints.set(scenePath + id + '/landscape', pair.layers)
}
await context.route('**/*', async (route) => {
  const req = route.request(),
    url = new URL(req.url())
  if (url.origin !== baseURL) return route.abort()
  if (!url.pathname.startsWith('/api/') && req.method() === 'GET')
    return route.continue()
  if (req.method() === 'GET' && url.pathname.endsWith('/building-details')) {
    const link = endpoints.get(
      url.pathname.replace(/building-details$/, 'landscape-binding'),
    )
    return route.fulfill({ json: emptyBuildingDetails(url, link) })
  }
  if (req.method() === 'GET' && endpoints.has(url.pathname))
    return route.fulfill({
      json: endpoints.get(url.pathname),
      headers: { etag: '"mock"' },
    })
  if (
    req.method() !== 'POST' ||
    url.pathname !== scenePath + revision + '/sunlight'
  ) {
    errors.push(req.method() + ' ' + url.pathname)
    return route.abort()
  }
  const body = req.postDataJSON()
  requests.push(body)
  if (body.light.azimuth_deg === 191) {
    slow.resolve()
    await release.promise
    try {
      await route.fulfill({ json: result(body) })
    } finally {
      finished.resolve()
    }
    return
  }
  return route.fulfill({ json: result(body) })
})
const sun = page.getByTestId('sun-tools')
const fill = (name, value) => sun.getByLabel(name, { exact: true }).fill(value)
const click = (name) => sun.getByRole('button', { name, exact: true }).click()
const ready = async (selector) =>
  page
    .locator('[data-testid="sun-tools"][data-status="ready"]' + selector)
    .waitFor()
const sync = async (key) => {
  for (const view of ['site-tools', 'plan', 'model', 'site-info'])
    await page
      .locator('[data-testid="' + view + '"][data-site-id="' + key + '"]')
      .waitFor()
  await ready('[data-key="' + key + '"]')
}
try {
  const query = new URLSearchParams({
    project,
    view: 'scene',
    revision,
    site: drawings
      .slice(1)
      .map((d) => d.source_version_id)
      .join(','),
  })
  await page.goto('/?' + query)
  const facade = page.getByTestId('facade-tools')
  await facade.locator('button[data-band="band-A"]').click()
  await click('건물 일조')
  await ready('[data-mode="zones"]')
  assert.equal(await facade.getAttribute('data-piece'), 'piece-A')
  await page.getByTestId('site-tools').getByLabel('조경 검색').fill(species)
  await page.locator('[data-item="' + primary + '"]').click()
  await sync(primary)
  assert.deepEqual(
    requests.at(-1).locations,
    [primary, secondary].map((key) => ({ key, xy: null })),
  )
  assert.deepEqual(
    requests.at(-1).drawing_ids,
    drawings.map((d) => d.source_version_id),
  )
  await sun.locator('[data-sun-pick="1"]').click()
  await sync(secondary)
  await fill('광원 방위', '191')
  await Promise.race([
    slow.promise,
    page.waitForTimeout(5000).then(() => {
      throw Error('Slow request missing')
    }),
  ])
  await fill('광원 방위', '194')
  const expected = hash({
    ...requests.at(-1),
    light: { mode: 'fixed', azimuth_deg: 194, elevation_deg: 45 },
  })
  await ready('[data-input="' + expected + '"]')
  release.resolve()
  await finished.promise
  await page.evaluate(
    () =>
      new Promise((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(resolve)),
      ),
  )
  assert.equal(await sun.getAttribute('data-input'), expected)
  await sun.getByLabel('비교 장면').selectOption('scene-A')
  await sun.locator('[data-sun-mode="reference"]').click()
  await ready('[data-mode="reference"]')
  assert.equal(requests.at(-1).review_context_id, 'review-' + revision)
  assert.equal(requests.at(-1).reference_review_context_id, 'review-scene-A')
  await click('날짜 가정')
  await fill('태양 날짜', '2027-04-22')
  await fill('가정 위도', '32.7')
  await fill('가정 경도', '130')
  await fill('시간대', 'Asia/Tokyo')
  assert.equal(await sun.getAttribute('data-status'), 'waiting')
  assert.equal(
    requests.some((r) => r.light.mode === 'date'),
    false,
  )
  await sun.getByLabel('위치·진북 가정 확인').check()
  const timeline = page.getByTestId('sun-timeline')
  await timeline.locator('button[data-minute="540"]').click()
  await ready('[data-mode="reference"]')
  assert.equal(await sun.getByLabel('태양 시각').inputValue(), '09:00')
  assert.equal(requests.at(-1).light.minute, 540)
  assert.equal(requests.at(-1).light.north_deg, 15)
  assert.equal(await timeline.getAttribute('data-different-minutes'), '10')
  for (const state of ['clear', 'blocked', 'night', 'unknown'])
    await timeline
      .locator('.solar-time-track [data-sun-state="' + state + '"]')
      .first()
      .waitFor()
  await sun.locator('[data-sun-mode="maximum"]').click()
  assert.equal(await timeline.getAttribute('data-different-minutes'), '20')
  await sun.getByLabel('진북 가정', { exact: true }).selectOption('axis')
  assert.equal(await sun.getAttribute('data-status'), 'waiting')
  await timeline.waitFor({ state: 'detached' })
  await sun.getByLabel('위치·진북 가정 확인').check()
  await ready('[data-mode="maximum"]')
  assert.equal(requests.at(-1).light.north_deg, 0)
  await click('건물 일조')
  await syncOff()
  assert.deepEqual(errors, [])
  console.log(
    'GC07 synthetic Chrome PASS · mock-only archive, facade, two tree positions, stale response, history, north, timeline',
  )
} finally {
  release.resolve()
  if (errors.length) console.error(errors)
  await browser.close()
}
async function syncOff() {
  await page.getByTestId('sun-results').waitFor({ state: 'detached' })
  assert.equal(await sun.getAttribute('data-status'), 'off')
  assert.equal(
    await page.getByTestId('model').getAttribute('data-site-id'),
    secondary,
  )
}
