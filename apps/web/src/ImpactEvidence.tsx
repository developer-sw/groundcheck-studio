import { useQuery } from '@tanstack/react-query'
import { api, evidence, read } from './api'
import { sourcesURL } from './SourcesScreen'

export function ImpactEvidence({
  project,
  id,
  version,
}: {
  project: string
  id: string
  version?: string
}) {
  const source = useQuery({
    queryKey: ['impact-source', project, id],
    queryFn: () => evidence(project, id),
    staleTime: Infinity,
    retry: false,
  })
  const value = source.data
  return (
    <a
      href={sourcesURL(
        project,
        version ?? value?.source.source_version_id ?? null,
        id,
      )}
      target="_blank"
      rel="noreferrer"
      data-evidence-id={id}
      title={value?.anchor.quote ?? id}
    >
      {value ? value.source.name + ' · ' + value.anchor.locator : id}
    </a>
  )
}
export function ProvenanceEvidence({
  project,
  id,
}: {
  project: string
  id: string
}) {
  const record = useQuery({
    queryKey: ['impact-provenance', project, id],
    queryFn: () =>
      api
        .GET('/projects/{project_id}/provenance/{provenance_id}', {
          params: { path: { project_id: project, provenance_id: id } },
        })
        .then(read),
    staleTime: Infinity,
    retry: false,
  })
  return record.data ? (
    <ImpactEvidence
      project={project}
      id={record.data.source.evidence_id}
      version={record.data.source.source_version_id}
    />
  ) : (
    <span>{id}</span>
  )
}
