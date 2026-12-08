import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { writeFile } from 'node:fs/promises'
import { join } from 'node:path'

async function json(response, status = 200) {
  assert.equal(response.status(), status, (await response.text()).slice(0, 350))
  return response.json()
}

export async function compareAlternatives({
  context,
  project,
  branch,
  scene,
  impact,
  output,
}) {
  // Keep the E06 proposal and its exact preview open in the first tab.
  const panelPage = await context.newPage()
  const api = '/api/v1/projects/' + project
  const get = async (path) => json(await context.request.get(api + path))
  const pins = impact.pins
  assert.equal(scene.scene_revision_id, pins.base_scene_revision_id)
  const candidate = await get('/scenes/' + pins.candidate_scene_revision_id)
  const prop = 'root_collar_diameter_m'
  const diameter = (tree) =>
    tree.properties.find((item) => item.key === prop)?.value
  const changed = candidate.entities.find((e) => {
    const before = scene.entities.find((v) => v.entity_id === e.entity_id)
    return before && e.kind === 'tree' && diameter(before) !== diameter(e)
  })
  assert.ok(changed)
  try {
    await panelPage.goto(
      '/?' +
        new URLSearchParams({
          project,
          branch: branch.branch_id,
          entity: changed.entity_id,
        }),
    )
    await panelPage
      .getByRole('button', { name: '대안 생성·비교', exact: true })
      .click()
    const panel = panelPage.getByTestId('generation-panel')
    await panel
      .getByRole('button', { name: '선택 객체 주변', exact: true })
      .click()
    await panel
      .getByText('개별 규격 후보와 비용·공정 근거 연결', { exact: true })
      .click()
    await panel
      .getByRole('combobox', { name: '변경 속성', exact: true })
      .selectOption(prop)
    await panel
      .getByLabel('후보값 (m)', { exact: true })
      .fill(String(diameter(changed)))
    await panel.getByRole('button', { name: '규격 후보 추가' }).click()
    const started = panelPage.waitForResponse(
      (r) =>
        r.request().method() === 'POST' && r.url().endsWith('/generations'),
    )
    await panel.getByRole('button', { name: '공간 대안 생성' }).click()
    const job = await json(await started, 202)
    await panel
      .locator(
        '[data-run="' +
          job.job_id +
          '"]:is([data-status="succeeded"],[data-status="failed"],[data-status="cancelled"])',
      )
      .waitFor({ timeout: 150000 })
    const run = await get('/generations/' + job.job_id)
    assert.equal(run.status, 'succeeded', run.warnings.join(' / '))
    assert.ok(run.alternatives.length >= 2, run.warnings.join(' / '))
    assert.equal(run.fingerprint.execution_mode, 'local_rules')
    assert.equal(
      run.pins.base_context.review_context_id,
      pins.base_review_context_id,
    )
    assert.equal(run.pins.business_manifest_id, pins.source_manifest_version_id)
    for (const key of [
      'base_scene_sha256',
      'basis_sha256',
      'graph_sha256',
      'impact_basis_version_id',
    ]) {
      assert.ok(run.pins[key])
      assert.equal(run.pins[key], pins[key])
    }
    const alternatives = []
    for (const alt of run.alternatives) {
      await panel
        .locator('button[data-alternative="' + alt.alternative_id + '"]')
        .click()
      for (const view of ['plan', 'model']) {
        await panelPage
          .locator(
            '[data-testid="' +
              view +
              '"][data-scene-revision-id="' +
              alt.preview.candidate_scene_revision_id +
              '"] canvas',
          )
          .first()
          .waitFor()
      }
      alternatives.push({
        id: alt.alternative_id,
        revision: alt.preview.candidate_scene_revision_id,
        constraint: alt.constraint_status,
        commands: alt.commands,
        changed: alt.preview.changed_entity_ids,
      })
    }
    await panel.getByTestId('alternative-comparison').waitFor()
    await panel.getByText('비교 가중치와 정규화 기준', { exact: true }).click()
    const recalculated = panelPage.waitForResponse(
      (r) =>
        r.request().method() === 'POST' && r.url().endsWith('/comparisons'),
    )
    await panel
      .getByRole('button', { name: '같은 후보 다시 평가', exact: true })
      .click()
    const comparison = await json(await recalculated, 201)
    assert.deepEqual(
      comparison.scores.map((s) => s.alternative_id).sort(),
      alternatives.map((a) => a.id).sort(),
    )
    if (output)
      await panel
        .getByTestId('alternative-comparison')
        .screenshot({ path: join(output, 'at48-a-comparison.png') })
    assert.deepEqual(await get('/branches/' + branch.branch_id), branch)
    return {
      generation: job.job_id,
      comparison: comparison.comparison_id,
      alternatives,
      mode: run.fingerprint.execution_mode,
      base_revision: scene.scene_revision_id,
      business_manifest: run.pins.business_manifest_id,
      base_scene_sha256: run.pins.base_scene_sha256,
      scores: comparison.scores,
    }
  } finally {
    await panelPage.close()
  }
}

