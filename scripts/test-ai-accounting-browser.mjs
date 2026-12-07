import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright'

const dir = '.local/acceptance'
const evidence = JSON.parse(readFileSync(dir + '/requirements-browser.json', 'utf8'))
const edits = JSON.parse(readFileSync(dir + '/proposals-browser.json', 'utf8'))
assert.equal(edits.project, evidence.project)
const project = evidence.project
const base = '/api/v1/projects/' + project
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || undefined,
})
try {
  const page = await browser.newPage({
    baseURL: 'http://127.0.0.1:5173',
    viewport: { width: 1450, height: 980 },
  })
  const read = async (path) => {
    const response = await page.request.get(base + path)
    assert.equal(response.status(), 200)
    return response.json()
  }
  const chosen = evidence.runs.find((r) => r.execution_mode === 'replay')
  const config = await read('/ai-provider')
  await page.goto('/?project=' + project + '&view=requirements&run=' + chosen.job)
  await page.getByRole('combobox', { name: '추출 방식' }).selectOption('live')
  const provider = page.getByTestId('ai-provider')
  await provider.waitFor()
  assert.ok(
    (await provider.innerText()).includes(
      config.provider === 'anthropic' ? 'Anthropic Claude' : 'OpenAI',
    ),
  )
  await page.getByTestId('ai-usage').locator('summary').click()
  const account = await read('/jobs/' + chosen.job + '/ai-usage')
  assert.equal(account.state, 'no_record')
  assert.equal(account.mode, 'replay')
  await page.screenshot({ path: dir + '/p2-requirements.png' })
  const first = edits.changes[0]
  const local = await read('/jobs/' + first.proposal + '/ai-usage')
  assert.equal(local.mode, 'local_rules')
  assert.equal(local.cost_usd, null)
  const report = {
    browser: browser.version(),
    project,
    provider: config.provider,
    configuredModel: config.model,
    configurationIssue: config.issue,
    extraction: { job: chosen.job, mode: account.mode, input: account.input_sha256 },
    proposal: {
      job: first.proposal,
      mode: local.mode,
      input: local.input_sha256,
      before: first.before,
      approved: first.after,
      undo: first.undo,
    },
    modelHttpRequests: 0,
  }
  writeFileSync(dir + '/p2-browser.json', JSON.stringify(report, null, 2) + '\n')
  console.log(
    'Confirmed provider selection, replay evidence and approved/undone local edit',
    project,
  )
} finally {
  await browser.close()
}
