import type { Domain } from '@groundcheck/contracts'
import { useQuery } from '@tanstack/react-query'
import { api, read, uniqueHeader } from './api'
import { upload, startImport } from './sourceApi'
import { isActive, nextStatus } from './jobStatus'

export type RecordSet = Domain['InspectionHistory']
export type Item = Domain['InspectionItem']
export type Run = Domain['InspectionRun']
export type Decision = Domain['InspectionDecision']
export type Role = keyof Domain['InspectionDocuments']
export type Command =
  | { action: 'inspect' }
  | { action: 'replace'; role: Role; file: File; synthetic: boolean }
  | {
      action: 'decide'
      entity_id: string
      scope: Decision['scope']
      decision: Decision['action']
      reason: string
    }
export const historyKey = (p: string, b: string, c: string) =>
  ['inspections', p, b, c] as const
export function useInspections(
  project_id: string,
  branch_id: string,
  review_context_id: string,
) {
  return useQuery({
    queryKey: historyKey(project_id, branch_id, review_context_id),
    queryFn: ({ signal }) =>
      api
        .GET('/projects/{project_id}/inspections', {
          params: {
            path: { project_id },
            query: { branch_id, review_context_id },
          },
          signal,
        })
        .then(read),
    retry: false,
  })
}
export async function record(
  project_id: string,
  h: RecordSet,
  command: Command,
  progress?: (label: string) => void,
) {
  const path = { project_id },
    b = h.branch,
    run_id = h.runs.at(-1)?.run_id ?? null
  const params = {
    path,
    header: { ...uniqueHeader(), 'If-Match': '"' + b.branch_version + '"' },
  }
  const target = {
    branch_id: b.branch_id,
    review_context_id: b.active_review_context_id,
  }
  let body: Domain['InspectionRequest']
  if (command.action === 'inspect')
    body = { ...target, action: 'inspect', run_id }
  else {
    if (!run_id) throw Error('먼저 검사하세요.')
    if (command.action === 'replace') {
      progress?.('정정 자료를 전송하고 원본 해시를 확인하고 있습니다…')
      const file = await upload(
        project_id,
        command.file,
        command.synthetic,
        false,
      )
      let job = await startImport(project_id, file.source_version_id)
      const start = performance.now()
      while (isActive(job)) {
        if (performance.now() - start > 120000)
          throw Error(
            '반입 대기 시간이 지났습니다. 작업 목록에서 상태를 확인하세요.',
          )
        progress?.(
          job.status === 'queued'
            ? '원본 반입 순서 대기 중…'
            : '원본을 판독하고 있습니다…',
        )
        job = await nextStatus(project_id, job.job_id)
      }
      if (job.status !== 'succeeded')
        throw Error(
          '원본을 읽지 못했습니다. 형식과 원문을 확인하세요. ' +
            (job.error_code || ''),
        )
      progress?.('새 문서와 기존 설계의 연결을 확인하고 있습니다…')
      body = {
        ...target,
        action: 'replace',
        role: command.role,
        source_version_id: file.source_version_id,
        run_id,
      }
    } else body = { ...target, ...command, run_id }
  }
  return read(
    await api.POST('/projects/{project_id}/inspections', { params, body }),
  )
}

export function priority(items: Item[]) {
  const score = (i: Item) =>
    i.ab_state === 'conflict'
      ? 0
      : i.order_state === 'mismatch'
        ? 1
        : i.ab_state === 'mismatch'
          ? 2
          : i.order_state === 'unknown' || i.ab_state === 'unknown'
            ? 3
            : 4
  return [...items].sort(
    (a, b) =>
      score(a) - score(b) || a.entity_id.localeCompare(b.entity_id, 'en'),
  )
}
export const signed = (mm: string | null) =>
  mm == null
    ? '미확인'
    : (mm === '0' || mm.startsWith('-') ? '' : '+') + mm + 'mm'
export const height = (v: Domain['InspectionValue']) =>
  v.raw && v.unit ? v.raw + v.unit : '미확인'
