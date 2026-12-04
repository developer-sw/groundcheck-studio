import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader, type Studio } from './api'
import { allPages } from './sourceApi'

export type Check = Domain['CheckRun']
export type Takeoff = Domain['QuantityResult']
export type Finding = Domain['Finding']
export type Issue = Domain['Issue']
export type Pack = Domain['RulePack']
export type Target = { contextId: string; sceneId: string }

export function checks(project_id: string, branch_id: string) {
  return allPages<Check>((cursor) =>
    api
      .GET('/projects/{project_id}/checks', {
        params: {
          path: { project_id },
          query: { branch_id, cursor, limit: 100 },
        },
      })
      .then(read),
  )
}
export function takeoffs(project_id: string, branch_id: string) {
  return allPages<Takeoff>((cursor) =>
    api
      .GET('/projects/{project_id}/quantities', {
        params: {
          path: { project_id },
          query: { branch_id, cursor, limit: 100 },
        },
      })
      .then(read),
  )
}
export function run(
  project_id: string,
  operation: 'checks' | 'quantities',
  body: Domain['CreateCheck'],
) {
  const options = {
    params: { path: { project_id }, header: uniqueHeader() },
    body,
  }
  return operation === 'checks'
    ? api.POST('/projects/{project_id}/checks', options).then(read)
    : api.POST('/projects/{project_id}/quantities', options).then(read)
}
export function check(project_id: string, check_run_id: string) {
  return api
    .GET('/projects/{project_id}/checks/{check_run_id}', {
      params: { path: { project_id, check_run_id } },
    })
    .then(read)
}
export function takeoff(project_id: string, quantity_run_id: string) {
  return api
    .GET('/projects/{project_id}/quantities/{quantity_run_id}', {
      params: { path: { project_id, quantity_run_id } },
    })
    .then(read)
}
export function pack(project_id: string, rule_pack_version_id: string) {
  return api
    .GET('/projects/{project_id}/rule-packs/{rule_pack_version_id}', {
      params: { path: { project_id, rule_pack_version_id } },
    })
    .then(read)
}
export async function activateRules(
  studio: Studio,
  previous: Pack,
  rules: Pack['rules'],
  policy: Pack['quantity_policy'],
) {
  const { project_id, branch_id } = studio.branch
  const created = read(
    await api.POST('/projects/{project_id}/rule-packs', {
      params: { path: { project_id }, header: uniqueHeader() },
      body: {
        ...previous,
        rule_pack_version_id: crypto.randomUUID(),
        rules,
        ...(policy ? { quantity_policy: policy } : {}),
      },
    }),
  )
  const c = studio.context
  return api
    .PUT('/projects/{project_id}/branches/{branch_id}/context', {
      params: {
        path: { project_id, branch_id },
        header: { ...uniqueHeader(), 'If-Match': studio.etag },
      },
      body: {
        base_review_context_id: c.review_context_id,
        scene_revision_id: c.scene_revision_id,
        requirement_set_version_id: c.requirement_set_version_id,
        rule_pack_version_id: created.rule_pack_version_id,
        catalog_version_id: c.catalog_version_id,
        source_manifest_version_id: c.source_manifest_version_id,
        analysis_profile_version_id: c.analysis_profile_version_id,
      },
    })
    .then(read)
}
export function issues(project_id: string, branch_id: string) {
  return allPages<Issue>((cursor) =>
    api
      .GET('/projects/{project_id}/issues', {
        params: {
          path: { project_id },
          query: { branch_id, cursor, limit: 100 },
        },
      })
      .then(read),
  )
}
export function createIssue(project_id: string, body: Domain['CreateIssue']) {
  return api
    .POST('/projects/{project_id}/issues', {
      params: { path: { project_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
}
export function updateIssue(
  project_id: string,
  issue_id: string,
  body: Domain['UpdateIssue'],
) {
  return api
    .PATCH('/projects/{project_id}/issues/{issue_id}', {
      params: { path: { project_id, issue_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
}
