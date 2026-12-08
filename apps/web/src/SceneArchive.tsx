import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, read } from './api'
import { useUI } from './model'
import { Brand, projectURL } from './Projects'
import { Entities, Inspector } from './Objects'
import { Plan } from './Plan'
import { Model } from './ModelView'
import { check } from './analysisApi'
import { physicalRun } from './environmentApi'
import { environmentHighlight, OverlayLegend } from './EnvironmentOverlay'

export function sceneURL(
  project: string,
  revision: string,
  entity?: string | null,
  finding?: { runId: string; findingId: string },
) {
  const q = new URLSearchParams({ project, view: 'scene', revision })
  if (entity) q.set('entity', entity)
  if (finding) {
    q.set('checkRun', finding.runId)
    q.set('finding', finding.findingId)
  }
  return '?' + q
}

export function SceneArchive({
  project,
  revision,
}: {
  project: string
  revision: string
}) {
  const { selected, select } = useUI()
  const query = useQuery({
    queryKey: ['scene-archive', project, revision],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/scenes/{scene_revision_id}', {
          params: {
            path: { project_id: project, scene_revision_id: revision },
          },
        }),
      ),
    retry: false,
  })
  const scene = query.data
  const params = new URLSearchParams(location.search)
  const runId = params.get('checkRun'),
    findingId = params.get('finding')
  const run = useQuery({
    queryKey: ['archive-finding-run', project, runId],
    queryFn: () => check(project, runId!),
    enabled: !!runId && !!findingId,
    retry: false,
  })
  const analysisId = params.get('analysisRun'),
    featureId = params.get('feature')
  const analysis = useQuery({
    queryKey: ['archived-environment', project, analysisId],
    queryFn: () => physicalRun(project, analysisId!),
    enabled: !!analysisId && !!featureId,
    retry: false,
  })
  const approvedContext =
    run.data?.context?.scene_revision_id === revision
      ? run.data.context
      : analysis.data?.context?.scene_revision_id === revision
        ? analysis.data.context
        : undefined
  const manifest = useQuery({
    queryKey: [
      'archive-source-manifest',
      project,
      approvedContext?.source_manifest_version_id,
    ],
    queryFn: async () =>
      read(
        await api.GET(
          '/projects/{project_id}/source-manifests/{source_manifest_version_id}',
          {
            params: {
              path: {
                project_id: project,
                source_manifest_version_id:
                  approvedContext!.source_manifest_version_id,
              },
            },
          },
        ),
      ),
    enabled: !!approvedContext,
  })
  const feature =
    analysis.data?.context?.scene_revision_id === revision
      ? analysis.data.features?.find((f) => f.feature_id === featureId)
      : undefined
  const focus = feature
    ? environmentHighlight(feature)
    : run.data?.context?.scene_revision_id === revision
      ? run.data.findings.find((f) => f.finding_id === findingId)
      : undefined
  useEffect(() => {
    if (scene) {
      const wanted = new URLSearchParams(location.search).get('entity')
      select(
        (
          scene.entities.find((e) => e.entity_id === wanted) ??
          scene.entities[0]
        )?.entity_id ?? null,
      )
    }
  }, [scene, select])
  const entity = scene?.entities.find((e) => e.entity_id === selected)
  return (
    <>
      <Brand>
        <a href={projectURL(project)}>현재 스튜디오</a>
      </Brand>
      <main className="sources-screen">
        <h1>저장된 장면 버전</h1>
        <p>{revision} · 읽기 전용</p>
        {query.error && <p role="alert">{query.error.message}</p>}
        {run.error && <p role="alert">{run.error.message}</p>}
        {analysis.error && <p role="alert">{analysis.error.message}</p>}
        {focus && 'message' in focus && <p>검사 위치 · {focus.message}</p>}
        {scene && (
          <>
            {feature && focus && <OverlayLegend focus={focus} />}
            <div className="views split archive-views">
              <Plan
                bundleIds={manifest.data?.cad_bundle_ids}
                projectId={project}
                focus={focus}
                revisionId={revision}
                entities={scene.entities}
                disabled
                placing={false}
                ghost={null}
                move={() => {}}
                pick={() => {}}
              />
              <Model
                bundleIds={manifest.data?.cad_bundle_ids}
                focus={focus}
                revisionId={revision}
                entities={scene.entities}
                projectId={project}
              />
            </div>
            <Entities entities={scene.entities} />
            <Inspector entity={entity} readOnly />
            {entity?.evidence_ids.map((id, i) => (
              <a
                key={id}
                className="action"
                href={
                  '?' +
                  new URLSearchParams({
                    project,
                    view: 'sources',
                    evidence: id,
                  })
                }
              >
                원문 근거 {i + 1}
              </a>
            ))}
            {scene.parent_revision_id && (
              <a
                className="action"
                href={sceneURL(project, scene.parent_revision_id, selected)}
              >
                이전 장면
              </a>
            )}
          </>
        )}
      </main>
    </>
  )
}