export async function exportReport({
  page,
  context,
  project,
  branch,
  impact,
  output,
}) {
  const api = '/api/v1/projects/' + project
  const bid = branch.branch_id,
    cid = branch.active_review_context_id
  assert.equal(cid, impact.pins.candidate_review_context_id)
  const url = new URLSearchParams({
    project,
    branch: bid,
    context: cid,
    view: 'meeting',
  })
  const read = async (path) => json(await context.request.get(api + path))
  const briefing = () =>
    read(
      '/briefing?' +
        new URLSearchParams({ branch_id: bid, review_context_id: cid }),
    )
  let { snapshot } = await briefing()
  if (!snapshot.request.check_run_ids.length) {
    const result = await json(
      await context.request.post(api + '/checks', {
        headers: { 'Idempotency-Key': randomUUID() },
        data: { branch_id: bid, review_context_id: cid },
      }),
      202,
    )
    const deadline = Date.now() + 100000
    let checked
    do {
      checked = await read('/jobs/' + result.job_id)
      if (!['queued', 'running'].includes(checked.status)) break
      await new Promise((resolve) => setTimeout(resolve, 500))
    } while (Date.now() < deadline)
    assert.equal(checked.status, 'succeeded', checked.error_code)
    snapshot = (await briefing()).snapshot
  }
  assert.ok(snapshot.request.check_run_ids.length)
  assert.ok(snapshot.available.impact_run_ids.includes(impact.run_id))
  assert.ok(snapshot.available.receipt_ids.length)
  await page.goto('/?' + url)
  await page
    .getByLabel('제품 내 검토 결정')
    .selectOption('approved_with_conditions')
  await page
    .getByLabel('검토 또는 결정 사유')
    .fill(
      '합성 시연에서 개정 규격과 발주 불일치를 확인했습니다. 미확인 현장 조건과 합성 단가·일정은 현장 자료로 재검토해야 합니다.',
    )
  for (const label of await page
    .getByRole('checkbox', { name: /^(위반|미확인) · / })
    .all())
    await label.check()
  await page.getByRole('button', { name: '결정 기록', exact: true }).click()
  const saved = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/approvals'),
  )
  await page.getByRole('button', { name: '이 판본에 결정 확정' }).click()
  const approval = await json(await saved, 201)
  assert.equal(approval.review_context_id, cid)
  await page.getByRole('link', { name: '이 판본 출력' }).click()
  const form = page.locator('#exports')
  await form.getByLabel('보고서 유형').selectOption('impact')
  await form.getByLabel('파일 형식').selectOption('pdf')
  await form.getByText('포함할 기록·레이어·항목 선택', { exact: true }).click()
  for (const id of [
    impact.run_id,
    approval.approval_id,
    ...snapshot.available.receipt_ids,
  ]) {
    await form.getByRole('checkbox', { name: id, exact: true }).check()
  }
  const enqueued = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url().endsWith('/exports'),
  )
  await form.getByRole('button', { name: '고정 판본 출력 요청' }).click()
  const exportJob = await json(await enqueued, 202)
  const row = form.locator('article').filter({ hasText: exportJob.job_id })
  const button = row.getByRole('button', { name: 'PDF 다운로드', exact: true })
  await button.waitFor({ timeout: 120000 })
  const artifact = await read('/artifacts/' + exportJob.job_id)
  assert.equal(artifact.scene_revision_id, branch.head_revision_id)
  assert.equal(artifact.review_context_id, cid)
  assert.equal(
    artifact.input_manifest.impact_basis_version_id,
    impact.pins.impact_basis_version_id,
  )
  const selection = artifact.input_manifest.selection
  assert.ok(
    selection.impact_run_ids.includes(impact.run_id) &&
      selection.approval_ids.includes(approval.approval_id),
  )
  assert.deepEqual(
    selection.receipt_ids.toSorted(),
    snapshot.available.receipt_ids.toSorted(),
  )
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    button.click(),
  ])
  const stream = await download.createReadStream(),
    chunks = []
  for await (const chunk of stream) chunks.push(chunk)
  const bytes = Buffer.concat(chunks)
  assert.equal(bytes.subarray(0, 5).toString(), '%PDF-')
  assert.equal(bytes.length, artifact.byte_length)
  const sha = createHash('sha256').update(bytes).digest('hex')
  assert.equal(sha, artifact.sha256)
  await writeFile(join(output, 'at48-a-impact.pdf'), bytes)
  await row.getByText('파일 무결성과 포함 범위', { exact: true }).click()
  assert.ok((await row.innerText()).includes(sha))
  await page.screenshot({ path: join(output, 'at48-a-export.png') })
  return {
    artifact_id: artifact.artifact_id,
    sha256: sha,
    bytes: bytes.length,
    selection,
    approval: approval.approval_id,
    branch: bid,
    review_context: cid,
    scene: artifact.scene_revision_id,
    checks: snapshot.request.check_run_ids,
  }
}
