// Local numeric regression. No CAD, Studio server, project or credentials.
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { build } from 'vite'

const root = fileURLToPath(new URL('../apps/web/', import.meta.url))
const result = await build({
  root,
  configFile: false,
  envFile: false,
  envPrefix: [],
  define: { 'process.env.NODE_ENV': '"production"' },
  publicDir: false,
  logLevel: 'error',
  build: {
    write: false,
    lib: { entry: 'src/campusDistance.ts', name: 'metric', formats: ['iife'] },
  },
})
const chunks = [result].flat().flatMap((item) => item.output)
const js = chunks.filter((r) => r.type === 'chunk' && r.isEntry)
assert.equal(js.length, 1)
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || 'chrome',
})
try {
  const page = await browser.newPage()
  const faults = []
  page.on('pageerror', (e) => faults.push(e.message))
  await page.route('**/*', (route) => route.abort())
  await page.addScriptTag({ content: js[0].code })
  assert.deepEqual(faults, [])
  const observations = await page.evaluate(() => {
    const rect = (a, b, c, d) => [
      [a, b],
      [a, d],
      [c, d],
      [c, b],
      [a, b],
    ]
    const plane = [rect(0, 0, 10, 10), rect(2, 2, 8, 8)]
    const line = (start, end) => ({ start, end })
    const circle = (x, y, radius_m, sweep_rad = 2 * Math.PI) => {
      const at = (w) => [x + radius_m * Math.cos(w), y + radius_m * Math.sin(w)]
      return {
        start: at(0),
        end: at(sweep_rad),
        center: [x, y],
        radius_m,
        sweep_rad,
      }
    }
    const cases = []
    const pair = (label, edge, want, u = 0, v = 1) => {
      for (const [from, to] of [
        [u, v],
        [v, u],
      ]) {
        const gap = window.metric.intervalDistance(edge, from, to, plane)
        cases.push({ label, want, gap })
      }
    }
    pair('clips to fraction', line([-12, 3], [4, 3]), 4, 0.25, 0.5)
    pair('crosses twice', line([-7, 4], [14, 4]), 0)
    pair('inside hole', line([3, 3], [6, 7]), 1)
    pair('degenerate vertex', line([8, 8], [8, 8]), 0)
    pair('inside material', line([0.5, 1], [1, 1]), 0)
    pair('circle inside hole', circle(5, 5, 1.4), 1.6)
    pair('interior tangent', circle(5, -3, 3), 0, 0.13, 0.75)
    pair('excluded tangent', circle(-3, 5, 3), 3, 0.25, 0.75)
    pair('clockwise', circle(-3, 5, 2, -Math.PI), 1, 0, 0.5)
    pair('near contact', circle(5, -1.00008, 1), 0.00008, 0.1, 0.45)
    pair(
      'non-convex arc',
      circle(-1, -1, 0.25, 1.7 * Math.PI),
      Math.SQRT2 - 0.25,
    )
    const held = window.metric.intervalDistance(circle(-3, 5, 3), 0, 1, [
      Array(200001).fill([0, 0]),
    ])
    return { cases, held }
  })
  assert.equal(observations.held, null)
  for (const { label, want, gap } of observations.cases) {
    assert.ok(Number.isFinite(gap), label)
    assert.ok(Math.abs(Number(gap.toFixed(6)) - want) <= 1e-6, label)
  }
  console.log(
    'Finite interval checks',
    observations.cases.length,
    'and work limit passed.',
  )
} finally {
  await browser.close()
}
