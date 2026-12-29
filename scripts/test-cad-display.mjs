import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright'
import { placements } from '../apps/web/src/cadPlacements.ts'
import {
  visitCadPaths,
  tiltedCadPlacement,
} from '../apps/web/src/cadDisplayPaths.ts'

// Public synthetic rendering regression. No local project API or CAD source is read.
// Different parent frames can put the same background at one project location.
// Keep both source paths for review, but draw it just once per final placement.
const ref = (owner, localX, projectX) => ({
  owner_source_version_id: owner, target_source_version_id: 'common',
  space: 'model', status: 'resolved', xref_mode: 'attach',
  transform: [1,0,0,0,0,1,0,0,0,0,1,0,localX,0,0,1],
  display_transform: [1,0,projectX,0,1,0],
})
const refs = {
  drawings: ['a','b','common'].map(source_version_id => ({source_version_id})),
  placements: [ref('a', 0, 8), ref('b', 4, 8), ref('a', 10, 18),
    {...ref('b', 15, 19), status: 'registration_required'}],
}
assert.deepEqual(placements([refs]).items.map(p => p.transform[2]), [8,18])
assert.equal(placements([refs]).pendingRegistration, true)
assert.equal(refs.placements.length, 4)
const upgraded = { ...refs, reader_versions: { common: 5 } }
assert.deepEqual(placements([refs]).items.map(p => p.reader), [3,3])
assert.deepEqual(placements([upgraded]).items.map(p => p.reader), [5,5])
for (const mixed of [[refs, upgraded], [upgraded, refs]]) {
  assert.equal(placements(mixed).editionConflict, true)
  assert.deepEqual(placements(mixed).items, [])
}
assert.deepEqual(
  placements([refs, { ...upgraded, placements: [ref('a', 0, 99)] }])
    .items.map(p => [p.reader, p.transform[2]]), [[3,8],[3,18],[5,99]],
)
const seed = JSON.parse(
  readFileSync(
    new URL('../fixtures/demo_bundle.json', import.meta.url),
    'utf8',
  ),
)
const tree = seed.scene.entities.find((e) => e.kind === 'tree')
const source = 'cad-example',
  definition = 'nested-sign',
  origin = [48000000, 73000000]
