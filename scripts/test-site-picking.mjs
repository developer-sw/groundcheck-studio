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
const { streetItems, uniqueStrokes, streetInk, searchStreet, sharedInk } =
  await app.ssrLoadModule('/src/siteStreet.ts')
const { entryEvidence } = await app.ssrLoadModule('/src/entranceEvidence.ts')
const { orbitGesture } = await app.ssrLoadModule('/src/orbitGesture.ts')
const { plot } = await app.ssrLoadModule('/src/siteEquipment.ts')
const { overviewInk } = await app.ssrLoadModule('/src/overviewInk.ts')
const { equipmentTiles, planDrag } = await app.ssrLoadModule(
  '/src/equipmentTiles.ts',
)
const { checkIssued, groundDepth } = await app.ssrLoadModule(
  '/src/issuedDetail.ts',
)
const { prepareScene, releaseScene } = await app.ssrLoadModule(
  '/src/issuedScene.ts',
)
const { buildHitIndex, repeatIndex, canvasPoint, samePick } = await app
  .ssrLoadModule('/src/sitePicking.ts')
  .finally(() => app.close())

test('pan a whole plan on the device grid and release at the original subpixel position', () => {
  for (const ratio of [1, 1.25, 2]) {
    const origin = [0.17, -27.673]
    const gesture = planDrag(origin, ratio)
    assert.deepEqual(gesture.end(), origin)
    for (const pos of [
      [-150.013, 10.039],
      [125.05063502, -28],
      [4.754, 6.14],
      origin,
    ]) {
      const display = gesture.move(pos)
      display.forEach((p, i) => {
        const delta = (p - origin[i]) * ratio
        assert.ok(Math.abs(delta - Math.round(delta)) < 1e-9)
        assert.ok(Math.abs((p - pos[i]) * ratio) <= 0.5 + 1e-9)
      })
      assert.deepEqual(gesture.end(), pos)
    }
    assert.deepEqual(gesture.move(origin), origin)
  }
})

