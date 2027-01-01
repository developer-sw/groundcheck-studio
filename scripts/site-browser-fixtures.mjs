// Synthetic transport only. Integration tests obtain both responses from
// the server. Keep the port guard for tests that can create a QA project.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'

export function isolatedStudio(url) {
  assert.ok(
    ['http://127.0.0.1:28106', 'http://127.0.0.1:33606'].includes(url),
    'Use a dedicated synthetic QA instance.',
  )
}

// The production reader returns versioned plans even for drawings without
// registered facility ink. These mock transport digests never authorize a
// binding or a file. Real parser signatures are exercised by the API tests.
function emptyPlans() {
  const plan = (edition, body) => ({
    edition,
    ...body,
    content_sha256: createHash('sha256')
      .update(JSON.stringify({ edition, ...body }))
      .digest('hex'),
  })
  return {
    edition: 'plan_annex/10',
    frames: [],
    items: [],
    warnings: [],
    equipment: {
      edition: 'equipment/2',
      definitions: [],
      units: [],
      warnings: [],
    },
    street: plan('street/1', {
      features: [],
      sources: [],
      books: [],
      warnings: [],
    }),
    surfaces: plan('surfaces/2', {
      sagitta_m: 0.000025,
      faces: [],
      held: [],
      fixture_paths: [],
      paper_hatches: [],
    }),
    routes: plan('routes/1', {
      sagitta_m: 0.000025,
      paths: [],
      closures: [],
      aliases: [],
      held: [],
    }),
  }
}

export function siteResponses(project, context, data, comparison = false) {
  const scope = {
    branch_id: 'branch_main',
    scene_revision_id: data.scene_revision_id,
    review_context_id: context,
  }
  const binding = Object.fromEntries(
    data.drawings.slice(1).map((file) => [file.role, file.source_version_id]),
  )
  const proof = createHash('sha256')
    .update(JSON.stringify([project, scope, data.drawings, data.matrix]))
    .digest('hex')
  return {
    connection: {
      ...scope,
      project_id: project,
      status: comparison ? 'candidate' : 'linked',
      code: comparison ? 'SITE_VERIFIED' : 'SITE_LINKED',
      message: '합성 도면 대조',
      binding,
      drawings: data.drawings,
      calibration_id: data.calibration_id,
      matrix: data.matrix,
      proof_sha256: proof,
    },
    layers: {
      ...data,
      layers: { annex: emptyPlans(), ...data.layers },
      ...scope,
      binding_sha256: proof,
      comparison_only: comparison,
    },
  }
}

// These drawings exercise landscape or sun interactions. They contain no
// adjacent building details. Only answer the request for the pinned basis.
export function emptyBuildingDetails(url, link) {
  assert.equal(link.status, 'linked')
  const {
    project_id,
    branch_id,
    scene_revision_id,
    review_context_id,
    calibration_id,
    matrix,
  } = link
  assert.equal(
    url.pathname,
    '/api/v1/projects/' +
      project_id +
      '/scenes/' +
      scene_revision_id +
      '/building-details',
  )
  assert.equal([...url.searchParams].length, 3)
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    branch_id,
    review_context_id,
    binding_sha256: link.proof_sha256,
  })
  return {
    project_id,
    branch_id,
    scene_revision_id,
    review_context_id,
    calibration_id,
    matrix,
    binding_sha256: link.proof_sha256,
    edition: 'cad-exterior-plan-v3',
    drawings: link.drawings.slice(0, 2),
    originals: [[], []],
    paths: [],
    tiles: [],
    notes: [],
    profiles: [],
    matches: [],
    xrefs: [],
    warnings: [],
  }
}
