import { useQuery } from '@tanstack/react-query'
import { api, read } from './api'

export function useSceneManifest(
  project_id: string,
  sceneId?: string,
  review_context_id?: string | null,
) {
  return useQuery({
    queryKey: ['pinned-scene-manifest', project_id, sceneId, review_context_id],
    enabled: !!sceneId && !!review_context_id,
    staleTime: Infinity,
    retry: false,
    queryFn: async () => {
      const context = read(
        await api.GET('/projects/{project_id}/contexts/{review_context_id}', {
          params: {
            path: { project_id, review_context_id: review_context_id! },
          },
        }),
      )
      if (context.scene_revision_id !== sceneId) {
        throw Error('이 검토 기준은 선택한 장면 버전에 속하지 않습니다.')
      }
      return read(
        await api.GET(
          '/projects/{project_id}/source-manifests/{source_manifest_version_id}',
          {
            params: {
              path: {
                project_id,
                source_manifest_version_id: context.source_manifest_version_id,
              },
            },
          },
        ),
      )
    },
  })
}
