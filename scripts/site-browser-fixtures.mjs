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
      ...scope,
      binding_sha256: proof,
      comparison_only: comparison,
    },
  }
}
