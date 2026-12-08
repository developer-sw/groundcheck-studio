import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromium } from 'playwright'

const baseURL = process.env.STUDIO_TEST_URL || 'http://127.0.0.1:5173'
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
})
try {
  const ctx = await browser.newContext({ baseURL })
  const page = await ctx.newPage()
  const headers = { 'Idempotency-Key': randomUUID() }
  const made = await ctx.request.post('/api/v1/projects', {
    headers,
    data: { name: '작업 이력 합성 검수', data_policy: 'synthetic_only' },
  })
  assert.equal(made.status(), 201)
  const project = (await made.json()).project_id
  const api = '/api/v1/projects/' + project
  const branch = await (
    await ctx.request.get(api + '/branches/branch_main')
  ).json()
  await page.goto('/?' + new URLSearchParams({ project, view: 'jobs' }))
  const panel = page.getByTestId('job-center')
  await panel.getByText('실시간 연결됨').waitFor()
  const j = await ctx.request.post(api + '/clones', {
    headers: { 'Idempotency-Key': randomUUID() },
    data: {
      name: '독립 합성 복사본',
      from_review_context_id: branch.active_review_context_id,
    },
  })
  assert.equal(j.status(), 202, await j.text())
  const jid = (await j.json()).job_id
  const link = panel.getByRole('link', { name: '복제한 프로젝트 열기' })
  await link.waitFor({ timeout: 60000 })
  const url = await link.getAttribute('href')
  const items = (
    await (await ctx.request.get(api + '/events')).json()
  ).items.filter((x) => x.resource_id === jid)
  assert.deepEqual(
    items.map((x) => x.type),
    ['job.queued', 'job.running', 'job.succeeded'],
  )
  const last = items[0].sequence
  const messages = await page.evaluate(
    async ({ api, last }) => {
      // The same-origin dev relay supplies the local identity in the browser tests.
      const response = await fetch(api + '/events/stream', {
        headers: { 'Last-Event-ID': String(last) },
        signal: AbortSignal.timeout(12000),
      })
      const stream = response.body
        .pipeThrough(new TextDecoderStream())
        .getReader()
      let text = ''
      try {
        while (!text.includes('event: job.succeeded')) {
          const chunk = await stream.read()
          if (chunk.done) break
          text += chunk.value
        }
      } finally {
        await stream.cancel()
      }
      return text
    },
    { api, last },
  )
  assert.match(messages, /event: job.running/)
  assert.doesNotMatch(messages, /event: job.queued/)
  await page.route('**/events/stream', (r) =>
    r.fulfill({ status: 503, body: '' }),
  )
  await page.reload()
  await panel.getByText('상태 조회로 갱신 중').waitFor()
  await link.waitFor()
  assert.equal(await link.getAttribute('href'), url)
  await link.click()
  assert.notEqual(new URL(page.url()).searchParams.get('project'), project)
} finally {
  await browser.close()
}
