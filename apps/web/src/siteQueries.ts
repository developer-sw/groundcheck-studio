import { queryOptions, useQuery, type QueryClient } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read } from './api'
import type { Site } from './siteModel'

export const roles = ['green', 'primary', 'planting', 'facility'] as const
export type Binding = Domain['SiteBinding']
export type Connection = Domain['SiteConnection']

export const sourceField = (v: Binding) => roles.map((k) => v[k]).join(',')

export function parseBinding(text: string | null): Binding | undefined {
  const ids = text?.split(',')
  if (
    ids?.length !== roles.length ||
    !ids.every((s) => /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$/.test(s))
  )
    return
  return Object.fromEntries(roles.map((r, i) => [r, ids[i]])) as Binding
}

export function connectionQuery(
  project: string,
  revision: string,
  branchId?: string,
  contextId?: string,
) {
  return queryOptions({
    queryKey: ['site-connection', project, revision, branchId, contextId],
    retry: false,
    staleTime: 60000,
    refetchOnWindowFocus: 'always',
    gcTime: 60000,
    queryFn: async ({ signal }) => {
      const result = read(
        await api.GET(
          '/projects/{project_id}/scenes/{revision_id}/landscape-binding',
          {
            params: {
              path: { project_id: project, revision_id: revision },
              query: { branch_id: branchId, review_context_id: contextId },
            },
            signal,
          },
        ),
      )
      if (
        result.project_id !== project ||
        result.scene_revision_id !== revision ||
        (branchId && result.branch_id !== branchId) ||
        (contextId && result.review_context_id !== contextId)
      )
        throw new Error('응답의 조경 검토 판본이 다릅니다. 다시 열어 주세요.')
      return result
    },
  })
}

export function useSiteConnection(
  project: string,
  revision: string,
  branchId?: string,
  contextId?: string,
  enabled = true,
) {
  const query = useQuery({
    ...connectionQuery(project, revision, branchId, contextId),
    enabled,
  })
  const connection = !query.isError && enabled ? query.data : undefined
  const saved = connection?.status === 'linked' ? connection.binding : undefined
  const params = new URLSearchParams(location.search)
  const explicit = params.get('site')
  const link = parseBinding(explicit)
  const conflict =
    !!connection &&
    explicit !== null &&
    (!saved ||
      explicit !== sourceField(saved) ||
      params.getAll('site').length !== 1)
  return {
    query,
    connection,
    saved,
    conflict,
    link,
    binding: conflict ? undefined : saved,
  }
}

export function siteQuery(
  project: string,
  revision: string,
  binding?: Binding,
  branchId?: string,
  contextId?: string,
  proof?: string,
  comparison = false,
) {
  return queryOptions({
    queryKey: [
      'site',
      project,
      revision,
      binding,
      branchId,
      contextId,
      proof,
      comparison,
      'site_ink/2',
      'plan_annex/10',
    ],
    enabled: !!binding,
    retry: false,
    staleTime: 60000,
    refetchOnWindowFocus: 'always',
    gcTime: 60000,
    queryFn: async ({ signal }) => {
      const data = read(
        await api.GET('/projects/{project_id}/scenes/{revision_id}/landscape', {
          params: {
            path: { project_id: project, revision_id: revision },
            query: {
              ...binding!,
              branch_id: branchId,
              review_context_id: contextId,
              comparison,
            },
          },
          signal,
        }),
      )
      if (
        data.layers.annex?.edition !== 'plan_annex/10' ||
        data.layers.annex?.street?.edition !== 'street/1' ||
        data.layers.annex?.routes?.edition !== 'routes/1' ||
        data.layers.annex?.surfaces?.edition !== 'surfaces/2' ||
        data.layers.annex?.equipment?.edition !== 'equipment/2' ||
        data.scene_revision_id !== revision ||
        (branchId && data.branch_id !== branchId) ||
        (contextId && data.review_context_id !== contextId) ||
        data.binding_sha256 !== proof ||
        data.comparison_only !== comparison ||
        !roles.every(
          (role, index) =>
            data.drawings[index + 1]?.role === role &&
            data.drawings[index + 1].source_version_id === binding![role],
        )
      )
        throw new Error(
          '확인한 원본과 표시 판본이 다릅니다. 연결을 다시 확인하세요.',
        )
      return data
    },
  })
}

export function facadeQuery(project: string, revision: string) {
  return queryOptions({
    queryKey: ['facades', project, revision],
    retry: false,
    staleTime: Infinity,
    gcTime: 90_000,
    queryFn: async ({ signal }) =>
      read(
        await api.GET('/projects/{project_id}/scenes/{revision_id}/facades', {
          params: { path: { project_id: project, revision_id: revision } },
          signal,
        }),
      ),
  })
}

export function siteBinding(site: Site): Binding | undefined {
  const binding = {} as Binding
  for (const role of roles) {
    const source = site.drawings.find((d) => d.role === role)
    if (!source) return
    binding[role] = source.source_version_id
  }
  return binding
}

/** Only prime the receipt's own branch and revision.
 *  Never copy the old layers to the new key, even on a failed prefetch. */
export async function primeSite(
  client: QueryClient,
  project: string,
  previous: Site,
  revision: string,
  branchId: string,
  contextId: string,
) {
  const primeLayers = async () => {
    const options = connectionQuery(project, revision, branchId, contextId)
    await client.prefetchQuery(options)
    const result = client.getQueryData(options.queryKey)
    if (result?.status === 'linked' && result.binding)
      await client.prefetchQuery(
        siteQuery(
          project,
          revision,
          result.binding,
          branchId,
          contextId,
          result.proof_sha256,
        ),
      )
  }
  const hasFacades = client.getQueryData(
    facadeQuery(project, previous.scene_revision_id).queryKey,
  )
  await Promise.all([
    primeLayers(),
    hasFacades && client.prefetchQuery(facadeQuery(project, revision)),
  ])
}
