// Run with node scripts/test-site-picking.mjs. No CAD, network or project.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

const app = await createServer({
  root: fileURLToPath(new URL('../apps/web/', import.meta.url)),
  configFile: false,
  envFile: false,
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
const { memberTop, inDetailExport } =
  await app.ssrLoadModule('/src/siteCanopy.ts')
const { projected } = await app.ssrLoadModule('/src/siteInk.ts')
const { entryEvidence } = await app.ssrLoadModule('/src/entranceEvidence.ts')
const { buildHitIndex, repeatIndex, canvasPoint, samePick } = await app
  .ssrLoadModule('/src/sitePicking.ts')
  .finally(() => app.close())
const line = (x, y, w, h) => [
  [x, y],
  [x + w, y],
  [x + w, y + h],
  [x, y + h],
  [x, y],
]
const surface = (id, paths, kind = 'natural') => ({
  id,
  area: {
    kind,
    drawing: kind === 'detail' ? 'facility' : 'green',
    polygons: paths,
  },
})
const park = (id, u, v) => ({
  id,
  xy: [u / 2, v / 2],
  fixture: {
    kind: 'parking',
    lines: [line(0, 0, u, v), line(0.2 * u, 0.3 * v, 0.2 * u, 0.06 * v)],
  },
})
const scene = [
  surface('upper', [
    [line(0, 0, 6, 4), line(1, 1, 2, 1)],
    [line(-5, -5, 2, 2)],
  ]),
  surface('hollow', [[line(-10, -9, 18, 16)]], 'detail'),
]
const query = (hit, ground, front) =>
  hit({ ground, front, pixelsPerMetre: 100 }).map((q) => q.item.id)
test('component, holes, actual stroke and empty detail interior', () => {
  const hit = buildHitIndex(scene, {})
  assert.deepEqual(query(hit, [-4, -4]), ['upper', 'hollow'])
  assert.deepEqual(query(hit, [1.5, 1.5]), ['hollow'])
  assert.deepEqual(query(hit, [1.03, 1.5]), ['hollow', 'upper'])
  assert.deepEqual(query(hit, [12, 5]), [])
  assert.deepEqual(query(hit, [0.5, 0.5]), ['upper', 'hollow'])
})
test('symbol priority, hidden layer, revision identity and occlusion', () => {
  const front = { id: 'tree', tree: {} }
  const hit = buildHitIndex([front, ...scene], {})
  assert.deepEqual(query(hit, [0.5, 0.5], front), ['tree', 'upper', 'hollow'])
  assert.deepEqual(query(hit, [0.5, 0.5], { ...front }), ['upper', 'hollow'])
  assert.deepEqual(query(hit, undefined, front), ['tree'])
  const isolated = buildHitIndex([front, ...scene], { layer: 'green' })
  assert.deepEqual(query(isolated, [0.5, 0.5], front), ['upper'])
  assert.deepEqual(
    query(buildHitIndex([front, ...scene], { solo: true }), [0.5, 0.5], front),
    [],
  )
})
test('four placements retain distinct reflected corners, marks and a complete cycle', () => {
  const items = [
    park('a', 2, 3),
    park('b', 2, -3),
    park('c', -2, -3),
    park('d', -2, 3),
  ]
  const hit = buildHitIndex(items, {})
  for (const { id, xy, fixture } of items) {
    assert.deepEqual(query(hit, xy), [id])
    assert.deepEqual(query(hit, fixture.lines[1][0]), [id])
  }
  const cursor = [100, 300],
    choices = hit({ ground: [0.005, 0.003], pixelsPerMetre: 30 })
  assert.deepEqual(choices.map((c) => c.item.id).sort(), ['a', 'b', 'c', 'd'])
  const same = { view: 'plan', cursor, choices }
  assert.deepEqual(
    choices.map((c) => repeatIndex(same, same, c.item.id)),
    [1, 2, 3, 0],
  )
  for (const delta of [
    { view: 'model' },
    { cursor: [20, 40] },
    { choices: structuredClone(choices) },
  ])
    assert.equal(
      repeatIndex(same, { ...same, ...delta }, choices[0].item.id),
      0,
    )
})
test('no implicit closing segment on an open reference or automatic acceptance of a repaired interior', () => {
  const open = park('open', 4, 4)
  open.fixture.lines = [open.fixture.lines[0].slice(0, -1)]
  const review = structuredClone(scene[0])
  review.area.repaired = true
  const hit = buildHitIndex([open, review], {})
  assert.deepEqual(query(hit, [2, 3]), [])
  assert.deepEqual(query(hit, [6, 3]), ['upper'])
  assert.deepEqual(query(buildHitIndex([open], {}), [0, 2]), [])
})

test('very large radius does not cancel the chord or erase subsequent segments', () => {
  const a = [3.1, 0.9],
    b = [3.1, 3.9]
  const segments = projected({
    edges: [
      {
        kind: 'arc',
        start: a,
        end: b,
        center: [3.1 + 7.5e14, 2.4],
        sweep_rad: -4e-15,
      },
      { kind: 'line', start: b, end: [4, 4] },
    ],
  })
  assert.equal(segments.length, 2)
  assert.deepEqual(segments[0][0], a)
  assert.deepEqual(segments[0].at(-1), b)
  for (const p of segments[0]) assert.ok(Math.abs(p[0] - a[0]) < 1e-9)
})

test('review a source edge without closing it across a display repair', () => {
  const v = surface('held', [[line(0, 0, 5, 5)]])
  v.area.repaired = true
  v.ink = {
    source: {
      closed: false,
      edges: [
        { kind: 'line', start: [0, 0], end: [0, 4] },
        { kind: 'line', start: [0, 4], end: [4, 4] },
      ],
    },
  }
  const hit = buildHitIndex([v], {})
  assert.deepEqual(query(hit, [3, 4]), ['held'])
  assert.deepEqual(query(hit, [2, 2]), [])
  assert.deepEqual(query(hit, [5, 2]), [])
})

test('an oriented roof is not a circular marker or its bounding box', () => {
  const vertices = [
    [0, -2],
    [2, 0],
    [0, 2],
    [-2, 0],
  ]
  const f = {
    kind: 'pergola',
    inside_detail: true,
    lines: [[...vertices, vertices[0]]],
    canopy: {
      display: 'assumed',
      frame: { corners: vertices },
      members: [{ role: 'roof', centre: [0, 0, 1.8], size: [1, 2, 0.2] }],
    },
  }
  const g = { id: 'cover', fixture: f, xy: [0, 0] }
  const hit = buildHitIndex([g], {})
  assert.deepEqual(query(hit, [1.5, 0]), ['cover'])
  assert.deepEqual(query(hit, [1.5, 1.5]), [])
  assert.deepEqual(query(hit, [-1, 1]), ['cover'])
  assert(inDetailExport(f))
  assert(Math.abs(memberTop(f) - 1.9) < 1e-12)
  const pending = { ...f, canopy: { display: 'withheld', members: [] } }
  assert(!inDetailExport(pending))
  const blocked = buildHitIndex([{ ...g, fixture: pending }], {})
  assert.deepEqual(query(blocked, [0, 0]), [])
  assert.deepEqual(query(blocked, [1, 1]), ['cover'])
  assert(!inDetailExport({ ...f, kind: 'bench' }))
})

test('new overlays keep existing hits and order finite strokes by distance', () => {
  const path = (name, y) => ({
    id: name,
    xy: [2, y],
    annex: {
      category: 'open',
      source: { closed: false },
      points: [
        [0, y],
        [4, y],
        [4, 3],
      ],
    },
  })
  const coverage = surface('bed', [[line(-1, -1, 9, 6)]])
  const ink = [path('left', 0), path('right', 0.02), path('copy', 0.02)]
  const hit = buildHitIndex([coverage, ...ink], {})
  const only = buildHitIndex([coverage, ...ink], { layer: 'annex' })
  assert.deepEqual(query(hit, [2, 0]), ['bed', 'left', 'copy', 'right'])
  assert.deepEqual(query(only, [2, 0.02]), ['copy', 'right', 'left'])
  assert.deepEqual(query(only, [2, 1.5]), [])
  assert.deepEqual(query(only, [-0.06, 0]), [])
  const previous = {
    view: 'plan',
    cursor: [1, 1],
    choices: only({ ground: [2, 0.02], pixelsPerMetre: 100 }),
  }
  assert.equal(repeatIndex(previous, previous, 'copy'), 1)
  assert.equal(repeatIndex(previous, { ...previous, view: 'model' }, 'copy'), 0)
})

test('separate opening strokes, plan hatches and indicators, reject stale associations', () => {
  const matrix = [1, 0, 0, 0, 1, 0, 0, 0, 1]
  const ref = {
    source_version_id: 's',
    source_sha256: 'd',
    matrix,
    calibration_id: 'c',
  }
  const set = { project_id: 'p', scene_revision_id: 'revision' }
  const frame = {
    ...set,
    drawings: [{ role: 'base', source_version_id: 's', sha256: 'd' }],
    matrix,
    calibration_id: 'c',
  }
  const stroke = {
    role: 'base',
    layer: 'C-plan',
    kind: 'LINE',
    relations: [{ entity_id: 'building', distance_m: 0 }],
  }
  const fill = { ...stroke, kind: 'HATCH' }
  const tower = {
    id: 'building',
    strokes: [stroke, fill, { ...stroke, role: 'green' }],
    labels: [],
    grids: [],
    pilotis: [],
  }
  const source = (diff = {}, meta = {}) =>
    entryEvidence(tower, frame, {
      ...set,
      ...meta,
      buildings: [
        {
          entity_id: 'building',
          source: { ...ref, ...diff },
          paths: [
            {
              layer: 'A-OPEN',
              id: 'cross',
              edges: [
                {
                  index: 0,
                  points: [
                    [1, 2],
                    [2, 3],
                  ],
                },
              ],
            },
            { layer: 'reopened', id: 'other', edges: [] },
          ],
        },
      ],
    })
  const matches = source()
  assert.deepEqual(matches.plan, [stroke])
  assert.deepEqual(matches.fills, [fill])
  assert.deepEqual(
    matches.marks.map((i) => i.id),
    ['cross'],
  )
  for (const dirty of [
    { matrix: matrix.slice(1) },
    { matrix: [...matrix.slice(0, -1), 2] },
    { calibration_id: 'different' },
    { source_version_id: 'different' },
    { source_sha256: 'x' },
  ]) {
    assert.deepEqual(source(dirty).opened, [])
  }
  assert.equal(source({}, { scene_revision_id: 'old' }).source, undefined)
  assert.equal(source({}, { project_id: 'other' }).source, undefined)
})

test('use the finite shape of a wide taper in hit testing', () => {
  const mark = {
    id: 'taper',
    xy: [0, 0],
    annex: {
      category: 'placed',
      points: [
        [0, 0],
        [1, 0],
      ],
      source: { closed: false },
      ribbon: {
        ends_m: [2, 0],
        ring: [
          [0, 1],
          [1, 0],
          [0, -1],
        ],
      },
    },
  }
  const hit = buildHitIndex([mark], {})
  assert.deepEqual(query(hit, [0.2, 0.7]), ['taper'])
  assert.deepEqual(query(hit, [0.8, 0.7]), [])
  assert.deepEqual(query(hit, [-0.08, 0]), [])
})

test('keep one surface position across viewport shifts and report only real repeats', () => {
  const item = { id: 'detail/outer' }
  const choices = [{ item }, { item: { id: 'detail/inner' } }]
  const a = {
    view: 'model',
    cursor: canvasPoint({ clientX: 224, clientY: 119 }, { left: 120, top: 52 }),
    choices,
  }
  const b = {
    view: 'model',
    cursor: canvasPoint(
      { clientX: 224, clientY: 170 },
      { left: 120, top: 103 },
    ),
    choices,
  }
  assert.deepEqual(a.cursor, [104, 67])
  assert.equal(samePick(a, b), true)
  assert.equal(repeatIndex(a, b, item.id), 1)
  assert.equal(samePick(a, { ...b, choices: choices.slice().reverse() }), false)
  assert.equal(
    repeatIndex(a, { ...b, choices: choices.slice().reverse() }, item.id),
    0,
  )
  assert.equal(samePick(a, { ...b, cursor: [104, 118] }), false)
})

test('mixed hit pixels cannot promote an unrelated plan symbol over the source under the pointer', () => {
  const ring = surface('lawn', [[line(-10, -10, 20, 20)]])
  const tree = { id: 'canopy', xy: [-8, 5], tree: { width_m: 2, symbol_m: 4 } }
  const compared = { id: 'alternative', xy: [20, 12], side: 'right', diff: {} }
  const lamp = {
    id: 'lamp',
    xy: [5, 6],
    fixture: { kind: 'light', width_m: 0.4 },
  }
  const which = (front, ground, view = 'plan', raw = false) =>
    buildHitIndex([tree, compared, lamp, ring], { compare: true, raw })({
      view,
      ground,
      front,
      pixelsPerMetre: 20,
    }).map((c) => c.item.id)
  for (const distant of [tree, compared, lamp])
    assert.deepEqual(which(distant, [0, 0]), ['lawn'])
  assert.deepEqual(which(tree, [-8, 5]), ['canopy', 'lawn'])
  assert.deepEqual(which(tree, [-6.3, 5]), ['lawn'])
  assert.deepEqual(which(tree, [-6.3, 5], 'plan', true), ['canopy', 'lawn'])
  // A 3D ray can hit a canopy far above the ground-plane intersection.
  assert.deepEqual(which(tree, [0, 0], 'model'), ['canopy', 'lawn'])
})

test('an oblique ray can meet drawing ink in a different bucket from its ground point', () => {
  const item = {
    id: 'apparatus',
    xy: [13, 0],
    fixture: { kind: 'play' },
    equipment: {
      unit: { bounds: [12.5, -1, 13.5, 1] },
      runs: [
        {
          batch: { role: 'body', counts: [2], handles: ['s'] },
          points: new Float64Array([12.5, -1, 0, 12.5, 1, 0]),
          starts: [0, 6],
          parts: new Map(),
        },
        {
          batch: { role: 'safety', counts: [2], handles: ['a'] },
          points: new Float64Array([13.5, -1, 0, 13.5, 1, 0]),
          starts: [0, 6],
          parts: new Map(),
        },
      ],
    },
  }
  const hit = buildHitIndex([item], {})
  const ray = {
    view: 'model',
    ground: [11.99, 0],
    drawing: [12.5, 0],
    pixelsPerMetre: 400,
  }
  assert.deepEqual(
    hit(ray).map((x) => x.item.id),
    [item.id],
  )
  assert.deepEqual(hit({ ...ray, drawing: undefined }), [])
  assert.deepEqual(hit({ ...ray, ground: undefined }), [])
  assert.deepEqual(query(hit, [13.5, 0.5]), [item.id])
  const filtered = buildHitIndex([item], { equipment: { safety: false } })
  assert.deepEqual(query(filtered, [13.5, 0.5]), [])
  assert.deepEqual(query(filtered, [12.5, 0.5]), [item.id])
})
