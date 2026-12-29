import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { basename } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import { chromium } from 'playwright'

const baseURL = process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173'
// This scenario restarts the matching API and reads its own database.
// Never fall back to the default Compose project for a custom test URL.
const isolated = baseURL === 'http://127.0.0.1:28106'
assert.ok(isolated || baseURL === 'http://127.0.0.1:5173')
const compose = isolated
  ? ['compose', '--project-name', 'gc01-qa', '--file', '.local/gc01/compose.yaml']
  : ['compose']
const evidence = '.local/acceptance'
const fixtures = 'fixtures/imports/'
const hash = (data) => createHash('sha256').update(data).digest('hex')
const closeTo = (actual, expected, tolerance = 1e-6) =>
  assert.ok(
    Math.abs(actual - expected) <= tolerance,
    `Expected ${expected}, observed ${actual}`,
  )
const slabGUID = '2Rk6dWkVj0kxqQyWmR4T02'
mkdirSync(evidence, { recursive: true })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
})
const ctx = await browser.newContext({
  baseURL,
  viewport: { width: 1540, height: 1000 },
})
const page = await ctx.newPage()
ctx.setDefaultTimeout(25000)
const button = (name) => page.getByRole('button', { name, exact: true })
const screenshots = [],
  sources = [],
  applied = []
