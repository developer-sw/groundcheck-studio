import assert from 'node:assert/strict'

export async function checkEconomicForm(page, templateInput) {
  const [line, ...otherOrders] = templateInput.cost_lines.filter(
    (item) => item.category === 'wrong_order',
  )
  assert.ok(line)
  assert.equal(otherOrders.length, 0)
  const summary = page.getByText('경제 입력 등록', { exact: true })
  const editor = page.locator('details').filter({ has: summary })
  const field = (label) => editor.getByLabel(label, { exact: true })
  const dropdown = (label) =>
    editor.getByRole('combobox', { name: new RegExp('^' + label) })
  await summary.click()
  await dropdown('비용 구분').selectOption(line.category)
  await field('원장 행 ID').fill(line.line_id)
  await field('중복 방지 항목 키').fill(line.inclusion_key)
  await field('비교할 작업 범위').fill(line.scope)
  await field('단가 포함 범위').fill(line.included_scope)
  await field('수량').fill(line.quantity)
  await dropdown('산출·단가 단위').selectOption(line.unit)
  await field('단가').fill(line.unit_price)
  await field('통화').fill(line.currency)
  await field('단가 기준일').fill(line.as_of)
  await dropdown('값의 출처').selectOption(line.state)
  await dropdown('검수된 단가 출처').selectOption(line.provenance_id)
  await editor.getByRole('button', { name: '비용 행 추가' }).click()
  assert.equal(await field('경제 입력 범위').inputValue(), line.scope)
  const missing = '합성 발주 행의 작업별 공정표 미제공'
  await field('비용 산정 정책').fill(templateInput.cost_policy)
  await field('공정 미확인 사유').fill(missing)
  const [response] = await Promise.all([
    page.waitForResponse(
      (r) => r.request().method() === 'POST' && r.url().endsWith('/economic-inputs'),
    ),
    editor.getByRole('button', { name: '입력 버전 저장' }).click(),
  ])
  assert.equal(response.status(), 201, (await response.text()).slice(0, 400))
  const { input_version_id: id } = await response.json()
  assert.ok(id)
  assert.notEqual(id, templateInput.input_version_id)
  await editor.getByText('저장한 경제 입력 · ' + id, { exact: true }).waitFor()
  const readback = await page.request.get(
    response.url() + '/' + encodeURIComponent(id),
  )
  assert.equal(readback.status(), 200)
  const stored = await readback.json()
  assert.equal(stored.input_version_id, id)
  assert.equal(stored.project_id, templateInput.project_id)
  assert.equal(
    stored.source_manifest_version_id,
    templateInput.source_manifest_version_id,
  )
  assert.equal(stored.cost_policy, templateInput.cost_policy)
  assert.equal(stored.scope, line.scope)
  assert.deepEqual(stored.cost_lines, [line])
  assert.deepEqual(stored.schedule, {
    state: 'unknown',
    tasks: [],
    missing_inputs: [missing],
  })
  await summary.click()
  return id
}
