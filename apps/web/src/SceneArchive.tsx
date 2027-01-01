import { SiteWorkspace } from './SiteWorkspace'
import { FacadeWorkspace } from './FacadeWorkspace'
import { useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { archivedScene } from './api'
import { useSceneManifest } from './useSceneManifest'
import { useUI, viewportBounds } from './model'
import { Brand, projectURL } from './Projects'
import { Entities, Inspector } from './Objects'
import { evidenceLabel } from './buildingHeight'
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
  reviewContextId?: string | null,
  branchId?: string,
) {
  const q = new URLSearchParams({ project, view: 'scene', revision })
  if (entity) q.set('entity', entity)
  if (branchId) q.set('branch', branchId)
  if (reviewContextId) q.set('reviewContext', reviewContextId)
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
    queryFn: () => archivedScene(project, revision),
    retry: false,
  })
  const scene = query.data?.scene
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
  const manifest = useSceneManifest(
    project,
    revision,
    approvedContext?.review_context_id ??
      params.get('reviewContext') ??
      query.data?.contextId,
  )
  const feature =
    analysis.data?.context?.scene_revision_id === revision
      ? analysis.data.features?.find((f) => f.feature_id === featureId)
      : undefined
  const focus = feature
    ? environmentHighlight(feature)
    : run.data?.context?.scene_revision_id === revision
      ? run.data.findings.find((f) => f.finding_id === findingId)
      : undefined
  const entity = scene?.entities.find((e) => e.entity_id === selected)
  const layers = params.get('layers')?.split(',').filter(Boolean)
  const entities = (scene?.entities || []).filter(
    (e) => !layers?.length || layers.includes(e.layer_id),
  )
  const initialized = useRef<string | null>(null)
  const restoreSite =
    !!params.get('sitePick') &&
    !focus &&
    entities.some((e) => e.cad_class === 'building')
  useEffect(() => {
    if (!scene || initialized.current === scene.scene_revision_id) return
    initialized.current = scene.scene_revision_id
    const wanted = new URLSearchParams(location.search).get('entity')
    const pinned = scene.entities.find((e) => e.entity_id === wanted)
    // A default building selection would suppress the pending landscape
    // pick when its separate request finishes after the archived scene.
    select(
      (pinned ?? (restoreSite ? null : scene.entities[0]))?.entity_id ?? null,
    )
  }, [scene, select, restoreSite])
  const bounds = viewportBounds(entities)
  const zoom = Math.min(
    100,
    Math.max(0.1, Number(params.get('zoom') || 1) || 1),
  )
  const cx = Number(params.get('cx') ?? bounds.cx),
    cy = Number(params.get('cy') ?? bounds.cy)
  const presentation =
    params.has('display') && Number.isFinite(cx) && Number.isFinite(cy)
      ? { cx, cy, width: bounds.width / zoom, height: bounds.height / zoom }
      : undefined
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
        {manifest.error && <p role="alert">{manifest.error.message}</p>}
        {focus && 'message' in focus && <p>검사 위치 · {focus.message}</p>}
        {scene && (
          <>
            {feature && focus && <OverlayLegend focus={focus} />}
            <SiteWorkspace
              project={project}
              branchId={params.get('branch') || undefined}
              contextId={
                approvedContext?.review_context_id ??
                params.get('reviewContext') ??
                undefined
              }
              revision={revision}
              entities={entities}
              disabled={!!focus}
              archiveFallback={scene.entities[0]?.entity_id}
            >
              <FacadeWorkspace
                project={project}
                revision={revision}
                entities={entities}
                disabled={!!focus}
              >
                <div
                  className={
                    'views ' +
                    (params.get('display') === 'model'
                      ? 'model'
                      : params.get('display') === 'plan'
                        ? 'plan'
                        : 'split') +
                    ' archive-views'
                  }
                >
                  {params.get('display') !== 'model' && (
                    <Plan
                      bundleIds={manifest.data?.cad_bundle_ids}
                      projectId={project}
                      focus={focus}
                      revisionId={revision}
                      comparisonBounds={presentation}
                      entities={entities}
                      disabled
                      placing={false}
                      ghost={null}
                      move={() => {}}
                      pick={() => {}}
                    />
                  )}
                  {params.get('display') !== 'plan' && (
                    <Model
                      bundleIds={manifest.data?.cad_bundle_ids}
                      focus={focus}
                      revisionId={revision}
                      comparisonBounds={presentation}
                      entities={entities}
                      projectId={project}
                    />
                  )}
                </div>
              </FacadeWorkspace>
            </SiteWorkspace>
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
                {evidenceLabel(entity, i)}
              </a>
            ))}
            {scene.parent_revision_id && (
              <a
                className="action"
                href={sceneURL(
                  project,
                  scene.parent_revision_id,
                  selected,
                  undefined,
                  query.data?.parentContextId,
                )}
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