const result = { browser: browser.version(), screenshots, sources, applied }
let project, stage
function progress(label) {
  stage = label
  console.log(label)
}
async function snap(name) {
  const file = `import-${name}.png`
  await page.screenshot({ path: evidence + '/' + file })
  screenshots.push(file)
}
async function read(path) {
  const res = await ctx.request.get('/api/v1/projects/' + project + path)
  assert.equal(res.status(), 200, 'Read ' + path.split('?')[0])
  return res.json()
}
async function snapshot() {
  const branch = await read('/branches/branch_main')
  const context = await read('/contexts/' + branch.active_review_context_id)
  const scene = await read('/scenes/' + branch.head_revision_id)
  return { branch, context, scene }
}
async function waitJob(previous, expected = 'succeeded') {
  await page.waitForURL(
    (u) => u.searchParams.has('job') && u.searchParams.get('job') !== previous,
  )
  const jobId = new URL(page.url()).searchParams.get('job')
  const source = new URL(page.url()).searchParams.get('source')
  const badge = page.getByTestId('import-job')
  await page.waitForFunction(
    () =>
      ['succeeded', 'failed', 'cancelled'].includes(
        document.querySelector('[data-testid=import-job]')?.dataset.status,
      ),
    {},
    { timeout: 120000 },
  )
  assert.equal(
    await badge.getAttribute('data-status'),
    expected,
    await badge.innerText(),
  )
  if (expected !== 'succeeded') return { jobId, source }
  await page.getByRole('heading', { name: '후보 검수' }).waitFor()
  const report = await read('/imports/' + jobId)
  const candidates = (await read('/imports/' + jobId + '/candidates?limit=200'))
    .items
  assert.ok(candidates.length > 0)
  return { jobId, source, report, candidates }
}
async function upload(file, expected = 'succeeded') {
  progress('Upload ' + basename(file))
  const original = readFileSync(fixtures + file)
  const before = (await snapshot()).branch.head_revision_id
  const oldJob = new URL(page.url()).searchParams.get('job')
  await page
    .getByLabel('원본 파일', { exact: true })
    .setInputFiles(fixtures + file)
  await page.getByLabel('합성 시연 자료').check()
  await button('업로드 및 반입').click()
  const loaded = await waitJob(oldJob, expected)
  const version = await read('/sources/' + loaded.source)
  const authorized = await read('/sources/' + loaded.source + '/download')
  const bytes = await ctx.request.get(authorized.download_url)
  assert.equal(bytes.status(), 200)
  assert.equal(hash(await bytes.body()), hash(original))
  assert.equal(version.sha256, hash(original))
  assert.equal(version.size_bytes, original.length)
  assert.equal(version.synthetic, true)
  assert.equal((await snapshot()).branch.head_revision_id, before)
  sources.push({
    file,
    sha256: version.sha256,
    bytes: version.size_bytes,
    id: loaded.source,
    job: loaded.jobId,
    status: expected,
    report: loaded.report,
    sceneBeforeReview: before,
  })
  return loaded
}
async function select(candidate) {
  const row = page.locator('.source-candidates > div').filter({
    has: page.getByLabel(candidate.feature.key + ' 적용 선택', {
      exact: true,
    }),
  })
  await row.getByRole('button').click()
  await page.waitForURL(
    (u) => u.searchParams.get('evidence') === candidate.feature.evidence_id,
  )
  const anchor = await read('/evidence/' + candidate.feature.evidence_id)
  await page
    .getByTestId('evidence-anchor')
    .getByText(anchor.locator, { exact: false })
    .waitFor()
  return anchor
}
async function applyCandidate(data, candidate, checkPreview) {
  const anchor = await select(candidate)
  await page
    .getByLabel(candidate.feature.key + ' 적용 선택', { exact: true })
    .check()
  const before = await snapshot()
  await button('자료 기준 활성화').click()
  await page.getByText('현재 검토 맥락에 포함됨').waitFor()
  const active = await snapshot()
  assert.equal(active.branch.head_revision_id, before.branch.head_revision_id)
  const manifest = await read(
    '/source-manifests/' + active.context.source_manifest_version_id,
  )
  assert.ok(manifest.source_version_ids.includes(data.source))
  if (data.report.calibration_version_id)
    assert.ok(
      manifest.calibration_version_ids.includes(
        data.report.calibration_version_id,
      ),
    )
  if (data.report.mapping_profile_id)
    assert.ok(
      manifest.mapping_profile_versions.includes(
        data.report.mapping_profile_id,
      ),
    )
  await button('선택 후보 미리보기').click()
  await page.getByRole('heading', { name: '장면 변경 미리보기' }).waitFor()
  assert.deepEqual((await snapshot()).branch, active.branch)
  if (checkPreview) await checkPreview()
  const [response] = await Promise.all([
    page.waitForResponse(
      (r) => r.url().endsWith('/apply') && r.request().method() === 'POST',
    ),
    button('장면에 적용').click(),
  ])
  assert.equal(response.status(), 200)
  await page.getByTestId('import-receipt').waitFor()
  const receipt = await response.json()
  const after = await snapshot()
  assert.equal(after.scene.scene_revision_id, receipt.scene_revision_id)
  const entity = after.scene.entities.find(
    (e) => e.entity_id === candidate.entity.entity_id,
  )
  assert.deepEqual(entity, candidate.entity)
  assert.deepEqual(
    [entity.vertical.status, entity.vertical.z_min_m, entity.vertical.z_max_m],
    ['unknown', null, null],
  )
  applied.push({
    key: candidate.feature.key,
    entityId: entity.entity_id,
    scene: receipt.scene_revision_id,
    context: receipt.review_context_id,
    receipt: receipt.receipt_id,
    manifest: manifest.source_manifest_version_id,
    evidence: anchor.evidence_id,
    locator: anchor.locator,
  })
  return entity
}