test('reuse plan strokes only for the same placement and device-pixel phase', () => {
  const stamp = equipmentTiles()
  const frame = { a: 6, b: 0, c: 0, d: 6, e: 11.25, f: 58.75 }
  const native = []
  const images = []
  const blits = []
  const ownerDocument = {
    createElement(type) {
      assert.equal(type, 'canvas')
      const bitmap = new EventTarget()
      bitmap.getContext = () => ({
        setTransform: (...v) => {
          bitmap.transform = v
        },
      })
      images.push(bitmap)
      return bitmap
    },
  }
  const ctx = {
    canvas: { ownerDocument },
    globalCompositeOperation: 'source-over',
    globalAlpha: 1,
    getTransform: () => frame,
    save() {},
    resetTransform() {},
    drawImage: (...args) => blits.push(args),
    restore() {},
  }
  const placement = {}
  const paint = (target = placement, draw = stamp, size = 3) =>
    draw(ctx, target, [1, 2, 4, 7], size, (brush) => native.push(brush))
  paint()
  paint()
  assert.equal(native.length, 1)
  assert.equal(blits[0][0], blits[1][0])
  const [bitmap, x, y] = blits[0]
  assert.equal(bitmap.transform[4] + x, frame.e)
  assert.equal(bitmap.transform[5] + y, frame.f)
  assert.ok(Number.isInteger(x) && Number.isInteger(y))
  assert.ok(x < frame.e + frame.a && y < frame.f - 7 * frame.d)
  // Move across zero in both axes without rounding a model coordinate.
  for (const [dx, dy] of [
    [125, -28],
    [-380, 250],
    [0, 0],
  ]) {
    frame.e = 11.25 + dx
    frame.f = 58.75 + dy
    paint()
    assert.equal(native.length, 1)
    assert.equal(blits.at(-1)[0], bitmap)
    assert.deepEqual(blits.at(-1).slice(1), [x + dx, y + dy])
  }
  paint({})
  paint(placement, equipmentTiles())
  paint(placement, stamp, 6)
  frame.e += 0.125
  paint()
  assert.notEqual(blits.at(-1)[0], bitmap)
  assert.equal(blits.at(-1)[0].transform[4] + blits.at(-1)[1], frame.e)
  frame.e -= 0.125
  paint()
  assert.equal(native.length, 5)
  assert.equal(blits.at(-1)[0], bitmap)
  bitmap.dispatchEvent(new Event('contextlost'))
  paint()
  assert.equal(native.length, 6)
  assert.notEqual(blits.at(-1)[0], bitmap)
  ctx.globalAlpha = 0.25
  paint()
  ctx.globalAlpha = 1
  frame.b = 1
  paint()
  frame.b = 0
  frame.d = 300
  paint()
  assert.deepEqual(native.slice(6), [ctx, ctx, ctx])
  frame.d = 6
  for (let i = 0; i < 80; i++) paint({})
  assert.ok(images.at(-1).width > 0)
  assert.equal(images[1].width, 0)
  assert.equal(images[1].height, 0)
})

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
test('bay interiors, common rib, trim and underlying full stroke stay distinct', () => {
  const points = [
    [-2, 0],
    [8, 0],
  ]
  const source = { source: { handle: 'rim' }, points }
  const run = (handle, a, b, t0 = 0, t1 = 1) => ({
    handle,
    edge: 0,
    t0,
    t1,
    points: [a, b],
  })
  const part = (x, y, left, right) => ({
    anchor: [(x + y) / 2, 1],
    edges: [
      run('rim', [x, 0], [y, 0], (x + 2) / 10, (y + 2) / 10),
      run(right, [y, 0], [y, 2]),
      run('back-' + left, [y, 2], [x, 2]),
      run(left, [x, 2], [x, 0], 1, 0),
    ],
    braces: [],
  })
  const parts = [part(0, 2, 'a', 'b'), part(2, 5, 'b', 'c')]
  const feature = {
    path: 'QA',
    parts,
    annotation: { text: 'TEST', tip: [1, 1], label: 'text' },
    coincident: [],
  }
  const items = streetItems({ features: [feature], sources: [source] })
  const [whole, first, second] = items
  const hit = buildHitIndex(items, {})
  assert.deepEqual(query(hit, [1, 1]), [first.id, whole.id])
  assert.deepEqual(query(hit, [3, 1]), [second.id, whole.id])
  assert.deepEqual(query(hit, [7, 0]), [])
  assert.deepEqual(query(hit, [2, 1]), [whole.id, second.id, first.id])
  assert.deepEqual(query(buildHitIndex(items, { layer: 'annex' }), [1, 1]), [])
  const oblique = hit({
    ground: [-1, -1],
    drawing: [1, 1],
    pixelsPerMetre: 300,
  })
  assert.equal(oblique[0].item, first)
  assert.equal(uniqueStrokes(parts).length, 7)
  const shared = sharedInk([{ path: 'rim', annex: { drawing: 'base' } }])
  assert.equal(uniqueStrokes(parts, shared).length, 5)
  assert.match(searchStreet(first.street), /rim/)
  assert.deepEqual(streetInk(first.street, true, source), [
    { points, paired: true },
    {
      points: [
        [0, 0],
        [2, 0],
      ],
      paired: false,
    },
  ])
})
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

test('stage and underlying areas pick masked equipment without a hit-canvas colour', () => {
  const frame = { transform: [1, 0, 0, 0, 0, 1, 0, 0] }
  const item = {
    id: 'structure',
    xy: [2, 1],
    fixture: { kind: 'play' },
    equipment: {
      unit: { bounds: [0, 0, 4, 2] },
      runs: [
        {
          frame,
          batch: { role: 'body', kind: 'LINE', counts: [2], handles: ['a'] },
          starts: [0, 6],
          points: new Float64Array([0, 0, 0, 0, 2, 0]),
          parts: new Map(),
        },
        {
          frame,
          batch: { role: 'hatch', kind: 'HATCH', counts: [4], handles: ['b'] },
          starts: [0, 12],
          points: new Float64Array([2, 0, 0, 4, 0, 0, 4, 2, 0, 2, 0, 0]),
          parts: new Map([['b', { faces: [[0, 1, 2]] }]]),
        },
      ],
    },
  }
  const area = surface('area', [[line(-1, -1, 6, 4)]], 'detail')
  const pick = (items, equipment) => {
    const hit = buildHitIndex(items, { equipment })
    return (x, y) =>
      hit({ view: 'plan', ground: [x, y], pixelsPerMetre: 100 }).map(
        (choice) => choice.item.id,
      )
  }
  for (const background of [[], [area]]) {
    const items = [item, ...background]
    const rest = background.map((x) => x.id)
    const normal = pick(items)
    assert.deepEqual(normal(0.029, 0.5), [item.id, ...rest])
    assert.deepEqual(normal(0.031, 0.5), rest)
    assert.deepEqual(normal(3.5, 0.5), [item.id, ...rest])
    assert.deepEqual(normal(2.5, 1.5), rest)
    assert.deepEqual(pick(items, { body: false })(0, 0.5), rest)
    assert.deepEqual(pick(items, { hatch: false })(3.5, 0.5), rest)
  }
})

