// Runs against a dedicated local QA instance. All writes target the new pack project.
import assert from 'node:assert/strict'
import { randomUUID, createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { chromium } from 'playwright'

const url = new URL(process.env.STUDIO_TEST_URL || 'http://127.0.0.1:28106')
assert.equal(url.hostname, '127.0.0.1')
assert.equal(url.protocol, 'http:')
assert.ok(url.port && url.port !== '5173', 'Choose the isolated QA web port')
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
})
const page = await browser.newPage({
  baseURL: url.origin,
  viewport: { width: 1366, height: 768 },
})
const errors = []
page.on('pageerror', (e) => errors.push(String(e)))
const get = (name) => page.getByTestId('inspection-' + name)
const fixture = (name) =>
  readFileSync(new URL('../fixtures/' + name, import.meta.url), 'utf8')
async function request(path, data, etag) {
  const r = await page.request.fetch('/api/v1/' + path, {
    method: data === undefined ? 'GET' : 'POST',
    data,
    headers: {
      'Idempotency-Key': randomUUID(),
      ...(etag ? { 'If-Match': etag } : {}),
    },
  })
  assert.ok(r.ok(), path + ' ' + r.status())
  return r.json()
}
async function design() {
  const { project_id } = await request(
    'data-packs/landscape-support-v1/imports',
    {
      name: '발주 · 준공 검수 ' + randomUUID().slice(0, 8),
      initial_scene: 'draft',
    },
  )
  const root = 'projects/' + project_id + '/'
  const branch = await request(root + 'branches/branch_main')
  const scene = await request(root + 'scenes/' + branch.head_revision_id)
  const entity_id = 'T-A'
  const prop = scene.entities
    .find((e) => e.entity_id === entity_id)
    .properties.find((p) => p.key === 'root_collar_diameter_m')
  assert.equal(prop.value, 0.2)
  const change = await request(root + 'change-sets', {
    ...JSON.parse(fixture('change_set.json')),
    change_set_id: randomUUID(),
    project_id,
    base_review_context_id: branch.active_review_context_id,
    base_scene_revision_id: branch.head_revision_id,
    commands: [
      {
        type: 'set_property',
        entity_id,
        requirement_ids: ['criterion-collar'],
        property: { ...prop, value: 0.08, evidence_ids: [] },
      },
    ],
    reason: '합성 지주 높이 대조',
    evidence_ids: [],
  })
  const path = 'change-sets/' + change.change_set_id
  const {
    preview_id,
    payload_sha256,
    candidate_sha256,
    base_review_context_id,
  } = await request(root + path + '/preview', null)
  const receipt = await request(
    root + 'branches/branch_main/' + path + '/apply',
    {
      preview_id,
      payload_sha256,
      candidate_sha256,
      base_review_context_id,
      acknowledged_finding_ids: [],
    },
    '"' + branch.branch_version + '"',
  )
  return { project_id, receipt }
}
async function download() {
  const wait = page.waitForEvent('download')
  await get('pdf').click()
  const file = await wait
  const data = readFileSync(await file.path())
  assert.equal(data.subarray(0, 4).toString(), '%PDF')
  return createHash('sha256').update(data).digest('hex')
}
async function row(delta) {
  await page
    .locator('[data-testid="inspection-order"][data-delta-mm="' + delta + '"]')
    .waitFor()
  return get('view').getAttribute('data-run-id')
}
try {
  const { project_id, receipt } = await design()
  const home = '/?view=home&project=' + project_id
  await page.goto(home)
  await get('open').click()
  await get('run').click()
  const first = await row('600')
  assert.equal(
    await get('view').getAttribute('data-receipt-id'),
    receipt.receipt_id,
  )
  assert.equal(await get('view').getAttribute('data-entity-id'), 'S-A')
  await get('pair').click()
  await get('original').first().locator('canvas').first().waitFor()
  assert.equal(
    await get('original').last().locator('tr[data-hit=true] td').innerText(),
    '1.8',
  )
  await page.keyboard.press('Escape')
  await get('close-source').waitFor({ state: 'detached' })
  assert.ok(await get('pair').evaluate((el) => document.activeElement === el))
  await get('reason-order').fill('설계와 발주 행 대조 후 정정 요청')
  await get('order-reject').click()
  await get('decision-order').waitFor()
  const hash = await download()
  const csv = fixture('p1-landscape/purchase-order.csv')
  const corrected = csv.replace(/^(PO-A,S-A,[^,]+,)1\.8,/m, '$1' + '1.2,')
  assert.notEqual(corrected, csv)
  await page.getByLabel('합성 자료', { exact: true }).check()
  await get('file-order').setInputFiles({
    name: 'purchase-order.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(corrected),
  })
  await get('run').waitFor()
  assert.equal(await get('order-approve').count(), 0)
  await get('run').click()
  const next = await row('0')
  assert.notEqual(first, next)
  assert.equal(await get('drawing').getAttribute('data-delta-mm'), '600')
  assert.equal(await get('quantity').getAttribute('data-delta-mm'), '600')
  await page.reload()
  await get('version-' + first).click()
  assert.equal(await row('600'), first)
  assert.equal(await download(), hash)
  await get('version-' + next).click()
  assert.equal(await row('0'), next)
  assert.equal(
    await get('view').getAttribute('data-scene-id'),
    receipt.scene_revision_id,
  )
  assert.deepEqual(errors, [])
  console.log(
    JSON.stringify({
      project_id,
      first,
      next,
      receipt: receipt.receipt_id,
      hash,
    }),
  )
} finally {
  await browser.close()
}
