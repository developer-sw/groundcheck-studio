import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const fixture = 'fixtures/imports/dxf/survey-marker-mm.dxf'
const sha = createHash('sha256').update(readFileSync(fixture)).digest('hex')
const evidence = '.local/acceptance'
mkdirSync(evidence, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const context = await browser.newContext({
  baseURL: process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173',
  viewport: { width: 1440, height: 1000 },
  deviceScaleFactor: 1,
})
context.setDefaultTimeout(30_000)

async function read(project, path) {
  const res = await context.request.get('/api/v1/projects/' + project + path)
  assert.equal(res.status(), 200, path)
  return res.json()
}
async function scene(project) {
  const branch = await read(project, '/branches/branch_main')
  return read(project, '/scenes/' + branch.head_revision_id)
}
async function selection(page, id) {
  await page.waitForFunction((id) => {
    const sel = (v) =>
      document.querySelector('[data-testid=' + v + ']')?.dataset
    return (
      sel('plan')?.selected === id &&
      sel('model')?.selected === id &&
      (sel('inspector')?.entityId ?? '') === id
    )
  }, id)
}
async function previewProject(page, kind) {
  const button = (name) => page.getByRole('button', { name, exact: true })
  await page.goto('/')
  await page
    .getByLabel('프로젝트 이름', { exact: true })
    .fill('DXF ' + kind + ' QA ' + randomUUID().slice(0, 8))
  await button('프로젝트 만들기').click()
  await page.waitForURL((u) => u.searchParams.has('project'))
  const project = new URL(page.url()).searchParams.get('project')
  assert.match(project, /^[0-9a-f-]{36}$/)
  console.log('Comparing ' + kind + ' in new project ' + project)
  assert.deepEqual((await scene(project)).entities, [])
  await page.getByRole('link', { name: '자료 반입', exact: true }).click()
  await page.getByLabel('원본 파일', { exact: true }).setInputFiles(fixture)
  await page.getByLabel('합성 시연 자료').check()
  await button('업로드 및 반입').click()
  await page.waitForURL((u) => u.searchParams.has('job'))
  const url = new URL(page.url()),
    sourceId = url.searchParams.get('source'),
    rawJob = url.searchParams.get('job')
  assert.equal((await read(project, '/sources/' + sourceId)).sha256, sha)
  const row = page.getByLabel('30 적용 선택', { exact: true })
  await row.waitFor({ timeout: 90_000 })
  let job = rawJob
  if (kind === 'tree') {
    await page.getByText('레이어·유형 매핑', { exact: true }).click()
    await page
      .getByLabel('SURVEY_CONTROL 매핑', { exact: true })
      .selectOption('tree')
    await button('매핑 저장 및 재반입').click()
    await page.waitForURL(
      (u) => u.searchParams.has('job') && u.searchParams.get('job') !== rawJob,
    )
    job = new URL(page.url()).searchParams.get('job')
    await row.waitFor({ timeout: 90_000 })
  }
  const report = await read(project, '/imports/' + job)
  if (kind === 'tree') {
    const profile = await read(
      project,
      '/mapping-profiles/' + report.mapping_profile_id,
    )
    assert.equal(profile.source_version_id, sourceId)
    assert.ok(
      profile.entries.some(
        (e) => e.source_path === 'SURVEY_CONTROL' && e.target_field === 'tree',
      ),
    )
  } else {
    assert.equal(report.mapping_profile_id, null)
  }
  const { items } = await read(project, '/imports/' + job + '/candidates')
  assert.equal(items.length, 1)
  const candidate = items[0]
  assert.equal(candidate.feature.attributes.handle, '30')
  assert.equal(candidate.feature.layer, 'SURVEY_CONTROL')
  assert.equal(candidate.feature.attributes.entity_type, 'POINT')
  assert.deepEqual(candidate.feature.geometry.coordinates, [1000, 2000])
  assert.deepEqual(candidate.feature.attributes.source_z_range, [7250, 7250])
  assert.equal(candidate.entity.kind, kind)
  await row.check()
  await button('자료 기준 활성화').click()
  await button('선택 후보 미리보기').click()
  await button('장면에 적용').click()
  await page
    .getByRole('link', { name: '배치 스튜디오 열기', exact: true })
    .click()
  const state = await scene(project)
  assert.equal(state.entities.length, 1)
  const entity = state.entities[0]
  assert.deepEqual(entity, candidate.entity)
  assert.deepEqual(entity.geometry, { type: 'point', coordinates: [1, 2] })
  assert.deepEqual(
    [entity.vertical.status, entity.vertical.z_min_m, entity.vertical.z_max_m],
    ['unknown', null, null],
  )
  assert.deepEqual(entity.evidence_ids, [candidate.feature.evidence_id])
  assert.equal(entity.properties.length, 0)
  assert.equal(entity.catalog_item_id, null)
  const plan = page.getByTestId('plan'),
    model = page.getByTestId('model')
  await page
    .getByTestId('inspector')
    .getByText('객체 식별자와 도면 정보', { exact: true })
    .click()
  await page
    .getByTestId('inspector')
    .getByText(entity.entity_id, { exact: true })
    .waitFor()
  const clear = async () => {
    await plan
      .locator('canvas')
      .first()
      .click({ position: { x: 25, y: 25 } })
    await selection(page, '')
  }
  await clear()
  // This scene contains exactly one point, and fit centers it in the plan.
  await plan.locator('canvas').first().click()
  await selection(page, entity.entity_id)
  const planXY = await plan.evaluate((el) => ({
    x: Number(el.dataset.originX) + Number(el.dataset.scale),
    y: Number(el.dataset.originY) - 2 * Number(el.dataset.scale),
  }))
  const projection = await model
    .locator('[data-anchor-xyz]')
    .evaluate((el) => ({
      x: Number(el.dataset.screenX),
      y: Number(el.dataset.screenY),
      xyz: el.dataset.anchorXyz.split(',').map(Number),
    }))
  assert.deepEqual(projection.xyz.slice(0, 2), [1, 2])
  if (kind === 'reference_proxy') {
    assert.equal(projection.xyz[2], 0)
    await page.getByText('참조점 높이 미확인', { exact: false }).waitFor()
  }
  await clear()
  await model
    .locator('canvas')
    .first()
    .click({ position: { x: projection.x, y: projection.y } })
  await selection(page, entity.entity_id)
  await page
    .getByTestId('inspector')
    .getByText('미확인', { exact: true })
    .waitFor()
  const planInk = await measure(page, plan, planXY),
    modelInk = await measure(page, model, projection)
  const screenshot = await page.locator('.views.split').screenshot()
  await page.getByRole('link', { name: '원문 근거 1', exact: true }).click()
  await page
    .getByTestId('drawing-source')
    .locator('summary')
    .getByText('30', { exact: true })
    .waitFor()
  assert.equal(
    new URL(page.url()).searchParams.get('evidence'),
    candidate.feature.evidence_id,
  )
  const anchor = await read(
    project,
    '/evidence/' + candidate.feature.evidence_id,
  )
  assert.deepEqual([anchor.source_version_id, anchor.locator], [sourceId, '30'])
  return {
    screenshot,
    record: {
      kind,
      project,
      sourceId,
      sha,
      handle: anchor.locator,
      mapping: report.mapping_profile_id,
      job,
      sceneRevision: state.scene_revision_id,
      entityId: entity.entity_id,
      rawZmm: candidate.feature.attributes.source_z_range,
      xy: entity.geometry.coordinates,
      vertical: entity.vertical,
      plan: planInk,
      model: modelInk,
    },
  }
}

// Count actual rendered pixels around the selected projection on each canvas.
async function measure(page, view, center) {
  const png = await view
    .locator('canvas')
    .first()
    .screenshot({ style: '.map-caption {visibility:hidden !important}' })
  return page.evaluate(
    async ({ png, center }) => {
      const image = new Image()
      image.src = 'data:image/png;base64,' + png
      await image.decode()
      const canvas = document.createElement('canvas')
      canvas.width = image.width
      canvas.height = image.height
      const ctx = canvas.getContext('2d')
      ctx.drawImage(image, 0, 0)
      const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data
      let ink = 0,
        green = 0,
        left = Infinity,
        right = -Infinity,
        top = Infinity,
        bottom = -Infinity
      const cx = Math.round(center.x),
        cy = Math.round(center.y)
      for (let y = cy - 22; y <= cy + 22; y++)
        for (let x = cx - 22; x <= cx + 22; x++) {
          const k = 4 * (y * canvas.width + x),
            r = pixels[k],
            g = pixels[k + 1],
            b = pixels[k + 2]
          if (b > r + 3 && b > g + 10) {
            ink++
            left = Math.min(left, x)
            right = Math.max(right, x)
            top = Math.min(top, y)
            bottom = Math.max(bottom, y)
          }
          if (g > r + 9 && g > b + 17) green++
        }
      return {
        ink,
        green,
        width: ink ? right - left + 1 : 0,
        height: ink ? bottom - top + 1 : 0,
      }
    },
    { png: png.toString('base64'), center },
  )
}

try {
  const left = await context.newPage(),
    right = await context.newPage()
  const ref = await previewProject(left, 'reference_proxy'),
    mapped = await previewProject(right, 'tree')
  assert.notEqual(ref.record.project, mapped.record.project)
  assert.equal(ref.record.sha, mapped.record.sha)
  assert.deepEqual(ref.record.xy, mapped.record.xy)
  for (const view of ['plan', 'model']) {
    const marker = ref.record[view],
      tree = mapped.record[view]
    assert.ok(
      marker.ink > 90 &&
        marker.width >= 14 &&
        marker.width <= 24 &&
        marker.height >= 14 &&
        marker.height <= 24,
      view + ' marker ' + JSON.stringify(marker),
    )
    assert.ok(
      tree.green > 65 && tree.green > marker.green + 50,
      view + ' tree ' + JSON.stringify({ marker, tree }),
    )
  }
  // Compose the two untouched studio captures into a labeled side-by-side comparison.
  const comparison = await context.newPage()
  await comparison.setContent(
    '<html lang="ko"><style>*{box-sizing:border-box}body{margin:0;display:flex;font:600 18px sans-serif;color:#26392e;background:#f4f5ef}figure{margin:0;padding:14px;width:50%}figcaption{padding-bottom:8px}img{display:block;width:100%}</style></html>',
  )
  await comparison.setViewportSize({ width: 2160, height: 700 })
  await comparison.evaluate(
    async (captures) => {
      for (const [label, data] of captures) {
        const figure = document.createElement('figure'),
          caption = document.createElement('figcaption'),
          img = new Image()
        caption.textContent = label
        img.src = 'data:image/png;base64,' + data
        await img.decode()
        figure.append(caption, img)
        document.body.append(figure)
      }
    },
    [
      ['기본 참조점 · DXF POINT 30', ref.screenshot.toString('base64')],
      ['수목으로 매핑 · DXF POINT 30', mapped.screenshot.toString('base64')],
    ],
  )
  await comparison
    .locator('body')
    .screenshot({ path: evidence + '/reference-points.png' })
  const result = {
    browser: browser.version(),
    reference: ref.record,
    mappedTree: mapped.record,
  }
  writeFileSync(
    evidence + '/reference-points.json',
    JSON.stringify(result, null, 2) + '\n',
  )
  console.log(JSON.stringify(result, null, 2))
} finally {
  await browser.close()
}