test('issued GLB opens only the matching receipt, context, input and self-contained file', async () => {
  const receipt = {
    format: 'glb',
    review_context_id: 'rev',
    scene_revision_id: 'scene',
    input_manifest: { detail_glb: { input_sha256: 'test-input' } },
  }
  async function sample(patches = {}) {
    const json = Buffer.from(
      JSON.stringify({
        scene: 0,
        scenes: [
          {
            extras: {
              review_context_id: 'rev',
              scene_revision_id: 'scene',
              detail_manifest: { input_sha256: 'test-input' },
            },
          },
        ],
        buffers: [{ byteLength: 0 }],
        ...patches,
      }),
    )
    const header = Buffer.alloc(20)
    ;[0x46546c67, 2, json.length + 20, json.length, 0x4e4f534a].forEach(
      (v, i) => header.writeUInt32LE(v, 4 * i),
    )
    const bytes = Uint8Array.from(Buffer.concat([header, json])).buffer
    const sha256 = Buffer.from(
      await crypto.subtle.digest('SHA-256', bytes),
    ).toString('hex')
    return [bytes, { ...receipt, byte_length: bytes.byteLength, sha256 }]
  }
  const [bytes, good] = await sample()
  await checkIssued(bytes, good)
  for (const bad of [
    { format: 'json' },
    { sha256: 'x' },
    { byte_length: bytes.byteLength - 1 },
    { review_context_id: 'new' },
    { scene_revision_id: '' },
    { input_manifest: { detail_glb: { input_sha256: 'unrelated' } } },
  ]) {
    await assert.rejects(checkIssued(bytes, { ...good, ...bad }))
  }
  for (const extras of [
    { images: [{ uri: 'relative.jpg' }] },
    { buffers: [{ uri: 'outside.bin' }] },
    { scenes: [] },
  ]) {
    await assert.rejects(checkIssued(...(await sample(extras))))
  }
})
test('issued slope bias applies to ground only and preserves world geometry and planting', async () => {
  const { Group, Mesh, MeshBasicMaterial, PlaneGeometry } = await import(
    'three'
  )
  const root = new Group(),
    atlas = new MeshBasicMaterial(),
    geo = new PlaneGeometry(2, 3)
  const cover = new Mesh(geo, atlas),
    shrub = new Mesh(geo, atlas),
    parent = new Group(),
    child = new Mesh(geo),
    other = new Mesh(geo)
  cover.userData = { kind: 'ground' }
  shrub.userData = { kind: 'area' }
  parent.userData = { kind: 'street', site_id: 'one' }
  parent.add(child)
  other.userData = { kind: 'equipment', site_id: 'two' }
  root.add(cover, shrub, parent, other)
  const pts = Array.from(geo.attributes.position.array)
  const model = prepareScene(root)
  assert.deepEqual([...model.targets.keys()], ['one', 'two'])
  model.update(true, true, 'one')
  assert.ok(cover.visible && child.visible && !other.visible && !shrub.visible)
  assert.equal(shrub.material, atlas)
  assert.equal(atlas.polygonOffset, false)
  assert.ok(
    cover.material.polygonOffset && cover.material.polygonOffsetFactor >= 1,
  )
  assert.equal(
    cover.material.polygonOffsetUnits,
    groundDepth.polygonOffsetUnits,
  )
  model.update(false, false, '')
  assert.equal(cover.material.polygonOffset, false)
  assert.ok(shrub.visible && other.visible)
  assert.deepEqual(Array.from(geo.attributes.position.array), pts)
  assert.equal(cover.position.y, 0)
  model.release()
  releaseScene(root)
})

