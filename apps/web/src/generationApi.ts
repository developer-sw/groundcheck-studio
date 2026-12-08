import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader, type Studio } from './api'

export type Generation = Domain['GenerationResult']
export type Alternative = Domain['GenerationAlternative']
export type GenerationInput = Domain['CreateGeneration']
export type Comparison = Domain['GenerationComparison']

export const objectives: Record<string, string> = {
  minimal_change: '기존 배치 변경 최소화',
  green_shade: '녹지·그늘 우선',
  walk_access: '보행·접근성 우선',
}
export const metricNames: Record<string, string> = {
  moved_count: '이동 객체 수',
  movement_m: '총 이동 거리',
  path_paving: '개략 포장 면적',
  canopy_area_m2: '수관 평면 피복',
  effective_width_m: '보행 유효 폭',
  walk_connected: '보행 연결성',
  planting_area_m2: '식재 면적',
  finish_delta_days: '종료일 변화',
  walk_detour_m: '추가 보행 거리',
  facility_access_distance_m: '시설–통행면 최대 최근접 거리',
  normal_change_cost: '정상 변경 비용',
  early_extra_cost: '조기 발견 추가 비용',
  late_extra_cost: '늦은 발견 추가 비용',
  potential_avoidance: '가정상 예방 가능액',
}
export const metricLabels: Record<string, string> = {
  ...metricNames,
  design_width_m: '최소 설계 폭',
  added_count: '추가 객체 수',
  removed_count: '삭제 객체 수',
  path_paving_delta: '포장 면적 변화',
  planting_area_m2_delta: '식재 면적 변화',
  tree_count: '수목 수량',
  facility_count: '시설물 수량',
}
export function startGeneration(
  studio: Studio,
  body: GenerationInput,
  key: string,
) {
  return api
    .POST('/projects/{project_id}/generations', {
      params: {
        path: { project_id: studio.project.project_id },
        header: { 'Idempotency-Key': key, 'If-Match': studio.etag },
      },
      body,
    })
    .then(read)
}
export function generationHistory(
  project_id: string,
  branch_id: string,
  cursor?: string,
) {
  return api
    .GET('/projects/{project_id}/generations', {
      params: { path: { project_id }, query: { branch_id, limit: 10, cursor } },
    })
    .then(read)
}
export function getGeneration(project_id: string, generation_run_id: string) {
  return api
    .GET('/projects/{project_id}/generations/{generation_run_id}', {
      params: { path: { project_id, generation_run_id } },
    })
    .then(read)
}
export function compareGeneration(
  project_id: string,
  generation_run_id: string,
  weights: Record<string, number>,
) {
  return api
    .POST(
      '/projects/{project_id}/generations/{generation_run_id}/comparisons',
      {
        params: {
          path: { project_id, generation_run_id },
          header: uniqueHeader(),
        },
        body: { weights },
      },
    )
    .then(read)
}
export function readComparison(
  project_id: string,
  generation_run_id: string,
  comparison_id: string,
) {
  return api
    .GET(
      '/projects/{project_id}/generations/{generation_run_id}/comparisons/{comparison_id}',
      { params: { path: { project_id, generation_run_id, comparison_id } } },
    )
    .then(read)
}
export function reviseAlternative(
  studio: Studio,
  generation_run_id: string,
  alternative_id: string,
  commands: Domain['Command'][],
) {
  return api
    .POST(
      '/projects/{project_id}/generations/{generation_run_id}/alternatives/{alternative_id}/revisions',
      {
        params: {
          path: {
            project_id: studio.project.project_id,
            generation_run_id,
            alternative_id,
          },
          header: { ...uniqueHeader(), 'If-Match': studio.etag },
        },
        body: { commands },
      },
    )
    .then(read)
}
