// End-to-end selection mechanics on CAD surfaces with synthetic HTTP responses.
// Run from the repo root with STUDIO_TEST_URL=http://127.0.0.1:28106 CHROME_CHANNEL=chrome.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright'
import {
  emptyBuildingDetails,
  isolatedStudio,
  siteResponses,
} from './site-browser-fixtures.mjs'

export function observeRenderer() {
  window.__THREE_DEVTOOLS__ = new EventTarget()
  window.__THREE_DEVTOOLS__.addEventListener(
    'observe',
    ({ detail: renderer }) => {
      if (!renderer.isWebGLRenderer) return
      const render = renderer.render
      renderer.render = function (scene, camera, ...args) {
        const value = render.call(this, scene, camera, ...args)
        if (scene.isScene && camera.isOrthographicCamera) {
          window.rendered = { scene, camera, frame: renderer.info.render.frame }
        }
        return value
      }
    },
  )
}

export function selection(page) {
  const plan = page.getByTestId('plan')
  const model = page.getByTestId('model')
  const tools = page.getByTestId('site-tools')
  const panel = page.getByTestId('site-info')
  const button = (name) => tools.getByRole('button', { name, exact: true })
  async function settle() {
    await page.evaluate(
      () =>
        new Promise((done) =>
          requestAnimationFrame(() =>
            requestAnimationFrame(() => requestAnimationFrame(done)),
          ),
        ),
    )
  }
  async function ready(revision) {
    await page.waitForFunction((revision) => {
      const get = (k) => document.querySelector('[data-testid="' + k + '"]')
      return (
        get('site-tools')?.dataset.status === 'ready' &&
        ['plan', 'model'].every(
          (v) => get(v)?.dataset.sceneRevisionId === revision,
        ) &&
        window.rendered?.scene.getObjectByName('site-study') &&
        window.Konva?.stages.some((s) => get('plan').contains(s.container()))
      )
    }, revision)
    await settle()
  }
  async function verify(id, drawing) {
    await page.waitForFunction((id) => {
      const get = (k) => document.querySelector('[data-testid="' + k + '"]')
      return (
        ['site-tools', 'plan', 'model', 'site-info'].every(
          (v) => get(v)?.dataset.siteId === id,
        ) &&
        (new URL(location.href).searchParams.get('sitePick') || '') === id &&
        (!id || !!window.rendered?.scene.getObjectByName('site-mark/' + id))
      )
    }, id)
    if (!id) return
    const path = id.slice(id.indexOf('/') + 1)
    const source = await panel.locator('.site-key').innerText()
    assert.ok(
      source.includes(path) &&
        source.includes(drawing.name) &&
        source.includes(drawing.sha256.slice(0, 12)),
    )
    const evidence = await panel.innerText()
    assert.ok(evidence.includes('CAD') && evidence.includes('XY'))
    return evidence
  }
  async function search(id, drawing) {
    await tools.getByLabel('조경 검색').fill(id.slice(id.indexOf('/') + 1))
    await tools.locator('[data-item="' + id + '"]').click()
    await verify(id, drawing)
    await settle()
  }
  async function clear() {
    if (await button('조경 선택 해제').count())
      await button('조경 선택 해제').click()
    await verify('')
    await settle()
  }
  async function pointer(element, point) {
    const box = await element.boundingBox()
    assert.ok(box)
    await page.mouse.click(box.x + point[0], box.y + point[1])
    await settle()
  }
  // Use the actual Konva hit canvas and camera projection to choose candidate
  // pointer locations. Never invoke application selection handlers directly.
  async function fromPlan(id, drawing) {
    await clear()
    await plan.scrollIntoViewIfNeeded()
    const pt = await plan.evaluate((node, id) => {
      const stage = window.Konva.stages.find((s) =>
        node.contains(s.container()),
      )
      const shape = stage.findOne('#' + id)
      if (!shape) return
      const { x, y } = shape.getAbsolutePosition()
      const ok = (x, y) =>
        x >= 1 &&
        x < node.clientWidth - 1 &&
        y >= 1 &&
        y < node.clientHeight - 1 &&
        stage.getIntersection({ x, y })?.id() === id
      if (ok(x, y)) return [x, y]
      const cx = node.clientWidth / 2,
        cy = node.clientHeight / 2
      for (let r = 0; r < Math.max(cx, cy); r += 6) {
        for (let d = -r; d <= r; d += 6)
          for (const [px, py] of [
            [cx + d, cy - r],
            [cx + d, cy + r],
            [cx + r, cy + d],
            [cx - r, cy + d],
          ])
            if (ok(px, py)) return [px, py]
      }
    }, id)
    assert.ok(pt, 'No selectable plan shape in the current view')
    await pointer(plan, pt)
    const text = await verify(id, drawing)
    return { pt, text }
  }
  async function fromModel(id, drawing, planPoint) {
    await clear()
    await model.scrollIntoViewIfNeeded()
    await settle()
    const targets = await model.evaluate(
      (node, { id, planPoint }) => {
        const { camera, scene } = window.rendered
        const canvas = node.querySelector('canvas')
        const picks = []
        function add(v, rank) {
          const p = v.project(camera)
          if (Math.abs(p.x) < 0.98 && Math.abs(p.y) < 0.98)
            picks.push({
              x: ((p.x + 1) * canvas.clientWidth) / 2,
              y: ((1 - p.y) * canvas.clientHeight) / 2,
              rank,
            })
        }
        scene.traverseVisible((o) => {
          if (o.name === 'site-mark/' + id && id.startsWith('planting/'))
            add(o.position.clone().setY(2.3), 20)
          if (!o.isInstancedMesh || !o.userData.siteIds) return
          const mat = o.matrixWorld.clone()
          for (const [i, key] of o.userData.siteIds.entries())
            if (key === id) {
              o.getMatrixAt(i, mat)
              const v = camera.position
                .clone()
                .setFromMatrixPosition(mat)
                .applyMatrix4(o.matrixWorld)
              add(v, v.y)
            }
        })
        // Water and some regions are drawn directly into the site texture.
        const plan = document.querySelector('[data-testid=plan]').dataset
        const east = (planPoint[0] - plan.originX) / plan.scale
        const north = (plan.originY - planPoint[1]) / plan.scale
        add(
          camera.position
            .clone()
            .set(
              east - node.dataset.originX,
              -0.018,
              node.dataset.originY - north,
            ),
          -1,
        )
        return picks.sort((a, b) => b.rank - a.rank)
      },
      { id, planPoint },
    )
    for (const { x, y } of targets.slice(0, 12)) {
      await pointer(model, [x, y])
      if ((await tools.getAttribute('data-site-id')) === id) {
        const text = await verify(id, drawing)
        return { pt: [x, y], text }
      }
    }
    assert.fail('No projected model hit resolved to the requested CAD element')
  }
  async function pair(id, drawing) {
    const ruler = await plan.evaluate((root) => {
      const marker = root.querySelector('.scale-bar')
      const bar = marker.querySelector('i').getBoundingClientRect()
      const area = root.getBoundingClientRect()
      return {
        expected: parseFloat(marker.textContent) * Number(root.dataset.scale),
        actual: bar.width,
        inside: bar.left >= area.left && bar.right <= area.right,
      }
    })
    assert.ok(ruler.inside && ruler.actual > 0)
    assert.ok(Math.abs(ruler.expected - ruler.actual) < 0.02)
    const two = await fromPlan(id, drawing)
    const three = await fromModel(id, drawing, two.pt)
    assert.equal(two.text, three.text)
    return { id, plan: two.pt, model: three.pt, proof: two.text }
  }
  async function options(names, locate) {
    if (locate)
      await tools
        .getByLabel('조경 검색')
        .fill(locate.slice(locate.indexOf('/') + 1))
    await tools.evaluate(
      (node, { names: labels, locate }) => {
        // Begin the close-up and switch layers before its first animation frame.
        if (locate) node.querySelector('[data-item="' + locate + '"]').click()
        for (const text of labels) {
          const control = Array.from(node.querySelectorAll('button')).find(
            (x) => x.textContent === text,
          )
          if (!control || control.disabled)
            throw Error('Missing option ' + text)
          control.click()
        }
      },
      { names, locate },
    )
    await settle()
  }
  async function monitor(id, revision, raw, elevation) {
    await settle()
    const observation = await page.evaluate(
      ({ id, revision, raw, elevation }) =>
        new Promise((resolve) => {
          const start = performance.now()
          let samples = 0
          const errors = []
          function observe() {
            const get = (k) =>
              document.querySelector('[data-testid="' + k + '"]')
            const site = get('site-tools')
            const pressed = (text) =>
              Array.from(site.querySelectorAll('button'))
                .find((b) => b.textContent === text)
                ?.getAttribute('aria-pressed')
            const good =
              ['site-info', 'site-tools', 'plan', 'model'].every(
                (k) => get(k)?.dataset.siteId === id,
              ) &&
              ['plan', 'model'].every(
                (k) => get(k).dataset.sceneRevisionId === revision,
              ) &&
              pressed('원기호') === String(raw) &&
              pressed('표고 주석') === String(elevation) &&
              !!window.rendered.scene.getObjectByName('site-mark/' + id)
            if (!good) errors.push(samples)
            samples++
            const elapsed = performance.now() - start
            if (elapsed < 1050) requestAnimationFrame(observe)
            else resolve({ samples, elapsed, errors })
          }
          requestAnimationFrame(observe)
        }),
      { id, revision, raw, elevation },
    )
    assert.deepEqual(observation.errors, [])
    return observation
  }
  async function offOn(id, drawing) {
    await button('조경').click()
    await panel.waitFor({ state: 'detached' })
    await page.waitForFunction(
      () => !window.rendered.scene.getObjectByName('site-study'),
    )
    await button('조경').click()
    await verify(id, drawing)
  }
  async function surfacePixels(levels) {
    return plan.evaluate(async (node, levels) => {
      const stage = window.Konva.stages.find((s) =>
        node.contains(s.container()),
      )
      const maps = new Set()
      window.rendered.scene.getObjectByName('site-study').traverse((o) => {
        if (o.material?.map?.image) maps.add(o.material.map.image)
      })
      return Promise.all(
        ['ground', 'tile'].map(async (prefix) => {
          const canvas = stage
            .findOne('.' + prefix + (levels ? '-levels' : ''))
            .image()
          if (!maps.has(canvas))
            throw Error('Unshared 2D/3D surface: ' + prefix)
          const pixels = canvas
            .getContext('2d')
            .getImageData(0, 0, canvas.width, canvas.height)
          return Array.from(
            new Uint8Array(await crypto.subtle.digest('SHA-256', pixels.data)),
          )
        }),
      )
    }, levels)
  }
  return {
    ready,
    settle,
    verify,
    search,
    clear,
    pair,
    fromPlan,
    fromModel,
    options,
    monitor,
    offOn,
    surfacePixels,
    tools,
    panel,
    plan,
    model,
    button,
    pointer,
  }
}

