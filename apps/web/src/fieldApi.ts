import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader } from './api'
import { allPages } from './sourceApi'
import { job } from './requirementsApi'

export const fieldURL = (project: string, id?: string, area = 'requests') => {
  const query = new URLSearchParams({ project, view: 'field', area })
  if (id) query.set('request', id)
  return '?' + query
}
export function fieldProposalURL(
  project: string,
  fieldRequest: string,
  targets: string[],
) {
  const query = new URLSearchParams({ project, fieldRequest })
  if (targets[0]) query.set('entity', targets[0])
  for (const id of targets) query.append('fieldTarget', id)
  return '?' + query
}
export const fieldList = (project_id: string) =>
  allPages<Domain['FieldChangeRecord']>((cursor) =>
    api
      .GET('/projects/{project_id}/field-changes', {
        params: {
          path: { project_id },
          query: { branch_id: 'branch_main', cursor, limit: 100 },
        },
      })
      .then(read),
  )
const header = (etag: string) => ({ ...uniqueHeader(), 'If-Match': etag })
export const createField = (
  project_id: string,
  etag: string,
  body: Domain['CreateFieldChange'],
) =>
  api
    .POST('/projects/{project_id}/field-changes', {
      params: { path: { project_id }, header: header(etag) },
      body,
    })
    .then(read)
const fieldParams = (record: Domain['FieldChangeRecord']) => ({
  path: { project_id: record.project_id, field_id: record.field_id },
  header: header('"' + record.version + '"'),
})
export const reviseField = (
  record: Domain['FieldChangeRecord'],
  body: Domain['ReviseFieldChange'],
) =>
  api
    .POST('/projects/{project_id}/field-changes/{field_id}/revisions', {
      params: fieldParams(record),
      body,
    })
    .then(read)
export const decideField = (
  record: Domain['FieldChangeRecord'],
  body: Domain['DecideFieldChange'],
) =>
  api
    .POST('/projects/{project_id}/field-changes/{field_id}/decisions', {
      params: fieldParams(record),
      body,
    })
    .then(read)
export const reportAction = (
  record: Domain['FieldChangeRecord'],
  body: Domain['ReportFieldAction'],
) =>
  api
    .POST('/projects/{project_id}/field-changes/{field_id}/actions', {
      params: fieldParams(record),
      body,
    })
    .then(read)
export const applyField = (
  record: Domain['FieldChangeRecord'],
  body: Domain['ApplyFieldChange'],
) =>
  api
    .POST('/projects/{project_id}/field-changes/{field_id}/apply', {
      params: fieldParams(record),
      body,
    })
    .then(read)
export async function waitJob(project: string, created: Domain['Job']) {
  let current = created
  while (current.status === 'queued' || current.status === 'running') {
    await new Promise((resolve) => setTimeout(resolve, 450))
    current = await job(project, created.job_id)
  }
  if (current.status !== 'succeeded' || !current.result_id)
    throw Error(
      '작업 ' + current.status + ' · ' + (current.error_code ?? current.job_id),
    )
  return current.result_id
}
export const branchBasis = (project_id: string) =>
  api
    .GET('/projects/{project_id}/branches/{branch_id}/impact-basis', {
      params: { path: { project_id, branch_id: 'branch_main' } },
    })
    .then(read)
export const listApprovals = (project_id: string) =>
  allPages<Domain['Approval']>((cursor) =>
    api
      .GET('/projects/{project_id}/approvals', {
        params: { path: { project_id }, query: { cursor, limit: 100 } },
      })
      .then(read),
  )
export const approveDesign = (
  project_id: string,
  etag: string,
  body: Domain['CreateApproval'],
) =>
  api
    .POST('/projects/{project_id}/approvals', {
      params: { path: { project_id }, header: header(etag) },
      body,
    })
    .then(read)
