import { type Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader, type Studio } from './api'
import { allPages, manifest } from './sourceApi'

export type PhysicalRun = Domain['AnalysisRun']
export type Feature = Domain['AnalysisFeature']
export type Profile = Domain['AnalysisProfile']

export const analyzerNames = {
  soil_depth: '유효 토심',
  walkability: '보행 접근성',
  shadow_screening: '일조·그림자',
  drainage_screening: '지표 배수',
}
export type Analyzer = keyof typeof analyzerNames

export function physicalRuns(project_id: string, branch_id: string) {
  return allPages<PhysicalRun>((cursor) =>
    api
      .GET('/projects/{project_id}/analyses', {
        params: {
          path: { project_id },
          query: { branch_id, cursor, limit: 100 },
        },
      })
      .then(read),
  )
}
export function physicalRun(project_id: string, analysis_run_id: string) {
  return api
    .GET('/projects/{project_id}/analyses/{analysis_run_id}', {
      params: { path: { project_id, analysis_run_id } },
    })
    .then(read)
}
export function startAnalysis(
  project_id: string,
  branch_id: string,
  review_context_id: string,
  analyzer_key: Analyzer,
) {
  return api
    .POST('/projects/{project_id}/analyses', {
      params: { path: { project_id }, header: uniqueHeader() },
      body: { branch_id, review_context_id, analyzer_key },
    })
    .then(read)
}
export function getProfile(
  project_id: string,
  analysis_profile_version_id: string,
) {
  return api
    .GET(
      '/projects/{project_id}/analysis-profiles/{analysis_profile_version_id}',
      {
        params: { path: { project_id, analysis_profile_version_id } },
      },
    )
    .then(read)
}
export async function activateProfile(studio: Studio, profile: Profile) {
  const project_id = studio.project.project_id
  const saved = read(
    await api.POST('/projects/{project_id}/analysis-profiles', {
      params: { path: { project_id }, header: uniqueHeader() },
      body: {
        ...profile,
        project_id,
        analysis_profile_version_id: crypto.randomUUID(),
      },
    }),
  )
  return activateExistingProfile(studio, saved)
}
export async function activateExistingProfile(
  studio: Studio,
  profile: Profile,
) {
  const { project_id, branch_id } = studio.branch
  const context = studio.context
  const previous = await manifest(
    project_id,
    context.source_manifest_version_id,
  )
  const additions = (profile.specialist_source_version_ids ?? []).filter(
    (id) => !previous.source_version_ids.includes(id),
  )
  const sources = additions.length
    ? read(
        await api.POST('/projects/{project_id}/source-manifests', {
          params: { path: { project_id }, header: uniqueHeader() },
          body: {
            ...previous,
            source_manifest_version_id: crypto.randomUUID(),
            source_version_ids: [
              ...previous.source_version_ids,
              ...new Set(additions),
            ],
          },
        }),
      )
    : previous
  return api
    .PUT('/projects/{project_id}/branches/{branch_id}/context', {
      params: {
        path: { project_id, branch_id },
        header: { ...uniqueHeader(), 'If-Match': studio.etag },
      },
      body: {
        base_review_context_id: context.review_context_id,
        scene_revision_id: context.scene_revision_id,
        requirement_set_version_id: context.requirement_set_version_id,
        rule_pack_version_id: context.rule_pack_version_id,
        catalog_version_id: context.catalog_version_id,
        source_manifest_version_id: sources.source_manifest_version_id,
        analysis_profile_version_id: profile.analysis_profile_version_id,
      },
    })
    .then(read)
}