function demo() {
  const source = JSON.parse(
    readFileSync(
      new URL('../fixtures/demo_bundle.json', import.meta.url),
      'utf8',
    ),
  )
  const project = 'site-synthetic'
  const current = 'revision-two',
    prior = 'revision-one'
  const root = '/api/v1/projects/' + project
  const building = {
    ...source.scene.entities.find((e) => e.kind === 'building'),
    cad_class: 'building',
  }
  const box = (x, y, w, h) => [
    [x, y],
    [x + w, y],
    [x + w, y + h],
    [x, y + h],
    [x, y],
  ]
  const area = (drawing, kind, x, y, w, h) => ({
    path: 'mock-' + kind,
    drawing,
    kind,
    label: '합성 ' + kind,
    polygons: [[box(x, y, w, h)]],
    area_m2: w * h,
    display_m2: w * h,
    quantity: null,
    unit: null,
    spec: null,
    height_m: null,
    refs: ['origin-' + kind],
    repaired: false,
  })
  const species = '합성 회목',
    spec = 'H3.5 W2.0'
  const tree = {
    species,
    spec,
    path: 'mock-tree',
    xy: [20, 18],
    height_m: 3.5,
    width_m: 2,
    symbol_m: 4,
    habit: 'deciduous',
    group: 'A',
    block: 'mock-symbol',
    raw_name: species,
    schedule: 'mock-row',
    match: 'unmatched',
    match_path: null,
    match_xy: null,
  }
  const fixture = {
    path: 'mock-table',
    kind: 'table',
    label: '원형 탁자',
    xy: [33, 32],
    origin: [33, 32],
    angle_deg: 0,
    width_m: 2,
    depth_m: 2,
    reflected: false,
    inside_detail: false,
    lines: [],
  }
  const layers = {
    trees: [tree],
    differences: [
      {
        species,
        spec,
        key: 'moved',
        left: [tree.path],
        distance_m: 4,
        leaders: [],
        right: [{ path: 'mock-alternate', xy: [24, 18], raw_name: species }],
      },
    ],
    schedule: [
      { species, spec, path: tree.schedule, placed: 1, listed: 1, credited: 2 },
    ],
    levels: [
      { path: 'mock-elevation', xy: [18, 19], label: '+31.0', inside: true },
      { path: 'other-elevation', xy: [19, 20], label: '+28.0', inside: true },
    ],
    areas: [
      area('green', 'site', 0, 0, 90, 90),
      area('facility', 'water', 46, 26, 11, 8),
    ],
    lines: [],
    fixtures: [fixture],
    ground_notes: [],
    tree_notes: [],
  }
  const drawings = ['base', 'green', 'primary', 'planting', 'facility'].map(
    (role) => ({
      role,
      name: role + '.dxf',
      source_version_id: 'sample-' + role,
      sha256: createHash('sha256').update(role).digest('hex'),
    }),
  )
  const context = source.review_context
  const docs = new Map([
    [root, { ...source.project, project_id: project }],
    [
      root + '/branches/branch_main',
      { ...source.branch, project_id: project, head_revision_id: current },
    ],
    [root + '/membership', { role: 'viewer', user_id: 'local-viewer' }],
    [
      root + '/contexts/' + context.review_context_id,
      { ...context, project_id: project, scene_revision_id: current },
    ],
    [root + '/catalogs/' + context.catalog_version_id, source.catalog],
    [
      root + '/source-manifests/' + context.source_manifest_version_id,
      source.source_manifest,
    ],
    [root + '/branches/branch_main/receipts/latest', { receipt: null }],
    ...source.evidence.map((a) => [root + '/evidence/' + a.evidence_id, a]),
    ...source.sources.map((a) => [root + '/sources/' + a.source_version_id, a]),
  ])
  for (const id of [prior, current]) {
    const path = root + '/scenes/' + id
    docs.set(path, {
      ...source.scene,
      project_id: project,
      scene_revision_id: id,
      parent_revision_id: id === prior ? null : prior,
      entities: [building],
    })
    docs.set(path + '/facades', { scene_revision_id: id, buildings: [] })
    const review = siteResponses(project, 'scope-' + id, {
      scene_revision_id: id,
      drawings,
      checks: [],
      calibration_id: 'synthetic',
      matrix: [1, 0, 0, 0, 1, 0, 0, 0, 1],
      layers: id === prior ? { ...layers, fixtures: [], levels: [] } : layers,
    })
    docs.set(path + '/landscape-binding', review.connection)
    docs.set(path + '/landscape', review.layers)
  }
  docs.set(root + '/sources', {
    items: drawings.map((d) => ({ ...d, kind: 'dxf' })),
    next_cursor: null,
  })
  const url = (revision) =>
    '/?' +
    new URLSearchParams({
      project,
      view: 'scene',
      revision,
      site: drawings
        .slice(1)
        .map((d) => d.source_version_id)
        .join(','),
    })
  return { docs, drawings, url, prior, current, defaultId: building.entity_id }
}

