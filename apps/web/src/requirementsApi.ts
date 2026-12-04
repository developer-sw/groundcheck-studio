import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader, type Studio } from './api'
import { allPages } from './sourceApi'

export type Mode = NonNullable<Domain['ExtractRequest']['mode']>
export type Candidate = Domain['RequirementCandidate']
export type Requirement = Domain['Requirement']
export type Decision = Domain['RequirementDecision']
export type RequirementSet = Domain['RequirementSet']

export function jobs(project_id: string) {
  return allPages<Domain['Job']>((cursor) =>
    api
      .GET('/projects/{project_id}/requirement-extractions', {
        params: { path: { project_id }, query: { cursor, limit: 100 } },
      })
      .then(read),
  )
}
export function versions(project_id: string) {
  return allPages<RequirementSet>((cursor) =>
    api
      .GET('/projects/{project_id}/requirement-sets', {
        params: { path: { project_id }, query: { cursor, limit: 100 } },
      })
      .then(read),
  )
}
export function start(project_id: string, body: Domain['ExtractRequest']) {
  return api
    .POST('/projects/{project_id}/requirement-extractions', {
      params: { path: { project_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
}
export function job(project_id: string, job_id: string) {
  return api
    .GET('/projects/{project_id}/jobs/{job_id}', {
      params: { path: { project_id, job_id } },
    })
    .then(read)
}
export function run(project_id: string, extraction_run_id: string) {
  return api
    .GET('/projects/{project_id}/requirement-extractions/{extraction_run_id}', {
      params: { path: { project_id, extraction_run_id } },
    })
    .then(read)
}
export function candidate(
  project_id: string,
  requirement_candidate_id: string,
) {
  return api
    .GET(
      '/projects/{project_id}/requirement-candidates/{requirement_candidate_id}',
      { params: { path: { project_id, requirement_candidate_id } } },
    )
    .then(read)
}
export function review(
  project_id: string,
  requirement_candidate_id: string,
  body: Domain['ReviewRequirement'],
) {
  return api
    .PUT(
      '/projects/{project_id}/requirement-candidates/{requirement_candidate_id}/review',
      {
        params: {
          path: { project_id, requirement_candidate_id },
          header: uniqueHeader(),
        },
        body,
      },
    )
    .then(read)
}
export function decision(project_id: string, review_id: string) {
  return api
    .GET('/projects/{project_id}/requirement-decisions/{review_id}', {
      params: { path: { project_id, review_id } },
    })
    .then(read)
}
export function compareCandidate(
  project_id: string,
  requirement_candidate_id: string,
  base_review_context_id: string,
  requirement: Requirement,
  signal: AbortSignal,
) {
  return api
    .POST(
      '/projects/{project_id}/requirement-candidates/{requirement_candidate_id}/conflicts',
      {
        params: {
          path: { project_id, requirement_candidate_id },
          header: uniqueHeader(),
        },
        signal,
        body: { base_review_context_id, requirement },
      },
    )
    .then(read)
}
function setBody(
  snapshot: Studio,
  decisions: Decision[],
  reason: string,
): Domain['CreateRequirementSet'] {
  return {
    base_review_context_id: snapshot.context.review_context_id,
    reason,
    items: decisions.map((d) => d.requirement),
    review_ids: decisions.map((d) => d.review_id),
  }
}
export function previewSet(
  snapshot: Studio,
  decisions: Decision[],
  signal: AbortSignal,
) {
  return api
    .POST('/projects/{project_id}/requirement-sets/preview', {
      params: {
        path: { project_id: snapshot.project.project_id },
        header: uniqueHeader(),
      },
      signal,
      body: setBody(snapshot, decisions, '선택한 승인 요구 조건 비교'),
    })
    .then(read)
}
export function publish(
  snapshot: Studio,
  decisions: Decision[],
  reason: string,
) {
  return api
    .POST('/projects/{project_id}/requirement-sets', {
      params: {
        path: { project_id: snapshot.project.project_id },
        header: { ...uniqueHeader(), 'If-Match': snapshot.etag },
      },
      body: setBody(snapshot, decisions, reason),
    })
    .then(read)
}
