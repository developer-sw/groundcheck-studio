import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

// Uses the hash-pinned synthetic PDF installed by the landscape pack. No provider call.
export async function reviewLandscapeRequirements({
  page,
  context,
  project,
  pack,
}) {
  const base = '/api/v1/projects/' + project
  async function request(method, path, body, extra = {}) {
    const response = await context.request.fetch(base + path, {
      method,
      headers: { 'Idempotency-Key': randomUUID(), ...extra },
      data: body,
    })
    assert.ok(response.ok(), path + ' ' + (await response.text()).slice(0, 300))
    return response.json()
  }
  const branch = await request('GET', '/branches/branch_main')
  const cid = branch.active_review_context_id
  const source = pack.files.find((f) => f.name === 'requirements-approved.pdf')
  const extraction = await request('POST', '/requirement-extractions', {
    mode: 'replay',
    base_review_context_id: cid,
    source_version_ids: [source.source_version_id],
    instructions:
      '합성 A 구역 수목의 근원직경과 지주대 승인 높이를 원문과 대조한다.',
  })
  const deadline = Date.now() + 100000
  let state
  do {
    state = await request('GET', '/jobs/' + extraction.job_id)
    if (!['queued', 'running'].includes(state.status)) break
    await new Promise((resolve) => setTimeout(resolve, 500))
  } while (Date.now() < deadline)
  assert.equal(state.status, 'succeeded', state.error_code)
  const run = await request(
    'GET',
    '/requirement-extractions/' + extraction.job_id,
  )
  assert.equal(run.fingerprint.execution_mode, 'replay')
  const decisions = [],
    anchors = []
  for (const id of run.requirement_candidate_ids) {
    const c = await request('GET', '/requirement-candidates/' + id)
    const req = c.requirement
    const evidence = await request('GET', '/evidence/' + c.evidence_ids[0])
    assert.equal(evidence.source_version_id, source.source_version_id)
    assert.equal(evidence.page, 1)
    assert.equal(evidence.quote, req.text)
    const value = req.values[0]
    const prior = {
      root_collar_diameter_m: ['criterion-collar', 0.08],
      height_m: ['criterion-support', 1.2],
    }[value.key]
    if (prior) {
      assert.equal(value.unit, 'm')
      assert.equal(value.value, prior[1])
      const objectId = evidence.quote.split(' ')[0]
      const design = await request('GET', '/scenes/' + branch.head_revision_id)
      assert.ok(design.entities.some((e) => e.entity_id === objectId))
      req.scope_entity_ids = [objectId]
      req.supersedes_requirement_id = prior[0]
    }
    const decision = await request(
      'PUT',
      '/requirement-candidates/' + id + '/review',
      {
        base_review_context_id: cid,
        action: prior ? 'approve' : 'defer',
        requirement: req,
        note: prior
          ? '개발 자동 검수. 1쪽의 승인 문장·단위·객체와 기존 조건을 대조함.'
          : '흉고직경과 대상이 미확인되어 보류함.',
        previous_review_id: null,
      },
    )
    if (prior) decisions.push(decision)
    anchors.push({
      id: evidence.evidence_id,
      page: evidence.page,
      locator: evidence.locator,
      decision: decision.action,
    })
  }
  assert.equal(decisions.length, 2)
  const result = await request(
    'POST',
    '/requirement-sets',
    {
      base_review_context_id: cid,
      items: decisions.map((d) => d.requirement),
      review_ids: decisions.map((d) => d.review_id),
      reason: '고정 합성 승인안에 대한 개발 자동 원문 대조',
    },
    { 'If-Match': '"' + branch.branch_version + '"' },
  )
  const current = await request('GET', '/branches/branch_main')
  assert.equal(current.head_revision_id, branch.head_revision_id)
  const reviewed = await renewLandscapeBasis(request, current, decisions, pack)
  return {
    source_id: source.source_version_id,
    source_sha256: source.sha256,
    run: extraction.job_id,
    mode: 'fixture_replay',
    reviewer: 'developer_automation',
    anchors,
    published: result,
    ...reviewed,
  }
}