// Measure ink from the actual PDF.js canvas, without using parser coordinates to locate it.
// The synthetic second sheet has one title in the first 75 of its 450 source points.
async function measureTitle(turn) {
  const sheet = page.locator(
    '.document-sheet[data-page="2"][data-turn="' + turn + '"]',
  )
  await sheet.waitFor()
  await page.waitForFunction(() => {
    const c = document.querySelector('.document-sheet[data-page="2"] canvas')
    if (!c || c.width < 100) return false
    const data = c
      .getContext('2d')
      .getImageData(0, 0, c.width, Math.round(c.height / 6)).data
    for (let i = 0; i < data.length; i += 4)
      if (
        data[i + 3] > 200 &&
        data[i] < 100 &&
        data[i + 1] < 100 &&
        data[i + 2] < 100
      )
        return true
    return false
  })
  const observed = await sheet.evaluate((el) => {
    const c = el.querySelector('canvas'),
      hl = el.querySelector('[data-testid=source-highlight]')
    const w = c.width,
      h = c.height,
      data = c.getContext('2d').getImageData(0, 0, w, Math.round(h / 6)).data
    let minX = Infinity,
      minY = Infinity,
      maxX = -1,
      maxY = -1,
      count = 0
    for (let i = 0; i < data.length; i += 4) {
      if (
        data[i + 3] < 200 ||
        Math.max(data[i], data[i + 1], data[i + 2]) > 100
      )
        continue
      const x = (i / 4) % w,
        y = Math.floor(i / 4 / w)
      minX = Math.min(minX, x)
      minY = Math.min(minY, y)
      maxX = Math.max(maxX, x)
      maxY = Math.max(maxY, y)
      count++
    }
    const rect = c.getBoundingClientRect(),
      mark = hl.getBoundingClientRect()
    const points = [
      [minX / w, minY / h],
      [maxX / w, maxY / h],
    ].map(([u, v]) => (el.dataset.turn === '1' ? [1 - v, u] : [u, v]))
    const xs = points.map(([u]) => rect.left + rect.width * u),
      ys = points.map(([, v]) => rect.top + rect.height * v)
    return {
      count,
      sourceInk: [
        (minX / w) * 300,
        (minY / h) * 450,
        (maxX / w) * 300,
        (maxY / h) * 450,
      ],
      screenInk: [
        Math.min(...xs),
        Math.min(...ys),
        Math.max(...xs),
        Math.max(...ys),
      ],
      screenMarker: [mark.left, mark.top, mark.right, mark.bottom],
      display: [rect.width, rect.height],
    }
  })
  assert.ok(observed.count > 80)
  for (const [i, value] of [35, 50, 181, 65].entries())
    closeTo(observed.sourceInk[i], value, 4)
  observed.screenInk.forEach((value, i) =>
    closeTo(value, observed.screenMarker[i], 5),
  )
  return observed
}

async function verifyPdfPageCalibration(pdf) {
  const originalURL = page.url()
  await button('원문 맞춤').click()
  await page.getByText('좌표 보정', { exact: true }).click()
  await page.getByLabel('알려진 거리로 축척 맞추기').check()
  await page.getByLabel('두 점 사이 거리 (m)').fill('10')
  const point = (n) =>
    page.getByRole('group', { name: '기준점 ' + n, exact: true })
  const overlay = (n) =>
    page.locator(
      `.document-sheet[data-page="${n}"] [data-testid=source-overlay]`,
    )
  await point(1).getByRole('button').click()
  await overlay(2).click({ position: { x: 40, y: 50 } })
  await point(2).getByRole('button').click()
  await button('이전 원문 페이지').click()
  await overlay(1).click({ position: { x: 120, y: 80 } })
  await page
    .getByRole('alert')
    .filter({ hasText: '2쪽에서 선택하세요' })
    .waitFor()
  assert.equal(
    await page.getByLabel('기준점 2 원본 X', { exact: true }).inputValue(),
    '',
  )
  assert.equal(await button('보정 저장 및 재반입').isDisabled(), true)
  await button('다음 원문 페이지').click()
  await overlay(2).click({ position: { x: 120, y: 80 } })
  await button('보정 저장 및 재반입').click()
  const calibrated = await waitJob(pdf.jobId)
  assert.equal(
    (await read('/calibrations/' + calibrated.report.calibration_version_id))
      .page,
    2,
  )
  for (const sheet of [1, 2]) {
    const candidate = calibrated.candidates.find(
      (c) => c.feature?.key === `p${sheet}-page_outline-1`,
    )
    assert.ok(candidate)
    assert.equal(Boolean(candidate.entity), sheet === 2)
    const selector = page.getByLabel(candidate.feature.key + ' 적용 선택', {
      exact: true,
    })
    if (sheet === 2) await selector.check()
    assert.equal(await selector.isEnabled(), sheet === 2)
  }
  await page.goto(originalURL)
}

