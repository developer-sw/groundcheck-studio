import { createStudioClient, type Domain } from '@groundcheck/contracts'
import type { XY } from './model'

const api = createStudioClient({ baseUrl: '/api/v1' })
const projectPath = { project_id: 'project_demo' }
const branchPath = { ...projectPath, branch_id: 'branch_main' }

function read<T>({
  data,
  error,
  response,
}: {
  data?: T
  error?: Domain['Error']
  response: Response
}): T {
  if (data !== undefined && response.ok) return data
  const explanations: Record<string, string> = {
    ETAG_MISMATCH: '다른 편집자가 먼저 저장했습니다.',
    CONTEXT_CONFLICT: '편집 기준 버전이 변경되었습니다.',
    LOCKED_ENTITY: '잠긴 객체입니다.',
    INVALID_GEOMETRY: '이 위치로 이동할 수 없습니다.',
  }
  throw new Error(
    error
      ? [explanations[error.code] || error.message, error.code].join(' · ')
      : `서버 응답 ${response.status}`,
  )
}

export async function loadStudio() {
  const [projectResponse, branchResponse] = await Promise.all([
    api.GET('/projects/{project_id}', { params: { path: projectPath } }),
    api.GET('/projects/{project_id}/branches/{branch_id}', {
      params: { path: branchPath },
    }),
  ])
  const project = read(projectResponse),
    branch = read(branchResponse)
  const etag = branchResponse.response.headers.get('etag')
  if (!etag) throw new Error('서버에서 편집 기준 ETag를 받지 못했습니다.')
  const context = read(
    await api.GET('/projects/{project_id}/contexts/{review_context_id}', {
      params: {
        path: {
          ...projectPath,
          review_context_id: branch.active_review_context_id,
        },
      },
    }),
  )
  const scene = read(
    await api.GET('/projects/{project_id}/scenes/{scene_revision_id}', {
      params: {
        path: { ...projectPath, scene_revision_id: context.scene_revision_id },
      },
    }),
  )
  return { project, branch, etag, scene, context }
}
export type Studio = Awaited<ReturnType<typeof loadStudio>>

export async function translate(
  snapshot: Studio,
  entity_id: string,
  [dx, dy]: XY,
) {
  const change_set_id = crypto.randomUUID()
  const path = { ...projectPath, change_set_id }
  const key = (action: string) => ({
    'Idempotency-Key': `${change_set_id}:${action}`,
  })
  const change: Domain['ChangeSet'] = {
    change_set_id,
    ...branchPath,
    base_scene_revision_id: snapshot.scene.scene_revision_id,
    base_review_context_id: snapshot.context.review_context_id,
    origin: 'manual',
    reason: '2D 평면도에서 객체 이동',
    commands: [
      {
        type: 'translate_entity',
        entity_id,
        delta_m: [dx, dy, 0],
        requirement_ids: [],
      },
    ],
    evidence_ids: [],
  }
  read(
    await api.POST('/projects/{project_id}/change-sets', {
      params: { path: projectPath, header: key('create') },
      body: change,
    }),
  )
  const preview = read(
    await api.POST(
      '/projects/{project_id}/change-sets/{change_set_id}/preview',
      {
        params: { path, header: key('preview') },
      },
    ),
  )
  if (preview.blocking_errors.length)
    throw new Error(preview.blocking_errors.join(' · '))
  const apply = () =>
    api.POST(
      '/projects/{project_id}/branches/{branch_id}/change-sets/{change_set_id}/apply',
      {
        params: {
          path: { ...path, ...branchPath },
          header: { ...key('apply'), 'If-Match': snapshot.etag },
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
  // A lost response may follow a committed transaction. Retry the exact application once.
  const response = await apply().catch((e) => {
    if (e instanceof TypeError) return apply()
    throw e
  })
  return read(response)
}