// The mock tree has a 2 m crown but a 4 m drawing symbol. Put its centre
// 1.5 m outside the viewport so a single style toggle changes hit coverage.
async function verifyCroppedSymbol(page, test, id, drawing) {
  await test.clear()
  await test.plan.scrollIntoViewIfNeeded()
  const tool = (name) =>
    test.plan.locator('..').getByRole('button', { name, exact: true })
  const probe = () =>
    test.plan.evaluate((node, id) => {
      const stage = window.Konva.stages.find((s) =>
        node.contains(s.container()),
      )
      const shape = stage.findOne('#' + id)
      if (!shape) return null
      const { x, y } = shape.getAbsolutePosition()
      return {
        x,
        y,
        scale: Number(node.dataset.scale),
        edge: stage.getIntersection({ x: 4, y })?.id(),
      }
    }, id)
  const initial = await probe()
  assert.ok(initial && initial.scale > 12)
  await tool('이동').click()
  const box = await test.plan.boundingBox()
  const start = box.x + box.width - 16
  const middle = box.y + box.height / 2
  await page.mouse.move(start, middle)
  await page.mouse.down()
  await page.mouse.move(start - initial.x - 1.5 * initial.scale, middle, {
    steps: 8,
  })
  await page.mouse.up()
  await tool('선택').click()
  await test.settle()
  const partial = await probe()
  assert.ok(partial && partial.x < 0 && partial.edge === id)
  await test.pointer(test.plan, [4, partial.y])
  await test.verify(id, drawing)
  await test.clear()
  await test.options(['원기호'])
  assert.equal(await probe(), null, 'culled tree retained a stale hit target')
  await test.options(['원기호'])
  assert.equal((await probe())?.edge, id)
  await test.search(id, drawing)
  assert.ok((await probe()).x > 0)
}

