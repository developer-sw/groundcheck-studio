import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader } from './api'
import { allPages } from './sourceApi'
export const getMappings = (project_id: string) =>
  allPages<Domain['AsBuiltMappingVersion']>((cursor) =>
    api
      .GET('/projects/{project_id}/as-built-mappings', {
        params: {
          path: { project_id },
          query: { branch_id: 'branch_main', cursor, limit: 100 },
        },
      })
      .then(read),
  )
export const publishMapping = (
  project_id: string,
  etag: string,
  body: Domain['AsBuiltMappingInput'],
) =>
  api
    .POST('/projects/{project_id}/as-built-mappings', {
      params: {
        path: { project_id },
        header: { ...uniqueHeader(), 'If-Match': etag },
      },
      body,
    })
    .then(read)
export const getReviews = (project_id: string) =>
  allPages<Domain['AsBuiltReviewRun']>((cursor) =>
    api
      .GET('/projects/{project_id}/as-built-reviews', {
        params: {
          path: { project_id },
          query: { branch_id: 'branch_main', cursor, limit: 100 },
        },
      })
      .then(read),
  )
export const startReview = (
  project_id: string,
  etag: string,
  body: Domain['CreateAsBuiltReview'],
) =>
  api
    .POST('/projects/{project_id}/as-built-reviews', {
      params: {
        path: { project_id },
        header: { ...uniqueHeader(), 'If-Match': etag },
      },
      body,
    })
    .then(read)
export const getReview = (project_id: string, run_id: string) =>
  api
    .GET('/projects/{project_id}/as-built-reviews/{run_id}', {
      params: { path: { project_id, run_id } },
    })
    .then(read)
export const addFindingNote = (
  project_id: string,
  run_id: string,
  finding_id: string,
  version: number,
  body: Domain['ReviewAsBuiltFinding'],
) =>
  api
    .POST(
      '/projects/{project_id}/as-built-reviews/{run_id}/findings/{finding_id}/notes',
      {
        params: {
          path: { project_id, run_id, finding_id },
          header: { ...uniqueHeader(), 'If-Match': '"' + version + '"' },
        },
        body,
      },
    )
    .then(read)
