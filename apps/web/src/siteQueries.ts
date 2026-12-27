import { queryOptions, type QueryClient } from '@tanstack/react-query'
import { api, read } from './api'
import type { Site } from './siteModel'

export const roles = ['green', 'primary', 'planting', 'facility'] as const
export type Binding = Record<(typeof roles)[number], string>

export function siteQuery(
  project: string,
  revision: string,
  binding?: Binding,
) {
  return queryOptions({
    queryKey: ['site', project, revision, binding],
    enabled: !!binding,
    retry: false,
    staleTime: 60000,
    refetchOnWindowFocus: 'always',
    gcTime: 60000,
    queryFn: ({ signal }) =>
      api
        .GET('/projects/{project_id}/scenes/{revision_id}/landscape', {
          params: {
            path: { project_id: project, revision_id: revision },
            query: binding!,
          },
          signal,
        })
        .then(read),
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

/** Only prime the receipt's own revision. A different branch head loads its own layers.
 *  Never copy the old layers to the new key, even on a failed prefetch. */
export async function primeSite(
  client: QueryClient,
  project: string,
  previous: Site,
  revision: string,
) {
  const binding = {} as Binding
  for (const role of roles) {
    const source = previous.drawings.find((d) => d.role === role)
    if (!source) return
    binding[role] = source.source_version_id
  }
  const hasFacades = client.getQueryData(
    facadeQuery(project, previous.scene_revision_id).queryKey,
  )
  await Promise.all([
    client.prefetchQuery(siteQuery(project, revision, binding)),
    hasFacades && client.prefetchQuery(facadeQuery(project, revision)),
  ])
}