test('isolating a registered facility keeps its shared stroke exactly once', async () => {
  const { Group, LineSegments, Mesh, BufferGeometry, Float32BufferAttribute } =
    await import('three')
  const root = new Group()
  const source = new LineSegments(
    new BufferGeometry().setAttribute(
      'position',
      new Float32BufferAttribute(new Float32Array(24), 3),
    ),
  )
  source.geometry.userData = {
    kind: 'annex_lines',
    segments: [
      { id: 'common', start: 1, count: 2 },
      { id: 'other', start: 3, count: 1 },
    ],
  }
  root.add(source)
  for (const id of ['west', 'east', 'elsewhere']) {
    const area = new Mesh()
    area.userData = { site_id: id, kind: 'street' }
    if (id !== 'elsewhere')
      area.geometry.userData.shared_ink = [
        { target: 'common' },
        { target: 'common' },
      ]
    root.add(area)
  }
  const m = prepareScene(root)
  assert.equal(root.children.length, 5)
  const partial = root.children.at(-1)
  assert.equal(
    partial.geometry.attributes.position,
    source.geometry.attributes.position,
  )
  assert.deepEqual(partial.geometry.drawRange, { start: 2, count: 4 })
  for (const id of ['west', 'east', 'elsewhere', '']) {
    m.update(true, true, id)
    assert.ok(!source.visible)
    assert.equal(partial.visible, id !== 'elsewhere')
    m.update(true, false, id)
    assert.ok(source.visible && !partial.visible)
  }
  m.release()
  releaseScene(root)
  assert.equal(root.children.length, 4)
})

test('overview preserves path identity, line ends and small rings without mutating inspection ink', () => {
  const points = Float64Array.of(
    0,
    0,
    0,
    1,
    0.002,
    3,
    2,
    0,
    6,
    3,
    1,
    7,
    4,
    1.003,
    8,
    5,
    1,
    9,
  )
  const ring = Float64Array.of(0, 0, 0, 0.001, 0, 0, 0, 0.0003, 0, 0, 0, 0)
  const duplicate = Float64Array.of(1, 2, 0, 1, 2, 0, 1, 2, 0)
  assert.equal(overviewInk(ring, 0, 12), null)
  assert.equal(overviewInk(duplicate, 0, 9), null)
  const run = {
    points,
    starts: [0, 9, 18],
    batch: { role: 'body', counts: [3, 3], handles: ['p', 'q'] },
    parts: new Map(),
  }
  const copy = points.slice()
  const strokes = (role, overview, trace) => {
    run.batch.role = role
    const parts = []
    plot(
      { unit: {}, runs: [run] },
      undefined,
      (p, i, e) => parts.push([...p.slice(i, e)]),
      trace,
      overview,
    )
    return parts
  }
  const exact = [...copy.slice(0, 9)],
    next = [...copy.slice(9)]
  assert.deepEqual(strokes('body', true), [[0, 0, 0, 2, 0, 6], next])
  assert.deepEqual(strokes('body', true, { run, index: 0 }), [exact])
  for (const role of ['body', 'safety', 'dimension', 'hatch', 'axis'])
    assert.deepEqual(strokes(role, role !== 'body'), [exact, next])
  assert.deepEqual(points, copy)
})

test('orbit out and back is not a click, then a genuine click still reaches the scene', () => {
  const g = orbitGesture()
  const at = (x, id = 1) => ({
    isPrimary: id === 1,
    pointerId: id,
    clientX: x,
    clientY: 31,
  })
  function blocked(detail = 1) {
    let stopped = false
    g.onClickCapture({
      detail,
      stopPropagation() {
        stopped = true
      },
    })
    return stopped
  }
  g.onPointerDownCapture(at(12))
  g.onPointerMoveCapture(at(17))
  g.onPointerMoveCapture(at(12))
  g.onPointerUpCapture(at(12))
  assert.equal(blocked(), true)
  for (const offset of [0, 4, 5]) {
    g.onPointerDownCapture(at(10))
    g.onPointerUpCapture(at(10 + offset))
    assert.equal(blocked(), offset >= 5)
  }
  g.onPointerDownCapture(at(0))
  g.onPointerDownCapture(at(0, 2))
  g.onPointerUpCapture(at(0))
  assert.ok(blocked())
  g.onPointerDownCapture(at(10))
  g.onPointerCancelCapture()
  assert.equal(blocked(0), false)
  g.onPointerDownCapture(at(0))
  g.onPointerUpCapture(at(0))
  assert.equal(blocked(), false)
})

