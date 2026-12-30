// Read-only regression for an existing local QA drawing set. No saved sessions,
// fixtures or production URLs. The checked ID comes from the runtime response.
import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const url = new URL(process.env.GC_CAMPUS_QA_URL ?? 'about:blank')
assert(
  url.protocol === 'http:' &&
    url.hostname === '127.0.0.1' &&
    url.port &&
    !url.username &&
    !url.password &&
    !url.hash &&
    url.pathname === '/' &&
    url.searchParams.get('project') &&
    url.searchParams.get('branch') &&
    [...url.searchParams].every(([k]) => ['project', 'branch'].includes(k)),
  'Set GC_CAMPUS_QA_URL to an isolated loopback Studio with project and branch.',
)
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || 'chrome',
})
try {
  const context = await browser.newContext({
    serviceWorkers: 'block',
    locale: 'ko-KR',
    viewport: { width: 1920, height: 1200 },
  })
  await context.route('**/*', (route) => {
    const request = route.request()
    return new URL(request.url()).origin === url.origin &&
      ['GET', 'HEAD'].includes(request.method())
      ? route.continue()
      : route.abort()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(60000)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.name))
  const get = (id) => page.getByTestId(id)
  const tools = get('wall-tools')
  const exterior = /\/building-details\?/
  const path = /\/building-lines\?wall_review=true$/
  let calls = 0
  page.on('request', (r) => {
    if (path.test(r.url())) calls++
  })
  // Same context but an inconsistent coordinate transform. No stale line
  // work should be selectable even while the authoritative retry is pending.
  await page.route(
    exterior,
    async (route) => {
      const req = route.request()
      if (req.method() !== 'GET' || new URL(req.url()).origin !== url.origin)
        return route.abort()
      const original = await route.fetch({ maxRedirects: 0, timeout: 120000 })
      assert(original.ok())
      const data = await original.json()
      data.matrix[2] += 1
      await route.fulfill({ json: data })
    },
    { times: 1 },
  )
  await page.goto(url.href, { waitUntil: 'domcontentloaded' })
  const plan = get('plan'),
    model = get('model'),
    guide = get('campus-tools')
  const bad = guide.getByRole('button', { name: /다시 시도/ })
  await bad.waitFor({ timeout: 160000 })
  assert.equal(await guide.getAttribute('data-ready'), 'false')
  assert.equal(await guide.locator('[data-open]').count(), 0)
  await bad.click()
  await guide
    .locator('[aria-label="동별 주변 원선"]')
    .waitFor({ timeout: 120000 })
  assert.equal(await guide.getAttribute('data-ready'), 'true')
  const rev = await plan.getAttribute('data-scene-revision-id')
  assert.ok(rev && rev === (await model.getAttribute('data-scene-revision-id')))
  const open = get('wall-start')
  let release
  const delayed = new Promise((resolve) => {
    release = resolve
  })
  await page.route(
    path,
    async (route) => {
      await delayed
      await route.abort().catch(() => {})
    },
    { times: 1 },
  )
  await Promise.all([page.waitForRequest(path), open.click()])
  await tools.getByRole('status').waitFor()
  await page.keyboard.press('Escape')
  const response = page.waitForResponse((r) => path.test(r.url()) && r.ok(), {
    timeout: 120000,
  })
  await open.click()
  const data = await response.then((r) => r.json()).finally(release)
  assert.equal(data.scene_revision_id, rev)
  assert.equal(data.project_id, url.searchParams.get('project'))
  const targets = data.buildings
    .flatMap((b) =>
      (b.wall_review?.stacks || []).flatMap((s) =>
        s.supports.map((i) => ({
          b,
          s,
          i,
          v: b.paths.find((p) => p.id === s.path_id).supports[i],
        })),
      ),
    )
    .filter((t) => t.s.levels.length > 1)
  const target = targets.sort((a, b) => b.v.length_m - a.v.length_m)[0]
  assert.ok(
    target,
    'Select a linked QA revision containing a supported multi-storey front.',
  )
  const { b, s, i, v } = target
  const want = s.path_id + '/' + i
  await tools.getByLabel('외벽 검토 동').selectOption(b.entity_id)
  await tools.locator('[data-face=front]').click()
  await page.waitForFunction(
    (id) =>
      document.querySelector('[data-testid=wall-tools]')?.dataset.solo === id,
    b.entity_id,
  )
  await plan.scrollIntoViewIfNeeded()
  const screen = await plan.evaluate(async (el, [a, b]) => {
    await new Promise((r) =>
      requestAnimationFrame(() => requestAnimationFrame(r)),
    )
    const d = el.dataset,
      c = el.querySelector('canvas').getBoundingClientRect()
    const x = c.x + Number(d.originX) + ((a[0] + b[0]) * d.scale) / 2
    const y = c.y + Number(d.originY) - ((a[1] + b[1]) * d.scale) / 2
    if (document.elementFromPoint(x, y)?.tagName !== 'CANVAS')
      throw Error('Plan target occluded')
    return [x, y]
  }, v.wall)
  await page.mouse.click(...screen)
  await get('wall-selected').waitFor()
  const count = Number(await tools.getAttribute('data-hits'))
  for (
    let j = 1;
    j < count && (await tools.getAttribute('data-wall-id')) !== want;
    j++
  )
    await get('wall-next').click()
  const top = tools.getByLabel('최상층')
  if (await top.isEnabled()) await top.click()
  const check = async () => {
    for (const el of [plan, model, tools]) {
      assert.equal(await el.getAttribute('data-wall-id'), want)
      assert.equal(await el.getAttribute('data-storey-id'), s.levels.at(-1).id)
    }
  }
  await check()
  assert.equal(await tools.getAttribute('data-from'), 'plan')
  await get('wall-zoom').click()
  const canvas = model.locator('canvas').first()
  await canvas.scrollIntoViewIfNeeded()
  await canvas.evaluate(
    () =>
      new Promise((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(resolve)),
      ),
  )
  const counter = Number(await tools.getAttribute('data-picks'))
  await canvas.click()
  await page.waitForFunction((n) => {
    const state = document.querySelector('[data-testid=wall-tools]')?.dataset
    return state?.from === 'model' && Number(state.picks) === n + 1
  }, counter)
  const visible = Number(await tools.getAttribute('data-hits'))
  for (
    let j = 1;
    j < visible && (await tools.getAttribute('data-wall-id')) !== want;
    j++
  )
    await get('wall-next').click()
  await check()
  await get('wall-desk').click()
  const desk = get('line-desk')
  await desk.waitFor()
  assert.equal(await desk.getAttribute('data-selected'), s.path_id)
  await desk.locator('[data-mode-button=section]').click()
  await page.getByRole('button', { name: /단지 시점으로 복귀/ }).click()
  await desk.waitFor({ state: 'detached' })
  await check()
  assert.equal(
    calls,
    2,
    'One interrupted and one successful request; share the second response',
  )
  await tools.getByRole('button', { name: '원래 시점 복귀' }).click()
  const fresh = page.waitForResponse(
    (r) =>
      exterior.test(r.url()) &&
      r.url().includes('/scenes/' + rev + '/') &&
      r.ok(),
    { timeout: 120000 },
  )
  await page.reload({ waitUntil: 'domcontentloaded' })
  const survey = await (await fresh).json()
  await guide
    .locator('[aria-label="동별 주변 원선"]')
    .waitFor({ timeout: 120000 })
  assert.equal(await plan.getAttribute('data-scene-revision-id'), rev)
  assert.equal(await model.getAttribute('data-wall-id'), null)
  assert.equal(await get('wall-proof').count(), 0)
  // If a passage annotation covers source linework, it must remain first
  // without making the stroke beneath it unreachable. Derive eligibility
  // from this revision, the actual camera scale and the two endpoints.
  let checkedOverlap = 0
  const passages = guide.locator('[data-open=passage]')
  for (let i = 0, n = await passages.count(); i < n; i++) {
    const entry = passages.nth(i)
    const owner = await entry.getAttribute('data-tower')
    await entry.click()
    const documentId = await guide.getAttribute('data-id')
    const marker = survey.notes.find((x) => x.id === documentId)
    assert.ok(marker)
    await guide.locator('.cv-back').click()
    await guide.getByLabel('동별 주변 원선').selectOption(owner)
    await plan.scrollIntoViewIfNeeded()
    const pos = await plan.evaluate(async (el, [x, y]) => {
      await new Promise((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(resolve)),
      )
      const d = el.dataset
      const r = el.querySelector('canvas').getBoundingClientRect()
      return {
        x: r.x + Number(d.originX) + x * d.scale,
        y: r.y + Number(d.originY) - y * d.scale,
        scale: Number(d.scale),
      }
    }, marker.point)
    const under = survey.paths.filter(
      (p) =>
        p.role === 'base' &&
        p.relations.some((r) => r.entity_id === owner) &&
        p.edges.some(({ start: [a, b], end: [c, d], center }) => {
          if (center) return false
          const dx = c - a,
            dy = d - b,
            ux = marker.point[0] - a,
            uy = marker.point[1] - b
          const t = Math.min(
            1,
            Math.max(0, (ux * dx + uy * dy) / (dx * dx + dy * dy || 1)),
          )
          return Math.hypot(ux - dx * t, uy - dy * t) * pos.scale < 4
        }),
    )
    if (under.length) {
      await page.mouse.click(pos.x, pos.y)
      assert.equal(await guide.getAttribute('data-id'), marker.id)
      const cycle = get('campus-next')
      await cycle.waitFor({ timeout: 5000 })
      const seen = new Set([marker.id])
      do {
        await cycle.click()
        const id = await guide.getAttribute('data-id')
        assert.equal(await plan.getAttribute('data-exterior-id'), id)
        assert.equal(await model.getAttribute('data-exterior-id'), id)
        if (id === marker.id) break
        assert.ok(!seen.has(id))
        seen.add(id)
      } while (seen.size <= survey.paths.length + survey.tiles.length + 10)
      assert.equal(await guide.getAttribute('data-id'), marker.id)
      assert.ok(
        under.every((p) => seen.has(p.id)),
        'Annotation hides a nearby source stroke',
      )
      checkedOverlap += under.length
    }
    await guide.locator('.cv-back').click()
  }
  console.log('Strokes independently cycled below plan notes', checkedOverlap)
  // A multi-edge green feature is only rendered along the portions that
  // coincide with the current building's source drawing. Edge zero can be
  // completely unrelated to the path the user asked to review.
  let checkedPortions = 0
  for (let i = 0, n = await passages.count(); i < n; i++) {
    const entry = passages.nth(i)
    const entity = await entry.getAttribute('data-tower')
    const profile = survey.profiles.find((p) => p.entity_id === entity)
    if (!profile) continue
    const corridors = new Set(profile.sides.flatMap((s) => [s.arc, s.line]))
    const green = survey.paths.find(
      (p) =>
        p.role === 'green' &&
        p.relations.some((r) => r.entity_id === entity) &&
        survey.matches.some(
          (m) => m.green_id === p.id && corridors.has(m.base_id),
        ) &&
        !survey.matches.some((m) => m.green_id === p.id && m.green_edge === 0),
    )
    if (!green) continue
    await entry.click()
    const panel = get('campus-proof')
    await panel
      .getByText('동 주변의 평면 경로 및 문자 찾기', { exact: true })
      .click()
    await panel.getByLabel('외부 원문 필터').fill(green.handle)
    await panel
      .getByRole('button')
      .filter({ hasText: green.handle + ' · ' })
      .last()
      .click()
    assert.equal(await guide.getAttribute('data-id'), green.id)
    const ordinal = await guide.getAttribute('data-overlap')
    assert.ok(ordinal, 'Search must select a visible, finite overlap')
    const match = survey.matches[Number(ordinal)]
    assert.equal(match.green_id, green.id)
    assert.ok(corridors.has(match.base_id))
    assert.equal(
      await guide.getAttribute('data-edge'),
      String(match.green_edge),
    )
    await guide.getByRole('button', { name: '선택 확대' }).click()
    for (const el of [plan, model]) {
      assert.equal(await el.getAttribute('data-exterior-id'), green.id)
    }
    const edge = green.edges[match.green_edge]
    const point = (t) => {
      if (!edge.center)
        return edge.start.map((a, k) => a + (edge.end[k] - a) * t)
      const [x, y] = edge.center
      const theta =
        Math.atan2(edge.start[1] - y, edge.start[0] - x) + t * edge.sweep_rad
      return [
        x + edge.radius_m * Math.cos(theta),
        y + edge.radius_m * Math.sin(theta),
      ]
    }
    const visible = await plan.evaluate(
      async (el, pp) => {
        await new Promise((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(resolve)),
        )
        const d = el.dataset,
          c = el.querySelector('canvas').getBoundingClientRect()
        return pp.every(([a, b]) => {
          const x = Number(d.originX) + a * d.scale,
            y = Number(d.originY) - b * d.scale
          return x > 0 && x < c.width && y > 0 && y < c.height
        })
      },
      [
        match.green_from,
        (match.green_from + match.green_to) / 2,
        match.green_to,
      ].map(point),
    )
    assert(visible, 'Zoom leaves the selected overlap outside the plan')
    // The minimum over a subset cannot be smaller than the minimum over
    // the complete drawing path. Check the interval and the current tower.
    const measure = panel.getByTestId('common-distance')
    const value = await measure.getAttribute('data-distance-m')
    assert.ok(value != null && Number.isFinite(Number(value)))
    const full = green.relations.find((r) => r.entity_id === entity)
    assert.ok(Number(value) + 1e-6 >= full.distance_m)
    assert.match(await panel.innerText(), /원문 경로 전체/)
    const other = profile.sides.flatMap((s) => s.connections)
    const alternate = survey.matches.findIndex(
      (v) =>
        v.green_id === green.id &&
        other.some((x) => x.path_id === v.base_id) &&
        survey.paths
          .find((p) => p.id === v.base_id)
          ?.relations.some(
            (r) =>
              r.entity_id === entity && r.distance_m > Number(value) + 0.001,
          ),
    )
    if (alternate >= 0) {
      await panel.locator('[data-pair="' + alternate + '"]').click()
      const measured = await measure.getAttribute('data-distance-m')
      assert.ok(measured != null && Number(measured) > Number(value))
      await panel.locator('[data-pair="' + ordinal + '"]').click()
      assert.equal(await measure.getAttribute('data-distance-m'), value)
    }
    await guide.getByRole('button', { name: '녹지 대조' }).click()
    assert.equal(await guide.getAttribute('data-id'), null)
    assert.equal(await measure.count(), 0)
    for (const el of [plan, model])
      assert.equal(await el.getAttribute('data-exterior-id'), null)
    await guide.locator('.cv-back').click()
    checkedPortions++
  }
  console.log('Finite green search and zoom', checkedPortions)
  assert.deepEqual(errors, [])
  console.log(
    'Campus review passed: basis error/retry, interruption, plan and model, floor identity, section return, reload.',
  )
} finally {
  await browser.close()
}
