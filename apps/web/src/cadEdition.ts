import { api, read } from './api'

export type InstanceReader = 3 | 5
export const instanceReader = (value: unknown): value is InstanceReader =>
  value === 3 || value === 5

// The first persisted symbol and placement contracts predate reader_version.
// A source may have immutable assets for more than one reader.
type Resource = { source_version_id: string; reader_version?: InstanceReader }

export function definitionKey({
  source_version_id,
  reader_version = 3,
}: Resource) {
  return reader_version + ':' + source_version_id
}

export function definitionQueries(refs: Resource[]) {
  return [...new Map(refs.map((ref) => [definitionKey(ref), ref])).values()]
}

export function definitions(
  project_id: string,
  { source_version_id: source_id, reader_version = 3 }: Resource,
) {
  return {
    queryKey: ['cad-definitions', project_id, source_id, reader_version],
    queryFn: () =>
      api
        .GET('/projects/{project_id}/sources/{source_id}/cad-definitions', {
          params: {
            path: { project_id, source_id },
            query: { reader_version },
          },
        })
        .then(read),
    staleTime: Infinity,
  }
}
