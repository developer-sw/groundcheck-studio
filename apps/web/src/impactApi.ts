import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader } from './api'
import { allPages } from './sourceApi'

export const packId = 'landscape-support-v1'
export const impactURL = (project: string) =>
  '?' + new URLSearchParams({ project, view: 'impact' })
export const importPack = (name: string, key: string, draft = false) =>
  api
    .POST('/data-packs/{pack_id}/imports', {
      params: { path: { pack_id: packId }, header: { 'Idempotency-Key': key } },
      body: draft ? { name, initial_scene: 'draft' } : { name },
    })
    .then(read)

export async function impactWorkspace(project_id: string) {
  const path = { project_id }
  const branch = { project_id, branch_id: 'branch_main' }
  const [graphs, bases, inputs, provenances, records, active, history] =
    await Promise.all([
      allPages<Domain['DependencyGraphVersion']>((cursor) =>
        api
          .GET('/projects/{project_id}/dependency-graphs', {
            params: { path, query: { cursor } },
          })
          .then(read),
      ),
      allPages<Domain['ImpactBasisVersion']>((cursor) =>
        api
          .GET('/projects/{project_id}/impact-bases', {
            params: { path, query: { cursor } },
          })
          .then(read),
      ),
      allPages<Domain['EconomicInputVersion']>((cursor) =>
        api
          .GET('/projects/{project_id}/economic-inputs', {
            params: { path, query: { cursor } },
          })
          .then(read),
      ),
      allPages<Domain['DataProvenance']>((cursor) =>
        api
          .GET('/projects/{project_id}/provenance', {
            params: { path, query: { cursor } },
          })
          .then(read),
      ),
      allPages<Domain['LandscapeRecord']>((cursor) =>
        api
          .GET('/projects/{project_id}/landscape-records', {
            params: { path, query: { cursor } },
          })
          .then(read),
      ),
      api.GET('/projects/{project_id}/branches/{branch_id}/impact-basis', {
        params: { path: branch },
      }),
      allPages<Domain['ImpactBasisReceipt']>((cursor) =>
        api
          .GET('/projects/{project_id}/branches/{branch_id}/impact-basis/history', {
            params: { path: branch, query: { cursor } },
          })
          .then(read),
      ),
    ])
  return {
    graphs,
    bases,
    inputs,
    provenances,
    records,
    active: read(active),
    etag: active.response.headers.get('etag'),
    history,
  }
}
export type ImpactWorkspace = Awaited<ReturnType<typeof impactWorkspace>>
export const createGraph = (
  project_id: string,
  body: Domain['CreateDependencyGraph'],
) =>
  api
    .POST('/projects/{project_id}/dependency-graphs', {
      params: { path: { project_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
export const reviewGraph = (
  project_id: string,
  graph_id: string,
  body: Domain['ReviewDependencyGraph'],
) =>
  api
    .POST('/projects/{project_id}/dependency-graphs/{graph_id}/reviews', {
      params: { path: { project_id, graph_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
export const publishGraph = (project_id: string, graph_id: string) =>
  api
    .POST('/projects/{project_id}/dependency-graphs/{graph_id}/publish', {
      params: { path: { project_id, graph_id }, header: uniqueHeader() },
      body: { graph_version_id: crypto.randomUUID() },
    })
    .then(read)
export const createBasis = (project_id: string, body: Domain['CreateImpactBasis']) =>
  api
    .POST('/projects/{project_id}/impact-bases', {
      params: { path: { project_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
export const activateBasis = (
  project_id: string,
  branch_id: string,
  etag: string,
  impact_basis_version_id: string | null,
) =>
  api
    .PUT('/projects/{project_id}/branches/{branch_id}/impact-basis', {
      params: {
        path: { project_id, branch_id },
        header: { ...uniqueHeader(), 'If-Match': etag },
      },
      body: { impact_basis_version_id },
    })
    .then(read)
export const createProvenance = (
  project_id: string,
  body: Domain['CreateDataProvenance'],
) =>
  api
    .POST('/projects/{project_id}/provenance', {
      params: { path: { project_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
export const reviewProvenance = (
  project_id: string,
  provenance_id: string,
  review_status: 'verified' | 'rejected',
) =>
  api
    .POST('/projects/{project_id}/provenance/{provenance_id}/reviews', {
      params: { path: { project_id, provenance_id }, header: uniqueHeader() },
      body: { provenance_id: crypto.randomUUID(), review_status },
    })
    .then(read)
