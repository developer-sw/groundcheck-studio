// Opt-in, read-only browser test. The isolated QA branch must already have
// connected drawings, a mirrored stall and an interpretable canopy frame.
// Search only frames the camera. Deselect, then click the actual canvases.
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
    ['project', 'branch'].every(
      (k) => url.searchParams.getAll(k).length === 1 && url.searchParams.get(k),
    ) &&
    url.searchParams.size === 2,
  'Set GC_CAMPUS_QA_URL to a local QA Studio with project and branch.',
)
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || 'chrome',
})
try {
  const ctx = await browser.newContext({
    locale: 'ko-KR',
    serviceWorkers: 'block',
    viewport: { width: 1920, height: 1200 },
  })
  const errors = []
  await ctx.route('**/*', (route) => {
    const req = route.request()
    return new URL(req.url()).origin === url.origin &&
      ['GET', 'HEAD'].includes(req.method())
      ? route.continue()
      : route.abort()
  })
  const page = await ctx.newPage()
  page.setDefaultTimeout(60000)
  page.on('pageerror', (e) => errors.push(e.name))
  const get = (id) => page.getByTestId(id)
  const tools = get('site-tools')
  const button = (name) => tools.getByRole('button', { name, exact: true })
  const layer = tools.getByLabel('조경 레이어 보기')
  const response = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname.endsWith('/landscape') && r.status() === 200,
    { timeout: 120000 },
  )
  await page.goto(url.href, { waitUntil: 'domcontentloaded' })
  const data = await (await response).json()
  assert.equal(data.branch_id, url.searchParams.get('branch'))
  assert.equal(data.comparison_only, false)
  const base = data.drawings.find((d) => d.role === 'base')
  assert.ok(base?.sha256)
  const ready = async () =>
    page.waitForFunction(
      () =>
        document.querySelector('[data-testid="site-tools"]')?.dataset.status ===
        'ready',
    )
  await ready()
  const frame = async () =>
    page.evaluate(async () => {
      for (let i = 0; i < 4; i++) await new Promise(requestAnimationFrame)
    })
  const selected = async (id) => {
    await page.waitForFunction(
      (id) =>
        ['plan', 'model', 'site-info', 'site-tools'].every(
          (t) =>
            document.querySelector('[data-testid="' + t + '"]')?.dataset
              .siteId === id,
        ),
      id,
    )
    await frame()
    assert.equal(await tools.getAttribute('data-proof'), data.binding_sha256)
    assert.equal(
      await tools.getAttribute('data-context'),
      data.review_context_id,
    )
    for (const view of ['plan', 'model'])
      assert.equal(
        await get(view).getAttribute('data-scene-revision-id'),
        data.scene_revision_id,
      )
    if (id) {
      const proof = await get('site-info').locator('.site-key').innerText()
      assert.ok(
        proof.includes(id.slice('base/'.length)) &&
          proof.includes(base.sha256.slice(0, 12)),
      )
    }
  }
  const cases = [
    data.layers.fixtures.find((f) => f.kind === 'parking' && f.reflected),
    data.layers.fixtures.find((f) => f.kind === 'pergola' && f.canopy?.frame),
  ]
  async function search(f) {
    const id = 'base/' + f.path
    await tools.getByLabel('조경 검색').fill(f.path)
    const options = tools.locator('button[data-item]')
    await options.first().waitFor()
    const index = await options.evaluateAll(
      (list, id) => list.findIndex((b) => b.dataset.item === id),
      id,
    )
    assert.ok(index >= 0, 'Search must return the placement')
    await options.nth(index).click()
    await selected(id)
    return id
  }
  for (const f of cases) {
    assert.ok(f, 'Missing required QA drawing feature')
    const type = f.kind === 'parking' ? 'parking' : 'facility'
    await button('단지 복귀').click()
    const id = await search(f)
    await layer.selectOption(type)
    await page.getByLabel('입체 시점', { exact: true }).selectOption('상부')
    await frame()
    for (const view of ['plan', 'model']) {
      await button('조경 선택 해제').click()
      await selected('')
      const panel = get(view)
      const point = await panel.evaluate(
        (el, { view, xy }) => {
          const b = (
            view === 'plan'
              ? el.querySelector('.konvajs-content')
              : el.querySelector('canvas')
          ).getBoundingClientRect()
          const p = el.dataset
          const x = view === 'plan' ? +p.originX + xy[0] * p.scale : b.width / 2
          const y =
            view === 'plan' ? +p.originY - xy[1] * p.scale : b.height / 2
          if (!(x > 0 && y > 0 && x < b.width && y < b.height))
            throw Error('Off screen')
          return [b.x + x, b.y + y]
        },
        { view, xy: f.xy },
      )
      await page.mouse.click(...point)
      await selected(id)
      if (f.canopy) {
        const proof = get('canopy-evidence')
        assert.equal(await proof.getAttribute('data-version'), f.canopy.edition)
        const text = await proof.innerText()
        assert.ok(
          text.includes(f.canopy.frame.handle) &&
            text.includes('입체 표현 가정'),
        )
      }
    }
    await button('조경').click()
    await frame()
    assert.equal(new URL(page.url()).searchParams.has('sitePick'), false)
    assert.equal(await get('site-candidates').count(), 0)
    assert.equal(await get('site-info').count(), 0)
    for (const t of ['plan', 'model', 'site-tools'])
      assert.ok(!(await get(t).getAttribute('data-site-id')))
    await button('조경').click()
    await selected(id)
    assert.equal(await get('site-candidates').count(), 0)
    await layer.selectOption(type === 'parking' ? 'facility' : 'parking')
    await selected('')
    assert.equal(await get('site-candidates').count(), 0)
    await layer.selectOption(type)
    await selected('')
  }
  await search(cases[0])
  await button('조경').click()
  const object = page.locator('button[data-entity-id]:visible').first()
  const entity = await object.getAttribute('data-entity-id')
  assert.ok(entity)
  await object.click()
  await frame()
  assert.equal(await get('plan').getAttribute('data-selected'), entity)
  await button('조경').click()
  await selected('')
  assert.equal(await get('plan').getAttribute('data-selected'), entity)
  assert.deepEqual(errors, [])
  console.log(
    'Read-only landscape review: both directions, placement evidence and layer reset passed.',
  )
} finally {
  await browser.close()
}
