import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader, type Studio } from './api'
import { checks, run, takeoffs } from './analysisApi'
import { physicalRuns } from './environmentApi'
import { job } from './requirementsApi'
import { allPages } from './sourceApi'

export type ImpactRun = Domain['ChangeImpactRun']
export type Scenario = Domain['ImpactScenario']
export const impactHistoryURL = (project: string, runId?: string) => {
  const query = new URLSearchParams({ project, view: 'impact', tab: 'runs' })
  if (runId) query.set('impactRun', runId)
  return '?' + query
}
export const impactRun = (project_id: string, run_id: string) =>
  api
    .GET('/projects/{project_id}/change-impact-runs/{run_id}', {
      params: { path: { project_id, run_id } },
    })
    .then(read)
export const impactHistory = (project_id: string) =>
  allPages<ImpactRun>((cursor) =>
    api
      .GET('/projects/{project_id}/change-impact-runs', {
        params: { path: { project_id }, query: { cursor, limit: 50 } },
      })
      .then(read),
  )

export async function activeEconomicInput(studio: Studio) {
  const { project_id, branch_id } = studio.branch
  const active = read(
    await api.GET('/projects/{project_id}/branches/{branch_id}/impact-basis', {
      params: { path: { project_id, branch_id } },
    }),
  )
  const id = active.active_impact_basis_version_id
  if (!id) return null
  const basis = read(
    await api.GET('/projects/{project_id}/impact-bases/{basis_id}', {
      params: { path: { project_id, basis_id: id } },
    }),
  )
  const input = read(
    await api.GET('/projects/{project_id}/economic-inputs/{input_id}', {
      params: { path: { project_id, input_id: basis.input_version_id } },
    }),
  )
  return { basis, input }
}

async function resultId(
  project: string,
  created: Domain['Job'],
  signal: AbortSignal,
) {
  let record = created
  while (record.status === 'queued' || record.status === 'running') {
    await new Promise((resolve) => setTimeout(resolve, 450))
    signal.throwIfAborted()
    record = await job(project, created.job_id)
  }
  if (record.status !== 'succeeded' || !record.result_id)
    throw Error(record.error_code ?? '계산 작업이 완료되지 않았습니다.')
  return record.result_id
}

export async function analyzeImpact(
  studio: Studio,
  preview: Domain['ChangePreview'],
  basis: string,
  scenario: Scenario | null,
  signal: AbortSignal,
  progress: (text: string) => void,
) {
  const { project_id: project, branch_id: branch } = studio.branch
  const base = preview.base_review_context_id,
    candidate = preview.candidate_review_context_id
  progress('기준·후보 장면의 수량 계산 중')
  const [quantities, checkRuns, analyses] = await Promise.all([
    takeoffs(project, branch),
    checks(project, branch),
    physicalRuns(project, branch),
  ])
  async function quantity(context: string, baseline?: string) {
    const existing = quantities.find(
      (q) =>
        q.review_context_id === context &&
        (q.baseline_review_context_id ?? null) === (baseline ?? null),
    )
    if (existing) return existing.quantity_run_id
    signal.throwIfAborted()
    const created = await run(project, 'quantities', {
      branch_id: branch,
      review_context_id: context,
      ...(baseline ? { baseline_review_context_id: baseline } : {}),
    })
    return resultId(project, created, signal)
  }
  const [baseQuantity, nextQuantity] = await Promise.all([
    quantity(base),
    quantity(candidate, base),
  ])
  signal.throwIfAborted()
  progress('관계·경제·공정 영향 계산 중')
  const contexts = [base, candidate]
  const selectedChecks = contexts.map((cid) =>
    checkRuns.find(
      (r) =>
        r.review_context_id === cid &&
        r.status === 'succeeded' &&
        (!r.baseline_review_context_id || r.baseline_review_context_id === base),
    ),
  )
  const matchedAnalyses = new Map<string, string>()
  for (const r of analyses) {
    const key = r.review_context_id + '/' + r.analyzer_key
    if (
      r.status === 'succeeded' &&
      contexts.includes(r.review_context_id) &&
      !matchedAnalyses.has(key)
    )
      matchedAnalyses.set(key, r.analysis_run_id)
  }
  const created = read(
    await api.POST('/projects/{project_id}/change-impact-runs', {
      params: {
        path: { project_id: project },
        header: { ...uniqueHeader(), 'If-Match': studio.etag },
      },
      body: {
        base_review_context_id: base,
        candidate_review_context_id: candidate,
        change_set_id: preview.change_set_id,
        preview_id: preview.preview_id,
        payload_sha256: preview.payload_sha256,
        candidate_sha256: preview.candidate_sha256,
        impact_basis_version_id: basis,
        base_quantity_run_id: baseQuantity,
        candidate_quantity_run_id: nextQuantity,
        check_run_ids: selectedChecks.flatMap((r) => (r ? [r.check_run_id] : [])),
        analysis_run_ids: [...matchedAnalyses.values()],
        ...(scenario ? { economic_scenario: scenario } : {}),
      },
      signal,
    }),
  )
  return impactRun(project, await resultId(project, created, signal))
}