async function verifyFixtureMarker(page, id) {
  const clearance = await page.evaluate((id) => {
    const { scene } = window.rendered
    const group = scene.getObjectByName('site-mark/' + id)
    const pointer = group.children.find(
      (m) => m.geometry?.type === 'ConeGeometry',
    )
    pointer.geometry.computeBoundingBox()
    const bottom = pointer.geometry.boundingBox
      .clone()
      .applyMatrix4(pointer.matrixWorld).min.y
    let top = -Infinity
    scene.traverseVisible((m) => {
      if (!m.isInstancedMesh || !m.userData.siteIds) return
      const matrix = m.matrixWorld.clone()
      for (const [i, path] of m.userData.siteIds.entries()) {
        if (path !== id) continue
        m.geometry.computeBoundingBox()
        m.getMatrixAt(i, matrix)
        const bounds = m.geometry.boundingBox
          .clone()
          .applyMatrix4(matrix)
          .applyMatrix4(m.matrixWorld)
        top = Math.max(top, bounds.max.y)
      }
    })
    return bottom - top
  }, id)
  assert.ok(Number.isFinite(clearance) && clearance > 0)
}

async function run() {
  const baseURL = process.env.STUDIO_TEST_URL
  isolatedStudio(baseURL)
  assert.equal(process.env.CHROME_CHANNEL, 'chrome')
  const { docs, drawings, url, prior, current, defaultId } = demo()
  const browser = await chromium.launch({ channel: 'chrome' })
  const ctx = await browser.newContext({
    baseURL,
    serviceWorkers: 'block',
    viewport: { width: 1650, height: 1200 },
  })
  ctx.setDefaultTimeout(25000)
  await ctx.addInitScript(observeRenderer)
  const errors = []
  let delay = false
  let failLayer = false
  let failBinding = false
  let hold
  await ctx.route('**/*', async (route) => {
    const req = route.request(),
      u = new URL(req.url())
    if (u.origin !== baseURL || req.method() !== 'GET') return route.abort()
    if (!u.pathname.startsWith('/api/')) return route.continue()
    if (failBinding && u.pathname.endsWith('/landscape-binding'))
      return route.fulfill({
        status: 503,
        json: { code: 'STORAGE_UNAVAILABLE', message: '합성 도면 조회 실패' },
      })
    if (u.pathname.endsWith('/building-details')) {
      const link = docs.get(
        u.pathname.replace(/building-details$/, 'landscape-binding'),
      )
      return route.fulfill({ json: emptyBuildingDetails(u, link) })
    }
    if (!docs.has(u.pathname)) {
      errors.push(u.pathname)
      return route.abort()
    }
    if (u.pathname.endsWith('/landscape')) {
      if (failLayer)
        return route.fulfill({
          status: 404,
          json: {
            code: 'NOT_FOUND',
            message: '합성 판본의 도면을 찾을 수 없습니다.',
          },
        })
      if (hold) await hold.promise
      else if (delay) await new Promise((r) => setTimeout(r, 450))
    }
    return route.fulfill({
      json: docs.get(u.pathname),
      headers: { etag: '"synthetic"' },
    })
  })
  const page = await ctx.newPage()
  page.on('pageerror', (e) => errors.push(e.message))
  const test = selection(page)
  const draw = (id) => drawings.find((s) => s.role === id.split('/')[0])
  try {
    const id = 'primary/mock-tree'
    await page.goto(url(current))
    await test.ready(current)
    await test.options(
      [
        '원기호',
        '원기호',
        '원기호',
        '표고 주석',
        '원기호',
        '표고 주석',
        '원기호',
      ],
      id,
    )
    await test.verify(id, draw(id))
    await test.monitor(id, current, true, false)
    // Overlapping text at a high zoom used to leave glyph-edge pixels behind.
    // Compare the entire backing stores, including transparent texels.
    const originalCanvases = await test.plan.evaluateHandle((node) => {
      const stage = window.Konva.stages.find((s) =>
        node.contains(s.container()),
      )
      return ['ground', 'tile'].map((k) => stage.findOne('.' + k).image())
    })
    const sameCanvases = (levels) =>
      test.plan.evaluate(
        (node, { originals, levels }) => {
          const stage = window.Konva.stages.find((s) =>
            node.contains(s.container()),
          )
          return ['ground', 'tile'].map(
            (k, index) =>
              stage.findOne('.' + k + (levels ? '-levels' : '')).image() ===
              originals[index],
          )
        },
        { originals: originalCanvases, levels },
      )
    const textureIds = () =>
      page.evaluate(() =>
        window.rendered.scene
          .getObjectByName('site-study')
          .children.map((mesh) => mesh.material?.map)
          .filter((map) => map?.isCanvasTexture)
          .map((map) => map.uuid)
          .sort(),
      )
    const original = await test.surfacePixels(false)
    const uploaded = await textureIds()
    assert.equal(uploaded.length, 2)
    await test.options(['표고 주석'])
    const withText = await test.surfacePixels(true)
    assert.notDeepEqual(await textureIds(), uploaded)
    assert.deepEqual(await sameCanvases(true), [true, true])
    for (const i of [0, 1]) assert.notDeepEqual(withText[i], original[i])
    await test.options(['표고 주석'])
    assert.deepEqual(await test.surfacePixels(false), original)
    await test.options(['원기호'])
    assert.deepEqual(await sameCanvases(false), [false, false])
    await test.options(['원기호'])
    assert.deepEqual(await sameCanvases(false), [true, true])
    assert.deepEqual(await textureIds(), uploaded)
    await originalCanvases.dispose()
    const pair = await test.pair(id, draw(id))
    assert.match(pair.proof, /수고 3.5 m/)
    assert.match(pair.proof, /기호 지름 4 m/)
    await verifyCroppedSymbol(page, test, id, draw(id))
    await test.offOn(id, draw(id))
    const right = 'planting/mock-alternate'
    await test.pair(right, draw(right))
    for (const key of ['base/mock-table', 'facility/mock-water']) {
      await test.search(key, draw(key))
      const hit = await test.pair(key, draw(key))
      if (key.startsWith('base/')) await verifyFixtureMarker(page, key)
      assert.match(
        hit.proof,
        key.startsWith('base/') ? /원본 삽입/ : /88\.000 m²/,
      )
    }
    delay = true
    await page.reload()
    await test.ready(current)
    await test.verify('facility/mock-water', draw('facility/mock-water'))
    // The older revision has no table. Its missing path must not select a
    // different landscape object or leave the default building deselected.
    await page.goto(url(prior) + '&sitePick=base%2Fmock-table')
    await test.ready(prior)
    await test.verify('')
    assert.equal(await test.plan.getAttribute('data-selected'), defaultId)
    await test.tools.getByLabel('조경 검색').fill('mock-table')
    await test.tools.getByText('해당 원문이 없습니다.').waitFor()
    // A manual scene selection before the layer request completes takes
    // priority over restoring the older selection from the address bar.
    hold = Promise.withResolvers()
    await page.goto(url(current) + '&sitePick=' + id)
    const object = page.locator('button[data-entity-id="' + defaultId + '"]')
    await object.click()
    await page.waitForFunction(
      (id) =>
        document.querySelector('[data-testid="model"]')?.dataset.selected ===
        id,
      defaultId,
    )
    hold.resolve()
    hold = null
    await test.ready(current)
    await test.verify('')
    assert.equal(await test.plan.getAttribute('data-selected'), defaultId)
    await page.goto(url(current) + '&entity=' + defaultId + '&sitePick=' + id)
    await test.ready(current)
    await test.verify('')
    assert.equal(await test.model.getAttribute('data-selected'), defaultId)
    await test.search(id, draw(id))
    assert.equal(new URL(page.url()).searchParams.get('entity'), null)
    await test.options(['표고 주석', '원기호', '표고 주석', '표고 주석'])
    await test.monitor(id, current, true, true)
    // No usable binding, or an unavailable drawing: the ordinary building
    // selection must remain accessible even if an old bookmark has a sitePick.
    const selectedBuilding = () =>
      page.waitForFunction(
        (id) =>
          ['model', 'plan'].every(
            (k) =>
              document.querySelector('[data-testid="' + k + '"]')?.dataset
                .selected === id,
          ),
        defaultId,
      )
    const invalid = new URL(url(current), baseURL)
    invalid.searchParams.set('site', 'unbound')
    invalid.searchParams.set('sitePick', id)
    await page.goto(invalid.href)
    await page
      .locator('[data-testid="site-tools"][data-status="link-conflict"]')
      .waitFor()
    await test.button('저장된 판본으로 열기').waitFor()
    await selectedBuilding()
    failBinding = true
    await page.goto(url(current) + '&sitePick=' + id)
    await test.button('연결 다시 조회').waitFor()
    await selectedBuilding()
    failBinding = false
    failLayer = true
    await page.goto(url(current) + '&sitePick=' + id)
    await test.tools.getByRole('alert').waitFor()
    await selectedBuilding()
    assert.deepEqual(errors, [])
    console.log(
      'GC08B synthetic Chrome PASS · two-way CAD picks, rapid layers, OFF/ON, late reload and archived revisions',
    )
  } catch (error) {
    console.error(
      await page.evaluate(() => {
        const data = (k) =>
          document.querySelector('[data-testid="' + k + '"]')?.dataset
        return {
          status: data('site-tools')?.status,
          revision: ['plan', 'model'].map((k) => data(k)?.sceneRevisionId),
          items: ['site-tools', 'site-info', 'plan', 'model'].map(
            (k) => data(k)?.siteId,
          ),
          canvas: !!window.Konva,
          renderer: !!window.rendered,
          scene: !!window.rendered?.scene.getObjectByName('site-study'),
          alerts: Array.from(document.querySelectorAll('[role="alert"]')).map(
            (a) => a.textContent,
          ),
        }
      }),
    )
    throw error
  } finally {
    hold?.resolve()
    if (errors.length) console.error(errors)
    await browser.close()
  }
}
if (import.meta.main) await run()