test('a shared open road stays pickable without a hit on the suggested return', () => {
  const lane = {
    id: 'lane',
    route: {
      runs: [
        {
          points: [
            [2, 0],
            [9, 0],
          ],
          shared: ['edge'],
        },
        {
          points: [
            [9, 0],
            [9, 6],
          ],
        },
      ],
    },
    proposal: {
      boundary: {
        points: [
          [9, 6],
          [2, 0],
        ],
      },
    },
  }
  const pad = surface('pad', [[line(4, -1, 2, 2)]])
  const hit = buildHitIndex([lane, pad], {})
  assert.deepEqual(query(hit, [5.5, 3]), [])
  assert.deepEqual(query(hit, [5, 0]), ['pad', 'lane'])
  assert.deepEqual(query(hit, [9, 0]), ['lane'])
  assert.deepEqual(
    query(buildHitIndex([pad, lane], { layer: 'route' }), [5, 0]),
    ['lane'],
  )
})

test('surface holes and original strokes use the true datum in a different ray bin', () => {
  const patch = {
    ...surface('wet', [[line(-15, -15, 7, 7)]], 'water'),
    surface: { polygons: [[line(50, 50, 8, 8), line(52, 52, 3, 3)]] },
  }
  const path = {
    id: 'trail',
    route: {
      runs: [
        {
          points: [
            [51, 50],
            [51, 57],
          ],
        },
      ],
    },
  }
  const hit = buildHitIndex([patch, path], {})
  const oblique = (datum) =>
    hit({
      ground: [-14, -14],
      drawing: [3, 0],
      datum,
      pixelsPerMetre: 150,
    }).map((h) => h.item.id)
  assert.deepEqual(oblique([51, 51]), ['wet', 'trail'])
  assert.deepEqual(oblique([53, 54]), [])
  assert.deepEqual(oblique([52, 53]), ['wet'])
  assert.deepEqual(query(hit, [-14, -14]), [])
})

test('isolated paving retains adjacent ground and every exposed rim of the actual GLB face', async () => {
  const { Group, Mesh, LineSegments, BufferGeometry, Float32BufferAttribute } =
    await import('three')
  const scene = new Group()
  function patch(id) {
    const group = new Group()
    group.userData = { kind: 'surface', site_id: id }
    const geom = new BufferGeometry()
    geom.setAttribute(
      'position',
      new Float32BufferAttribute(
        [
          0, 0, 0, 4, 0, 0, 4, 0, -4, 0, 0, -4, 1, 0, -1, 3, 0, -1, 3, 0, -3, 1,
          0, -3,
        ],
        3,
      ),
    )
    geom.setIndex([
      0, 1, 5, 5, 4, 0, 1, 2, 6, 6, 5, 1, 2, 3, 7, 7, 6, 2, 3, 0, 4, 4, 7, 3,
    ])
    geom.userData.kind = 'surface_face'
    const face = new Mesh(geom)
    const stroke = new LineSegments()
    stroke.geometry.userData.kind = 'paving_edge'
    group.add(face, stroke)
    scene.add(group)
    return { group, face, stroke }
  }
  const left = patch('left')
  const right = patch('right')
  right.group.position.x = 4
  const reader = prepareScene(scene)
  const strokes = () => {
    const nodes = []
    scene.traverseVisible((o) => {
      if (o.isLineSegments) nodes.push(o)
    })
    return nodes
  }
  reader.update(true, true, 'right')
  assert.equal(left.face.visible, true, 'part of the issued ground disappeared')
  assert.equal(right.stroke.visible, false)
  assert.equal(strokes().length, 1)
  const [shown] = strokes()
  assert.equal(
    shown.geometry.attributes.position,
    right.face.geometry.attributes.position,
  )
  const pairs = []
  const ids = shown.geometry.index.array
  for (let j = 0; j < ids.length; j += 2)
    pairs.push([ids[j], ids[j + 1]].sort().join('-'))
  assert.deepEqual(pairs.sort(), [
    '0-1',
    '0-3',
    '1-2',
    '2-3',
    '4-5',
    '4-7',
    '5-6',
    '6-7',
  ])
  reader.update(true, false, 'right')
  assert.deepEqual(strokes(), [left.stroke, right.stroke])
  reader.release()
  assert.ok(!shown.parent)
  releaseScene(scene)
})
