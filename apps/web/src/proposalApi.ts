import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader, type Studio } from './api'

export type Proposal = Domain['Proposal']
export type Mode = NonNullable<Domain['CreateProposal']['mode']>
export type Scene = Domain['SceneRevision']
export type CandidateView = {
  scene: Scene
  contextId: string
  baselineId: string
}
export type Preview = Domain['ChangePreview']

export function startProposal(
  project_id: string,
  body: Domain['CreateProposal'],
) {
  return api
    .POST('/projects/{project_id}/proposals', {
      params: { path: { project_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
}

export function getProposal(project_id: string, proposal_id: string) {
  return api
    .GET('/projects/{project_id}/proposals/{proposal_id}', {
      params: { path: { project_id, proposal_id } },
    })
    .then(read)
}

export function reviseProposal(
  project_id: string,
  proposal_id: string,
  body: Domain['ReviseProposal'],
) {
  return api
    .POST('/projects/{project_id}/proposals/{proposal_id}/revisions', {
      params: { path: { project_id, proposal_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
}

export async function loadPreview(
  project_id: string,
  change_set_id: string,
  signal: AbortSignal,
) {
  const preview = read(
    await api.POST(
      '/projects/{project_id}/change-sets/{change_set_id}/preview',
      {
        params: { path: { project_id, change_set_id }, header: uniqueHeader() },
        signal,
      },
    ),
  )
  const scene = read(
    await api.GET('/projects/{project_id}/scenes/{scene_revision_id}', {
      params: {
        path: {
          project_id,
          scene_revision_id: preview.candidate_scene_revision_id,
        },
      },
      signal,
    }),
  )
  return { preview, scene }
}

export async function approvePreview(
  snapshot: Studio,
  preview: Preview,
  key: string,
) {
  const { project_id, branch_id } = snapshot.branch
  const apply = () =>
    api.POST(
      '/projects/{project_id}/branches/{branch_id}/change-sets/{change_set_id}/apply',
      {
        params: {
          path: { project_id, branch_id, change_set_id: preview.change_set_id },
          header: { 'Idempotency-Key': key, 'If-Match': snapshot.etag },
        },
        body: {
          preview_id: preview.preview_id,
          payload_sha256: preview.payload_sha256,
          candidate_sha256: preview.candidate_sha256,
          base_review_context_id: preview.base_review_context_id,
          acknowledged_finding_ids: [],
        },
      },
    )
  return read(
    await apply().catch((error) => {
      if (error instanceof TypeError) return apply()
      throw error
    }),
  )
}