// Re-review the relationship and landscape records against the superseding confirmed
// requirements. Both the previous graph and the original extracted business inputs stay readable.
async function renewLandscapeBasis(request, branch, decisions, pack) {
  const cid = branch.active_review_context_id
  const replacements = new Map(
    decisions.map(({ requirement }) => [
      requirement.supersedes_requirement_id,
      requirement.requirement_id,
    ]),
  )
  const old = await request(
    'GET',
    '/impact-bases/' + pack.impact_basis_version_id,
  )
  const original = await request(
    'GET',
    '/dependency-graphs/' + old.graph_version_id,
  )
  const reviewed = await request(
    'GET',
    '/dependency-graphs/' + original.parent_graph_version_id,
  )
  const ctx = await request('GET', '/contexts/' + cid)
  const requirements = await request(
    'GET',
    '/requirement-sets/' + ctx.requirement_set_version_id,
  )
  const accepted = new Set(
    requirements.requirements
      .filter((r) => r.status === 'accepted')
      .map((r) => r.requirement_id),
  )
  const retainedIds = []
  for (const id of pack.record_ids) {
    const r = await request('GET', '/landscape-records/' + id)
    const attributes = { ...r.attributes }
    if (attributes.criterion_requirement_id) {
      attributes.criterion_requirement_id =
        replacements.get(attributes.criterion_requirement_id) ??
        attributes.criterion_requirement_id
      assert.ok(accepted.has(attributes.criterion_requirement_id))
    }
    const next = await request('POST', '/landscape-records', {
      record_id: randomUUID(),
      review_context_id: cid,
      target: r.target,
      attributes,
      provenance_ids: r.provenance_ids,
    })
    retainedIds.push(next.record_id)
  }
  const edges = reviewed.edges.map((edge) => {
    const { review_status, reviewer, reviewed_at, ...input } = edge
    input.requirement_ids = input.requirement_ids.map(
      (id) => replacements.get(id) ?? id,
    )
    assert.ok(input.requirement_ids.every((id) => accepted.has(id)))
    return input
  })
  const draft = await request('POST', '/dependency-graphs', {
    graph_version_id: randomUUID(),
    review_context_id: cid,
    source_manifest_version_id: old.source_manifest_version_id,
    edges,
  })
  const graphReview = await request(
    'POST',
    '/dependency-graphs/' + draft.graph_version_id + '/reviews',
    {
      graph_version_id: randomUUID(),
      decisions: reviewed.edges
        .filter((e) => e.review_status === 'verified')
        .map((e) => ({ edge_id: e.edge_id, review_status: 'verified' })),
    },
  )
  const graph = await request(
    'POST',
    '/dependency-graphs/' + graphReview.graph_version_id + '/publish',
    { graph_version_id: randomUUID() },
  )
  assert.deepEqual(
    graph.edges.map((e) => e.edge_id).sort(),
    original.edges.map((e) => e.edge_id).sort(),
  )
  const basis = await request('POST', '/impact-bases', {
    impact_basis_version_id: randomUUID(),
    graph_version_id: graph.graph_version_id,
    input_version_id: old.input_version_id,
    source_manifest_version_id: old.source_manifest_version_id,
    scope: old.scope,
    assumptions: old.assumptions,
  })
  assert.equal(old.input_sha256, basis.input_sha256)
  assert.equal(old.manifest_sha256, basis.manifest_sha256)
  const activated = await request(
    'PUT',
    '/branches/' + branch.branch_id + '/impact-basis',
    { impact_basis_version_id: basis.impact_basis_version_id },
    { 'If-Match': '"' + branch.branch_version + '"' },
  )
  assert.equal(activated.previous_basis_version_id, old.impact_basis_version_id)
  assert.deepEqual(
    await request('GET', '/dependency-graphs/' + old.graph_version_id),
    original,
  )
  return {
    basisId: basis.impact_basis_version_id,
    graph: graph.graph_version_id,
    priorBasis: old.impact_basis_version_id,
    sourceManifest: basis.source_manifest_version_id,
    reviewedMaterialIds: retainedIds,
    basisActivation: activated.receipt_id,
  }
}
