import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const baseURL = process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173'
const output = process.env.P6_TEST_OUTPUT || '.local/acceptance'
mkdirSync(output, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
try {
  const context = await browser.newContext({
    baseURL,
    viewport: { width: 1440, height: 980 },
  })
  const page = await context.newPage()
  const project = '/api/v1/projects/project_demo'
  const main = await (
    await context.request.get(project + '/branches/branch_main')
  ).json()
  const r = await context.request.post(project + '/branches', {
    headers: { 'Idempotency-Key': randomUUID() },
    data: {
      name: '합성 공동 검토 ' + randomUUID().slice(0, 8),
      from_review_context_id: main.active_review_context_id,
      from_branch_id: 'branch_main',
      from_branch_version: main.branch_version,
    },
  })
  assert.equal(r.status(), 201)
  const branch = await r.json()
  await page.goto(
    '/?' +
      new URLSearchParams({
        project: 'project_demo',
        branch: branch.branch_id,
        view: 'meeting',
      }),
  )
  await page
    .getByRole('heading', { name: '회의 브리핑 및 승인', exact: true })
    .waitFor()
  await page.getByLabel('검토 대상').selectOption('tree_001')
  await page.getByText('고정 장면의 2D·3D 보기', { exact: true }).click()
  const frame = page.frameLocator('iframe[title="검토 장면 2D·3D"]')
  for (const t of ['plan', 'model'])
    await frame
      .locator('[data-testid="' + t + '"][data-selected="tree_001"] canvas')
      .first()
      .waitFor()
  await page.getByLabel('의견 제목').fill('수목 위치 검토')
  await page.getByLabel('요청 내용').fill('원문과 위치를 재확인합니다.')
  await page.getByLabel('검토 기한').fill('2026-12-12')
  await page.getByRole('button', { name: '의견 등록', exact: true }).click()
  await page
    .getByRole('heading', { name: '수목 위치 검토', exact: true })
    .waitFor()
  await page.getByLabel('댓글 또는 조치 사유').fill('수목 위치를 확인했습니다.')
  await page.getByRole('button', { name: '댓글 저장' }).click()
  await page.getByText(/local-editor · 수목 위치를 확인했습니다/).waitFor()
  await page.getByRole('link', { name: '이 판본 출력' }).click()
  await page.getByRole('heading', { name: '출력 센터', exact: true }).waitFor()
  await page.getByLabel('발표 중심').selectOption('object')
  await page.getByLabel('발표 확대 배율').fill('2')
  const formats = {}
  for (const fmt of ['pdf', 'json', 'csv', 'svg', 'glb', 'dxf']) {
    await page.getByLabel('파일 형식').selectOption(fmt)
    await page.getByRole('button', { name: '고정 판본 출력 요청' }).click()
    const btn = page
      .getByRole('button', {
        name: fmt.toUpperCase() + ' 다운로드',
        exact: true,
      })
      .first()
    await btn.waitFor({ timeout: 120000 })
    const [dl] = await Promise.all([page.waitForEvent('download'), btn.click()])
    const stream = await dl.createReadStream()
    const chunks = []
    for await (const chunk of stream) chunks.push(chunk)
    const bytes = Buffer.concat(chunks)
    assert.ok(bytes.length > 100)
    const sha256 = createHash('sha256').update(bytes).digest('hex')
    const row = btn.locator('xpath=ancestor::article')
    await row.getByText('파일 무결성과 포함 범위', { exact: true }).click()
    assert.ok((await row.innerText()).includes(sha256))
    if (fmt === 'json') {
      await page.getByLabel('저장한 JSON 다시 열기').setInputFiles({
        name: 'saved.json',
        mimeType: 'application/json',
        buffer: bytes,
      })
      await page.getByRole('link', { name: /검증된 JSON 장면/ }).waitFor()
      const archive = await row
        .getByRole('link', { name: '발표 장면 열기' })
        .getAttribute('href')
      assert.ok(archive)
      const saved = new URL(archive, baseURL)
      assert.equal(saved.searchParams.get('zoom'), '2')
      assert.ok(saved.searchParams.has('cx') && saved.searchParams.has('cy'))
      const slide = await context.newPage()
      await slide.goto(saved.href)
      await slide
        .locator('[data-testid="plan"][data-selected="tree_001"] canvas')
        .first()
        .waitFor()
      await slide.close()
    }
    formats[fmt] = { bytes: bytes.length, sha256 }
  }
  await page.reload()
  await page
    .getByRole('button', { name: 'PDF 다운로드', exact: true })
    .waitFor()
  await page.screenshot({ path: output + '/p6-meeting.png' })
  await page.getByRole('link', { name: '이 판본 공동 검토' }).click()
  await page.getByRole('heading', { name: '수목 위치 검토' }).waitFor()
  writeFileSync(
    output + '/p6-browser.json',
    JSON.stringify(
      {
        browser: browser.version(),
        platform: process.platform,
        formats,
        scene: branch.head_revision_id,
        context: branch.active_review_context_id,
        synthetic: true,
        external_calls: 0,
      },
      null,
      2,
    ),
  )
  console.log(
    'P6 synthetic meeting, location discussion, six downloads and reload passed.',
  )
} finally {
  await browser.close()
}
