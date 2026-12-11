import assert from 'node:assert/strict'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { chromium } from 'playwright'

const baseURL = process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173'
const out = process.env.P7_TEST_OUTPUT || '.local/acceptance'
mkdirSync(out, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
try {
  const page = await browser.newPage({
    baseURL,
    viewport: { width: 1440, height: 960 },
  })
  const project = 'project_demo'
  const api = '/api/v1/projects/' + project
  const branch = await (
    await page.request.get(api + '/branches/branch_main')
  ).json()
  const briefing = await (
    await page.request.get(
      api +
        '/briefing?' +
        new URLSearchParams({
          branch_id: branch.branch_id,
          review_context_id: branch.active_review_context_id,
        }),
    )
  ).json()
  const name = briefing.snapshot.project_name
  await page.goto('/')
  await page.getByLabel('이름 검색').fill(name)
  await page.locator('[data-project-id="project_demo"]').click()
  const home = page.getByTestId('project-overview')
  await home.getByRole('heading', { name, exact: true }).waitFor()
  assert.equal(
    await home
      .locator('.gc-metrics a')
      .filter({ hasText: '저장 객체' })
      .locator('strong')
      .innerText(),
    briefing.snapshot.docs.scene.entities.length + '개',
  )
  await page.screenshot({ path: join(out, 'p7-project-home.png') })
  const dimensions = []
  for (const [width, height] of [
    [1440, 960],
    [1024, 768],
    [390, 844],
  ]) {
    await page.setViewportSize({ width, height })
    const w = await page.evaluate(() => document.documentElement.scrollWidth)
    dimensions.push({ width, height, documentWidth: w })
    assert.ok(
      w <= width + 1,
      'Dashboard horizontally overflows ' + width + 'px viewport',
    )
  }
  await page.getByRole('button', { name: '업무 메뉴 열기' }).click()
  const nav = page.getByRole('navigation', { name: '업무 메뉴' })
  await nav.getByRole('link', { name: '자료 반입', exact: true }).click()
  await page.getByRole('heading', { name: '자료 반입 및 검수' }).waitFor()
  await page.setViewportSize({ width: 1440, height: 960 })
  await nav.getByRole('link', { name: '프로젝트 홈' }).click()
  await home.waitFor()
  let intercepted = 0
  await page.route('**/briefing?*', (r) => {
    intercepted++
    return r.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({
        code: 'TEMPORARILY_UNAVAILABLE',
        message: '검증을 위한 일시적인 연결 중단',
      }),
    })
  })
  await page.reload()
  await page.getByRole('alert').waitFor()
  assert.ok(intercepted > 0)
  await page.unroute('**/briefing?*')
  await page.getByRole('button', { name: '다시 불러오기' }).click()
  await home.getByRole('heading', { name, exact: true }).waitFor()
  await home.getByRole('link', { name: '스튜디오 열기', exact: true }).click()
  await page.getByTestId('plan').waitFor()
  await page
    .getByRole('navigation', { name: '업무 메뉴' })
    .getByRole('link', { name: '회의·승인' })
    .click()
  await page.getByRole('link', { name: '이 판본 출력' }).click()
  await page.getByRole('heading', { name: '출력 센터', exact: true }).waitFor()
  assert.equal(
    new URL(page.url()).searchParams.get('context'),
    branch.active_review_context_id,
  )
  writeFileSync(
    join(out, 'p7-navigation.json'),
    JSON.stringify(
      {
        browser: browser.version(),
        platform: process.platform,
        dimensions,
        networkRecovery: true,
        source: 'synthetic fixture',
        context: branch.active_review_context_id,
      },
      null,
      2,
    ),
  )
  console.log(
    'Project home, role-scoped live counts, three viewport widths, mobile navigation, recovery and pinned report navigation passed.',
  )
} finally {
  await browser.close()
}
