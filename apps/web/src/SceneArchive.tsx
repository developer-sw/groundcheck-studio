import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, read } from './api'
import { useUI } from './model'
import { Brand, projectURL } from './Projects'
import { Entities, Inspector } from './Objects'
import { Plan } from './Plan'
import { Model } from './ModelView'

export function sceneURL(
  project: string,
  revision: string,
  entity?: string | null,
) {
  const q = new URLSearchParams({ project, view: 'scene', revision })
  if (entity) q.set('entity', entity)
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
        {scene && (
          <>
            <div className="views split archive-views">
              <Plan
                revisionId={revision}
                entities={scene.entities}
                disabled
                placing={false}
                ghost={null}
                move={() => {}}
                pick={() => {}}
              />
              <Model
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
