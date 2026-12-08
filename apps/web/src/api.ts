import { createStudioClient, type Domain } from '@groundcheck/contracts'
import { studioFetch } from './auth'

export const api = createStudioClient({
  baseUrl: '/api/v1',
  fetch: studioFetch,
})
export const uniqueHeader = () => ({ 'Idempotency-Key': crypto.randomUUID() })
export class StudioError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message)
  }
}
export function read<T>({
  data,
  error,
  response,
}: {
  data?: T
  error?: Domain['Error']
  response: Response
}): T {
  if (data !== undefined && response.ok) return data
  const messages: Record<string, string> = {
    ETAG_MISMATCH: '다른 편집자가 먼저 저장했습니다.',
    CONTEXT_CONFLICT: '편집 기준 버전이 변경되었습니다.',
    LOCKED_ENTITY: '잠긴 객체입니다.',
    SOURCE_ELEMENT_EDIT_CONFLICT:
      '반입 후 개별 편집한 객체입니다. 원본과 현재 편집을 검토하세요.',
    SOURCE_ELEMENT_EXISTS:
      '이미 배치한 원본 요소입니다. 새로운 보정이 있는지 확인하세요.',
    INVALID_GEOMETRY: '유효한 공간 형상을 입력하세요.',
  }
  throw new StudioError(
    error
      ? [messages[error.code] ?? error.message, error.code].join(' · ')
      : `서버 응답 ${response.status}`,
    response.status,
  )
}

export const projectPage = async (cursor?: string) =>
  read(await api.GET('/projects', { params: { query: { cursor } } }))
export const createProject = async (body: Domain['CreateProject']) =>
  read(
    await api.POST('/projects', { params: { header: uniqueHeader() }, body }),
  )
export const updateProject = async (
  project_id: string,
  body: Domain['UpdateProject'],
) =>
  read(
    await api.PATCH('/projects/{project_id}', {
      params: { path: { project_id }, header: uniqueHeader() },
      body,
    }),
  )
export const memberPage = async (project_id: string, cursor?: string) =>
  read(
    await api.GET('/projects/{project_id}/members', {
      params: { path: { project_id }, query: { cursor } },
    }),
  )
export const setMember = async (
  project_id: string,
  user_id: string,
  role: Domain['Member']['role'],
) =>
  read(
    await api.PUT('/projects/{project_id}/members/{user_id}', {
      params: { path: { project_id, user_id }, header: uniqueHeader() },
      body: { role },
    }),
  )

export async function evidence(project_id: string, evidence_id: string) {
  const anchor = read(
    await api.GET('/projects/{project_id}/evidence/{evidence_id}', {
      params: { path: { project_id, evidence_id } },
    }),
  )
  const source = read(
    await api.GET('/projects/{project_id}/sources/{source_version_id}', {
      params: {
        path: { project_id, source_version_id: anchor.source_version_id },
      },
    }),
  )
  return { anchor, source }
}

export async function archivedScene(
  project_id: string,
  scene_revision_id: string,
) {
  const result = await api.GET(
    '/projects/{project_id}/scenes/{scene_revision_id}',
    {
      params: { path: { project_id, scene_revision_id } },
    },
  )
  return {
    scene: read(result),
    contextId: result.response.headers.get('X-Scene-Review-Context'),
    parentContextId: result.response.headers.get('X-Parent-Review-Context'),
  }
}

export async function loadStudio(
  project_id: string,
  branch_id = 'branch_main',
) {
  const path = { project_id },
    branchPath = { project_id, branch_id }
  const [pr, br, member] = await Promise.all([
    api.GET('/projects/{project_id}', { params: { path } }),
    api.GET('/projects/{project_id}/branches/{branch_id}', {
      params: { path: branchPath },
    }),
    api.GET('/projects/{project_id}/membership', { params: { path } }),
  ])
  const project = read(pr),
    branch = read(br),
    membership = read(member)
  const etag = br.response.headers.get('etag')
  if (!etag) throw Error('서버에서 편집 기준 ETag를 받지 못했습니다.')
  const context = read(
    await api.GET('/projects/{project_id}/contexts/{review_context_id}', {
      params: {
        path: { ...path, review_context_id: branch.active_review_context_id },
      },
    }),
  )
  const [archive, catalog, latest, sourceManifest] = await Promise.all([
    archivedScene(project_id, context.scene_revision_id),
    api
      .GET('/projects/{project_id}/catalogs/{catalog_version_id}', {
        params: {
          path: { ...path, catalog_version_id: context.catalog_version_id },
        },
      })
      .then(read),
    api
      .GET('/projects/{project_id}/branches/{branch_id}/receipts/latest', {
        params: { path: branchPath },
      })
      .then(read),
    api
      .GET(
        '/projects/{project_id}/source-manifests/{source_manifest_version_id}',
        {
          params: {
            path: {
              ...path,
              source_manifest_version_id: context.source_manifest_version_id,
            },
          },
        },
      )
      .then(read),
  ])
  return {
    project,
    branch,
    membership,
    etag,
    scene: archive.scene,
    parentContextId: archive.parentContextId,
    context,
    cadBundleIds: sourceManifest.cad_bundle_ids ?? [],
    catalog,
    latest: latest.receipt,
  }
}
export type Studio = Awaited<ReturnType<typeof loadStudio>>
export type Edit =
  | { commands: Domain['Command'][]; reason: string; selectId?: string }
  | { undo: string }

export async function prepareEdit(
  snapshot: Studio,
  edit: Edit,
  onPreview?: (preview: Domain['ChangePreview']) => void,
) {
  const { project_id, branch_id } = snapshot.branch
  const branchPath = { project_id, branch_id }
  const operation = crypto.randomUUID()
  const key = (step: string) => ({ 'Idempotency-Key': `${operation}:${step}` })
  const base_review_context_id = snapshot.context.review_context_id
  const change =
    'undo' in edit
      ? read(
          await api.POST(
            '/projects/{project_id}/branches/{branch_id}/undo-proposals',
            {
              params: { path: branchPath, header: key('undo') },
              body: { receipt_id: edit.undo, base_review_context_id },
            },
          ),
        )
      : read(
          await api.POST('/projects/{project_id}/change-sets', {
            params: { path: { project_id }, header: key('create') },
            body: {
              ...branchPath,
              change_set_id: operation,
              base_review_context_id,
              base_scene_revision_id: snapshot.scene.scene_revision_id,
              origin: 'manual',
              commands: edit.commands,
              reason: edit.reason,
              evidence_ids: [],
            },
          }),
        )
  const path = { project_id, change_set_id: change.change_set_id }
  const preview = read(
    await api.POST(
      '/projects/{project_id}/change-sets/{change_set_id}/preview',
      { params: { path, header: key('preview') } },
    ),
  )
  onPreview?.(preview)
  if (preview.blocking_errors.length)
    throw Error(preview.blocking_errors.join(' · '))
  const apply = () =>
    api.POST(
      '/projects/{project_id}/branches/{branch_id}/change-sets/{change_set_id}/apply',
      {
        params: {
          path: { ...path, branch_id },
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
  // Reuse the entire request, including its key, after an ambiguous network failure.
  return {
    preview,
    apply: async () =>
      read(
        await apply().catch((error) => {
          if (error instanceof TypeError) return apply()
          throw error
        }),
      ),
  }
}