const objects = Array.from({ length: 17 * 11 }, (_, i) => ({
  ...tree,
  entity_id: 'public-example-' + i,
  label: '합성 심벌 ' + i,
  kind: i === 0 ? 'facility' : 'tree',
  evidence_ids: [],
  properties: [],
  catalog_item_id: null,
  geometry: {
    type: 'point',
    coordinates: [
      origin[0] + (i % 17) * 7.25,
      origin[1] + Math.floor(i / 17) * 7.25,
    ],
  },
  cad_instance: {
    source_version_id: source,
    definition_id: definition,
    block_name: 'Example',
    insert_handle: 'I' + i,
    transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    metres_per_unit: 0.001,
    display_transform: [0.001, 0, 0, 0, 0.001, 0],
  },
  cad_class: i === 0 ? 'facility' : 'tree',
}))
const shape = {
  definition_id: 'leaf',
  name: 'Leaf',
  base_point: [0, 0, 0],
  paths: [
    {
      handle: 'A',
      layer: 'ink',
      points: [
        [-1000, 0, 0],
        [0, 1000, 0],
        [1000, 0, 0],
        [0, -1000, 0],
        [-1000, 0, 0],
      ],
    },
  ],
  placements: [],
  warnings: [],
}
const symbol = {
  ...shape,
  definition_id: definition,
  name: 'Example',
  paths: [],
  placements: [
    {
      handle: 'B',
      layer: 'ink',
      definition_id: 'leaf',
      transform: objects[0].cad_instance.transform,
      insert_point: [0, 0, 0],
      block_name: 'Leaf',
      rotation_deg: 0,
      scale: [1, 1, 1],
      insert_path: ['B'],
      cad_role: 'instance',
    },
  ],
}
// A nested rotation and nonuniform scale must survive definition reuse.
const placement = {
  ...symbol.placements[0],
  transform: [0, 2, 0, 0, -3, 0, 0, 0, 0, 0, 1, 0, 8, 9, 0, 1],
}
const nested = { ...symbol, placements: [placement] }
let firstVertex
const hierarchy = new Map([
  [shape.definition_id, shape],
  [nested.definition_id, nested],
])
assert.equal(
  visitCadPaths(
    hierarchy,
    nested,
    (pts) => {
      firstVertex = pts[0]
    },
    { placements: 8, points: 100 },
  ).limited,
  false,
)
assert.deepEqual(firstVertex, [8, -1991, 0])
assert.equal(
  visitCadPaths(hierarchy, nested, () => {}, { placements: 1, points: 100 })
    .limited,
  true,
)
assert.equal(tiltedCadPlacement(placement.transform), false)
assert.equal(
  tiltedCadPlacement([1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1]),
  true,
)
const p = '/api/v1/projects/' + seed.project.project_id
const scope = new Map([
  [p, seed.project],
  [p + '/membership', { role: 'owner', user_id: 'local-editor' }],
  [p + '/branches/branch_main', seed.branch],
  [p + '/branches/branch_main/receipts/latest', { receipt: null }],
  [
    p + '/contexts/' + seed.review_context.review_context_id,
    seed.review_context,
  ],
  [
    p + '/source-manifests/' + seed.source_manifest.source_manifest_version_id,
    seed.source_manifest,
  ],
  [p + '/catalogs/' + seed.catalog.catalog_version_id, seed.catalog],
  [
    p + '/scenes/' + seed.scene.scene_revision_id,
    { ...seed.scene, entities: objects },
  ],
  [
    p + '/sources/' + source + '/cad-definitions',
    { source_version_id: source, definitions: [shape, symbol] },
  ],
])
// These source-space shapes are independently authored for the boundary review UI.
const repaired = {
  type: 'polygon',
  rings: [
    [
      [0, 0],
      [5, 0],
      [5, 2],
      [0, 2],
      [0, 0],
    ],
  ],
}
const publicRun = 'example-run'
const candidates = ['gap', 'footprint', 'outline'].map((key, i) => ({
  candidate_id: key,
  warnings: [],
  action: 'evidence_only',
  feature: {
    key,
    label: key,
    layer: 'ink',
    geometry: i ? repaired : null,
    attributes: {
      handle: key,
      entity_type: 'HATCH',
      cad_role: 'geometry',
      space: 'model',
      ...(i
        ? {}
        : {
            cad_area_review: {
              state: 'needs_review',
              duplicate_keys: ['footprint'],
              overlap_keys: ['outline'],
            },
            source_boundary_handles: [['outline']],
            cad_topology_proposal: {
              state: 'needs_review',
              method: 'align_edge_endpoints',
              max_gap_source_units: 0.002,
              tolerance_source_units: 0.01,
              gaps: [{ from: [0, 0, 0], to: [0.002, 0, 0], closing: true }],
              geometries: [repaired],
            },
          }),
    },
  },
}))
scope.set(p + '/sources', {
  items: [
    {
      source_version_id: source,
      kind: 'dxf',
      name: 'generated-example.dxf',
      synthetic: true,
      revision_label: '1',
    },
  ],
  next_cursor: null,
})
scope.set(p + '/jobs', {
  items: [
    {
      job_id: publicRun,
      result_id: publicRun,
      source_version_id: source,
      status: 'succeeded',
      adapter_version: 3,
    },
  ],
  next_cursor: null,
})
scope.set(p + '/imports/' + publicRun, {
  import_result_id: publicRun,
  source_version_id: source,
  source_unit: 'mm',
  status: 'partial',
  supported_count: 2,
  unsupported_count: 1,
  warnings: [],
  adapter_version: 3,
  metres_per_unit: 0.001,
})
scope.set(p + '/imports/' + publicRun + '/candidates', {
  items: candidates,
  next_cursor: null,
})
scope.set(p + '/evidence/cited-area', {
  evidence_id: 'cited-area',
  source_version_id: source,
  candidate_id: 'footprint',
  import_result_id: publicRun,
  locator: 'footprint',
  locator_type: 'dxf_entity',
})
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
try {
  const page = await browser.newPage({
    viewport: { width: 1600, height: 1050 },
  })
  const errors = []
  page.on('pageerror', (e) => errors.push(e.name + ': ' + e.message))
  let assets = 0
  await page.route('**/api/v1/**', (r) => {
    const path = new URL(r.request().url()).pathname
    if (path.endsWith('/cad-definitions')) assets++
    if (
      path.endsWith('/candidates') &&
      new URL(r.request().url()).searchParams.has('candidate_id')
    ) {
      const id = new URL(r.request().url()).searchParams.get('candidate_id')
      return r.fulfill({
        json: {
          items: candidates.filter((c) => c.candidate_id === id),
          next_cursor: null,
        },
      })
    }
    if (!scope.has(path))
      return r.fulfill({
        status: 404,
        json: { message: 'Synthetic route unavailable' },
      })
    return r.fulfill({ json: scope.get(path), headers: { etag: '"1"' } })
  })
  const target = objects[76],
    other = objects[83]
  const base = process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173'
  await page.goto(
    base +
      '/?' +
      new URLSearchParams({
        project: seed.project.project_id,
        entity: target.entity_id,
      }),
  )
  const plan = page.getByTestId('plan'),
    model = page.getByTestId('model')
  await plan.locator('canvas').first().waitFor()
  await model.locator('canvas').first().waitFor()
  await page.waitForFunction(
    (n) =>
      Number(
        document.querySelector('[data-testid=model]')?.dataset.instanceCount,
      ) === n,
    objects.length,
  )
  assert.equal(
    await page.locator('.object-scroll').getAttribute('data-object-count'),
    String(objects.length),
  )
  assert.ok((await page.locator('button.object').count()) < objects.length)
  await page.waitForFunction(() =>
    Number.isFinite(
      Number(
        document.querySelector('[data-testid=model] .map-caption')?.dataset
          .screenX,
      ),
    ),
  )
  const projected = await model.evaluate((el) => {
    const cap = el.querySelector('.map-caption'),
      rect = el.getBoundingClientRect()
    return {
      x: rect.x + Number(cap.dataset.screenX),
      y: rect.y + Number(cap.dataset.screenY),
    }
  })
  const xy = other.geometry.coordinates
  const at = await plan.evaluate((el, xy) => {
    const r = el.getBoundingClientRect()
    return {
      x: r.x + Number(el.dataset.originX) + xy[0] * Number(el.dataset.scale),
      y: r.y + Number(el.dataset.originY) - xy[1] * Number(el.dataset.scale),
    }
  }, xy)
  await page.mouse.click(at.x, at.y)
  await page.waitForFunction(
    (id) =>
      document.querySelector('[data-testid=plan]').dataset.selected === id,
    other.entity_id,
  )
  await page.mouse.click(projected.x, projected.y)
  await page.waitForFunction(
    (id) =>
      ['model', 'plan', 'inspector'].every((k) => {
        const attrs = document.querySelector('[data-testid=' + k + ']').dataset
        return (k === 'inspector' ? attrs.entityId : attrs.selected) === id
      }),
    target.entity_id,
  )
  assert.equal(
    Number(await page.getByTestId('inspector').getAttribute('data-x')),
    target.geometry.coordinates[0],
  )
  await plan.getByRole('button', { name: '확대', exact: true }).click()
  assert.ok(
    Number(await plan.getAttribute('data-visible-objects')) <= objects.length,
  )
  const typeFilter = page.getByRole('combobox', {
    name: '2D·3D 표시할 객체 유형',
  })
  await typeFilter.selectOption('facilities')
  await page.waitForFunction(
    (id) =>
      ['plan', 'model', 'inspector'].every((key) => {
        const state = document.querySelector('[data-testid=' + key + ']').dataset
        return (key === 'inspector' ? state.entityId : state.selected) === id
      }),
    objects[0].entity_id,
  )
  assert.equal(await page.locator('button.object').count(), 1)
  assert.equal(await model.getAttribute('data-instance-count'), '1')
  await page.getByRole('button', { name: '선택 객체로 이동' }).click()
  await page.getByRole('button', { name: '전체 단지 맞춤' }).click()
  assert.equal(await typeFilter.inputValue(), 'all')
  await page.waitForFunction(
    (n) =>
      Number(document.querySelector('[data-testid=model]').dataset.instanceCount) === n,
    objects.length,
  )
  assert.equal(assets, 1)
  await page.setViewportSize({ width: 820, height: 1000 })
  await page.waitForFunction(() =>
    ['plan', 'model'].every(
      (view) =>
        document.querySelector('[data-testid=' + view + ']')?.clientWidth > 300,
    ),
  )
  assert.equal(
    await page.evaluate(() => document.documentElement.scrollWidth),
    820,
  )
  await page.setViewportSize({ width: 1600, height: 1050 })
  await page.goto(
    base +
      '/?' +
      new URLSearchParams({
        view: 'sources',
        project: seed.project.project_id,
        source,
        job: publicRun,
      }),
  )
  await page.getByLabel('DXF handle 선택').selectOption('gap')
  const review = page.getByRole('region', { name: 'CAD 경계 검수' })
  assert.match(await review.innerText(), /0\.002 mm/)
  await review
    .getByRole('img', { name: '원래 경계 끝점과 형상 수정 후보 비교' })
    .waitFor()
  await review.getByRole('button', { name: 'footprint' }).click()
  assert.equal(
    await page.getByLabel('DXF handle 선택').inputValue(),
    'footprint',
  )
  await page.goto(
    base +
      '/?' +
      new URLSearchParams({
        view: 'sources',
        project: seed.project.project_id,
        evidence: 'cited-area',
      }),
  )
  await page.waitForFunction(
    () =>
      document.querySelector('select[aria-label="DXF handle 선택"]')?.value ===
      'footprint',
  )
  assert.equal(await page.locator('.source-candidates > div').count(), 1)
  assert.equal(
    await page
      .getByRole('button', { name: '검색 결과 배치 후보 선택' })
      .count(),
    0,
  )
  await page.getByRole('button', { name: '도면 전체 후보 열기' }).click()
  await page.waitForFunction(
    () => document.querySelectorAll('.source-candidates > div').length === 3,
  )
  assert.deepEqual(errors, [])
  console.log(
    'Synthetic CAD display passed: instance mesh picking, canonical XY, shared definition and large list.',
  )
} finally {
  await browser.close()
}