try {
  progress('Create an isolated project')
  await page.goto('/')
  await page
    .getByLabel('프로젝트 이름', { exact: true })
    .fill('반입 검증 ' + randomUUID().slice(0, 8))
  await button('프로젝트 만들기').click()
  await page.waitForURL((u) => u.searchParams.has('project'))
  project = new URL(page.url()).searchParams.get('project')
  assert.match(project, /^[0-9a-f-]{36}$/)
  result.project = project
  assert.deepEqual((await snapshot()).scene.entities, [])
  await page.getByRole('link', { name: '자료 반입', exact: true }).click()

  const pdf = await upload('documents/garden-notes.pdf')
  assert.equal(pdf.report.source_unit, 'pt')
  const title = pdf.candidates.find((c) => c.feature?.label === 'COURTYARD B')
  assert.ok(title)
  assert.ok(
    pdf.candidates.some(
      (c) => c.feature?.attributes?.method === 'table_candidate',
    ),
  )
  assert.ok(pdf.report.warnings.some((w) => w.includes('TEXT_CLIPPED')))
  const titleAnchor = await select(title)
  assert.equal(titleAnchor.page, 2)
  const initialInk = await measureTitle(0)
  await button('원문 시계방향 회전').click()
  await button('원문 확대').click()
  const rotatedInk = await measureTitle(1)
  await snap('pdf-anchor')
  result.pdf = {
    page: titleAnchor.page,
    quote: titleAnchor.quote,
    initialInk,
    rotatedInk,
  }
  const pdfEvidenceURL = page.url()
  await verifyPdfPageCalibration(pdf)

  const scanned = await upload('documents/scanned-plan.pdf')
  assert.ok(
    scanned.candidates.some(
      (c) =>
        c.feature?.attributes.method === 'ocr' &&
        c.feature.label.toUpperCase() === 'NORTH',
    ),
  )
  const image = await upload('documents/garden-plan.png')
  assert.equal(image.report.source_unit, 'px')
  assert.equal(image.report.calibration_required, true)
  assert.equal(image.report.candidate_entity_count, 0)
  const north = image.candidates.find(
    (c) =>
      c.feature?.attributes.method === 'ocr' &&
      c.feature.label.toUpperCase() === 'NORTH',
  )
  assert.ok(north)
  const imageAnchor = await select(north)
  assert.match(imageAnchor.quote, /NORTH/i)
  closeTo(north.feature.attributes.page_width, 720)
  closeTo(north.feature.attributes.page_height, 360)
  await page.getByTestId('source-highlight').waitFor()
  await page.getByText('좌표 보정', { exact: true }).click()
  await button('검산점 추가').click()
  for (const [i, values] of [
    [0, 0, 20, 10],
    [100, 0, 20, 20],
    [0, 100, 30, 10],
  ].entries()) {
    for (const [j, label] of [
      '원본 X',
      '원본 Y',
      '프로젝트 X (m)',
      '프로젝트 Y (m)',
    ].entries()) {
      await page
        .getByLabel('기준점 ' + (i + 1) + ' ' + label, { exact: true })
        .fill(String(values[j]))
    }
  }
  const solution = page.getByTestId('calibration-solution')
  assert.match(await solution.innerText(), /90\.00°/)
  await snap('image-calibration')
  await button('보정 저장 및 재반입').click()
  const calibrated = await waitJob(image.jobId)
  const cal = await read(
    '/calibrations/' + calibrated.report.calibration_version_id,
  )
  closeTo(cal.residual_m, 0)
  cal.matrix_row_major.forEach((v, i) =>
    closeTo(v, [0, 0.1, 20, 0.1, 0, 10, 0, 0, 1][i]),
  )
  const outline = calibrated.candidates.find(
    (c) => c.entity && c.feature.layer === 'page_outline',
  )
  assert.ok(outline)
  const boundary = await applyCandidate(calibrated, outline)
  assert.deepEqual(boundary.geometry.rings[0], [
    [20, 10],
    [20, 82],
    [56, 82],
    [56, 10],
    [20, 10],
  ])
  result.calibration = {
    id: cal.calibration_version_id,
    controlPoints: cal.control_points,
    matrix: cal.matrix_row_major,
    residual_m: cal.residual_m,
  }

  progress(
    'Review a translated calibration before updating the same image outline',
  )
  const firstRevision = (await snapshot()).scene.scene_revision_id
  const evidenceA = outline.feature.evidence_id
  await page.getByText('좌표 보정', { exact: true }).click()
  for (const [i, x] of [25, 25, 35].entries()) {
    await page
      .getByLabel('기준점 ' + (i + 1) + ' 프로젝트 X (m)', { exact: true })
      .fill(String(x))
  }
  await button('보정 저장 및 재반입').click()
  const recalc = await waitJob(calibrated.jobId)
  const newOutline = recalc.candidates.find(
    (c) => c.feature?.key === outline.feature.key,
  )
  assert.equal(newOutline.entity.entity_id, boundary.entity_id)
  assert.notEqual(newOutline.feature.evidence_id, evidenceA)
  let archiveURL
  const updated = await applyCandidate(recalc, newOutline, async () => {
    const comparison = page.getByTestId('recalibration-comparison')
    await comparison.getByText('기존 객체 재보정', { exact: false }).waitFor()
    assert.ok(
      (await comparison.innerText()).includes(
        JSON.stringify(boundary.geometry),
      ),
    )
    assert.ok(
      (await comparison.innerText()).includes(
        JSON.stringify(newOutline.entity.geometry),
      ),
    )
    archiveURL = await comparison
      .getByRole('link', { name: '현재 장면 버전 열기' })
      .getAttribute('href')
    assert.deepEqual((await snapshot()).scene.entities, [boundary])
  })
  assert.deepEqual(
    updated.geometry.rings[0],
    boundary.geometry.rings[0].map(([x, y]) => [x + 5, y]),
  )
  await page.reload()
  assert.deepEqual((await snapshot()).scene.entities, [updated])
  const currentURL = page.url()
  await page.goto(archiveURL)
  await page.getByRole('heading', { name: '저장된 장면 버전' }).waitFor()
  assert.equal(new URL(page.url()).searchParams.get('revision'), firstRevision)
  await page.getByRole('link', { name: '원문 근거 1', exact: true }).click()
  await page.getByTestId('evidence-anchor').waitFor()
  assert.equal(new URL(page.url()).searchParams.get('evidence'), evidenceA)
  assert.deepEqual((await read('/scenes/' + firstRevision)).entities, [
    boundary,
  ])
  result.recalibration = {
    entity: updated.entity_id,
    firstRevision,
    firstGeometry: boundary.geometry,
    firstEvidence: evidenceA,
    updatedGeometry: updated.geometry,
    updatedEvidence: newOutline.feature.evidence_id,
  }
  await page.goto(currentURL)

  const dxf = await upload('dxf/landscape-mm.dxf')
  assert.equal(dxf.report.source_unit, 'mm')
  assert.equal(dxf.report.unsupported_count, 1)
  assert.ok(dxf.report.warnings.some((w) => w.includes('45')))
  await page.getByText('레이어·유형 매핑', { exact: true }).click()
  await page.getByLabel('BAY 매핑', { exact: true }).selectOption('path')
  await button('매핑 저장 및 재반입').click()
  const mapped = await waitJob(dxf.jobId)
  const walk = mapped.candidates.find((c) => c.feature?.key === '40/3E/3A')
  assert.ok(walk)
  await page.getByLabel('DXF handle 선택').selectOption(walk.candidate_id)
  await page
    .getByTestId('drawing-source')
    .locator('details')
    .getByText('3A', { exact: true })
    .waitFor()
  const line = await applyCandidate(mapped, walk)
  assert.equal(line.kind, 'path')
  line.geometry.coordinates.forEach((point, i) =>
    point.forEach((n, j) =>
      closeTo(
        n,
        [
          [12, 4],
          [12, 8],
        ][i][j],
      ),
    ),
  )
  result.dxf = {
    mapping: mapped.report.mapping_profile_id,
    handle: walk.feature.key,
    coordinates: line.geometry.coordinates,
  }

  const aligned = await upload('dxf/text-alignment-m.dxf')
  assert.equal(aligned.report.adapter_version, 4)
  const beforeLabels = await snapshot()
  const markers = []
  for (const [title, center, baseline] of [
    ['보행 폭 2m', [53, 27], []],
    [
      'BLOCK FIT',
      [17, 16],
      [
        [17, 12],
        [17, 20],
      ],
    ],
    [
      'BLOCK ALIGNED',
      [14, 10],
      [
        [20, 10],
        [8, 10],
      ],
    ],
  ]) {
    const candidate = aligned.candidates.find((c) => c.feature?.label === title)
    assert.ok(candidate && !candidate.entity)
    const anchor = await select(candidate)
    assert.equal(anchor.quote, title)
    assert.equal(anchor.locator, candidate.feature.key)
    const marker = await page
      .getByTestId('drawing-source')
      .locator('g.selected[data-source-key]')
      .evaluate((g) => {
        const circle = g.querySelector('circle')
        const endpoints = g.querySelector('polyline')?.points
        return {
          handle: g.dataset.sourceKey,
          center: [circle.cx.baseVal.value, circle.cy.baseVal.value],
          baseline: Array.from(endpoints ?? [], (point) => [point.x, point.y]),
        }
      })
    assert.equal(marker.handle, anchor.locator)
    marker.center.forEach((n, i) => closeTo(n, center[i]))
    assert.equal(marker.baseline.length, baseline.length)
    marker.baseline.forEach((p, i) =>
      p.forEach((n, j) => closeTo(n, baseline[i][j])),
    )
    markers.push({ text: title, ...marker })
  }
  assert.deepEqual(await snapshot(), beforeLabels)
  result.dxf.textAnchors = markers

  const ifc = await upload('ifc/landscape-mm.ifc')
  assert.equal(ifc.report.unsupported_count, 1)
  const slab = ifc.candidates.find((c) => c.feature?.key === slabGUID)
  assert.ok(slab && slab.entity)
  await page.getByLabel('IFC GlobalId 선택').selectOption(slab.candidate_id)
  assert.match(
    await page.getByTestId('drawing-source').locator('details').innerText(),
    /Recycled stone/,
  )
  await snap('ifc-source')
  const placed = await applyCandidate(ifc, slab)
  const ring = placed.geometry.rings[0]
  assert.deepEqual(
    [
      Math.min(...ring.map((p) => p[0])),
      Math.max(...ring.map((p) => p[0])),
      Math.min(...ring.map((p) => p[1])),
      Math.max(...ring.map((p) => p[1])),
    ],
    [6, 8, 20, 24],
  )
  const nativeAsset = await ctx.request.get(
    '/api/v1/projects/' +
      project +
      '/geometry-assets/' +
      placed.canonical_geometry_asset.asset_id +
      '/content',
  )
  assert.equal(nativeAsset.status(), 200)
  const native = await nativeAsset.body()
  assert.equal(hash(native), placed.canonical_geometry_asset.sha256)
  assert.match(native.toString('utf8'), /IFCEXTRUDEDAREASOLID/)
  const mesh = await read(
    '/geometry-assets/' + placed.derived_mesh_asset_id + '/content',
  )
  assert.equal(mesh.triangles.length, 12)
  assert.equal(mesh.vertices.length, 8)
  await page.getByRole('link', { name: '배치 스튜디오 열기' }).click()
  const model = page.locator(
    '[data-testid=model][data-imported-mesh-count="1"]',
  )
  await model.waitFor()
  await page
    .locator('button[data-entity-id="' + placed.entity_id + '"]')
    .click()
  const caption = model.locator('[data-anchor-xyz]')
  await page.waitForFunction(() =>
    document
      .querySelector('[data-testid=model] [data-anchor-xyz]')
      ?.dataset.anchorXyz?.startsWith('7,22,'),
  )
  const projected = await caption.evaluate((el) => {
    const b = el.closest('.viewport').getBoundingClientRect()
    return {
      point: [
        b.left + Number(el.dataset.screenX),
        b.top + Number(el.dataset.screenY),
      ],
      xyz: el.dataset.anchorXyz.split(',').map(Number),
    }
  })
  projected.xyz.forEach((n, i) => closeTo(n, [7, 22, 1.9][i]))
  await page.locator('button[data-entity-id="' + line.entity_id + '"]').click()
  await page.mouse.click(...projected.point)
  await page.waitForFunction(
    (id) =>
      document.querySelector('[data-testid=inspector]')?.dataset.entityId ===
      id,
    placed.entity_id,
  )
  await snap('ifc-model')
  result.ifc = {
    guid: slabGUID,
    nativeSha256: hash(native),
    meshId: placed.derived_mesh_asset_id,
    triangles: 12,
    vertices: 8,
    meshPick: projected.xyz,
  }
  await page.getByRole('link', { name: '원문 근거 1', exact: true }).click()
  await page
    .getByTestId('evidence-anchor')
    .getByText(slabGUID, { exact: false })
    .waitFor()
  const ifcEvidenceURL = page.url()
  const beforeRestart = await snapshot()
  assert.equal(beforeRestart.scene.entities.length, 3)

  progress(
    'Restart only the API and restore the same project and original evidence URLs',
  )
  execFileSync('docker', [...compose, 'restart', 'api'], { stdio: 'pipe' })
  let ready = false
  const deadline = Date.now() + 60000
  while (Date.now() < deadline) {
    const health = await ctx.request.get('/api/v1/health').catch(() => null)
    if (health?.ok() && (await health.json()).status === 'ok') {
      ready = true
      break
    }
    await sleep(300)
  }
  assert.ok(ready, 'Database-backed API readiness after restart')
  await page.reload()
  await page
    .getByTestId('evidence-anchor')
    .getByText(slabGUID, { exact: false })
    .waitFor()
  assert.equal(page.url(), ifcEvidenceURL)
  assert.deepEqual(await snapshot(), beforeRestart)
  // Query the same immutable manifest through PostGIS, independently of the API projection.
  const revision = beforeRestart.scene.scene_revision_id
  assert.match(revision, /^[0-9a-f-]{36}$/)
  assert.match(placed.entity_id, /^[0-9a-f-]{36}$/)
  const persisted = JSON.parse(
    execFileSync(
      'docker',
      [
        ...compose,
        'exec',
        '-T',
        'db',
        'psql',
        '-XAt',
        '-U',
        'groundcheck',
        '-d',
        isolated ? 'gc01qa' : 'groundcheck',
        '-c',
        `SELECT json_build_object('area_m2',ST_Area(e.shape),'height_status',e.attributes->'vertical'->>'status',
      'mesh',e.attributes->>'derived_mesh_asset_id') FROM scene_entities m JOIN entity_versions e USING(project_id,entity_id,version_id)
      WHERE m.project_id='${project}' AND m.scene_revision_id='${revision}' AND m.entity_id='${placed.entity_id}'`,
      ],
      { encoding: 'utf8' },
    ).trim(),
  )
  assert.deepEqual(persisted, {
    area_m2: 8,
    height_status: 'unknown',
    mesh: placed.derived_mesh_asset_id,
  })
  result.ifc.postgis = persisted
  await page.goto(pdfEvidenceURL)
  await page
    .getByTestId('evidence-anchor')
    .getByText('COURTYARD B', { exact: true })
    .waitFor()
  await measureTitle(0)
  await page.goto('/?project=' + project)
  await model.waitFor()
  assert.equal(
    (await read('/calibrations/' + cal.calibration_version_id)).residual_m,
    cal.residual_m,
  )
  assert.equal(
    (await read('/imports/' + ifc.jobId + '/candidates?limit=200')).items
      .length,
    ifc.candidates.length,
  )
  result.restored = {
    context: beforeRestart.context.review_context_id,
    scene: beforeRestart.scene.scene_revision_id,
    version: beforeRestart.branch.branch_version,
    objects: beforeRestart.scene.entities.length,
    ifcEvidence: slab.feature.evidence_id,
    pdfEvidence: title.feature.evidence_id,
  }
  writeFileSync(
    evidence + '/import-browser-result.json',
    JSON.stringify(result, null, 2) + '\n',
  )
  console.log(
    'Passed import browser flow for project',
    project,
    'branch v' + beforeRestart.branch.branch_version,
  )
} catch (error) {
  await snap('browser-failure').catch(() => {})
  console.error('Failed stage:', stage)
  console.error(
    'Visible status:',
    (
      await page
        .locator('[role=alert],[data-testid=import-job]')
        .allTextContents()
    )
      .join(' ')
      .slice(0, 500),
  )
  throw error
} finally {
  await browser.close()
}
