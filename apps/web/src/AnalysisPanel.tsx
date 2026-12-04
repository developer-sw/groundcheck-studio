import { useEffect, useRef, useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, read, type Studio } from './api'
import { job as getJob } from './requirementsApi'
import * as analysis from './analysisApi'
import { AnalysisIssues, type IssueOrigin } from './AnalysisIssues'
import { CheckResults, Quantities } from './AnalysisResults'
import { RulePackEditor } from './RulePackEditor'
import './analysis.css'

function queryParam(name: string) {
  return new URL(location.href).searchParams.get(name)
}
function storeQuery(name: string, value: string | null) {
  const url = new URL(location.href)
  if (value) url.searchParams.set(name, value)
  else url.searchParams.delete(name)
  history.replaceState(history.state, '', url)
}
const runStatus = {
  queued: '대기',
  running: '계산 중',
  succeeded: '완료',
  failed: '실패',
  cancelled: '취소됨',
}
function useRunAction(
  project: string,
  branch: string,
  kind: 'checks' | 'quantities',
  target: string,
  baseline: string | null,
) {
  const client = useQueryClient()
  const jobParam = kind === 'checks' ? 'checkJob' : 'quantityJob'
  const runParam = kind === 'checks' ? 'checkRun' : 'quantityRun'
  const [jobId, setJobId] = useState(() => queryParam(jobParam))
  const [runId, setRunId] = useState(() => queryParam(runParam))
  const completed = useRef<string | null>(null)
  const mutation = useMutation({
    mutationFn: (body: Domain['CreateCheck']) =>
      analysis.run(project, kind, body),
    onSuccess: (job) => {
      client.setQueryData(['analysis-job', project, job.job_id], job)
      completed.current = null
      storeQuery(jobParam, job.job_id)
      setJobId(job.job_id)
    },
    retry: false,
  })
  const job = useQuery({
    queryKey: ['analysis-job', project, jobId],
    queryFn: () => getJob(project, jobId!),
    enabled: !!jobId,
    retry: false,
    refetchInterval: ({ state }) =>
      state.data && ['queued', 'running'].includes(state.data.status)
        ? 600
        : false,
  })
  const jobData = job.data
  function select(id: string) {
    setRunId(id)
    storeQuery(runParam, id)
  }
  useEffect(() => {
    if (
      jobData?.status === 'succeeded' &&
      jobData.result_id &&
      completed.current !== jobData.job_id
    ) {
      completed.current = jobData.job_id
      // Complete against the original inputs. Refetch history without changing
      // the context, comparison pair or historical run the reviewer is viewing.
      void client.invalidateQueries({
        queryKey: ['analysis-history', project, branch, kind],
      })
    }
  }, [jobData, client, branch, kind, project])
  return {
    start: () => {
      storeQuery(runParam, null)
      setRunId(null)
      mutation.mutate({
        review_context_id: target,
        branch_id: branch,
        ...(baseline ? { baseline_review_context_id: baseline } : {}),
      })
    },
    pending:
      mutation.isPending ||
      (!!jobId &&
        (job.isPending ||
          (!!jobData && ['queued', 'running'].includes(jobData.status)))),
    error: mutation.error?.message ?? job.error?.message ?? jobData?.error_code,
    job: jobData,
    runId,
    select,
  }
}
export function AnalysisPanel({
  studio,
  target,
  onFocus,
  onSelect,
  refresh,
}: {
  studio: Studio
  target: { contextId: string; sceneId: string; baselineId?: string }
  onFocus: (finding: analysis.Finding) => void
  onSelect: (id: string) => void
  refresh: () => Promise<unknown>
}) {
  const { project_id: project, branch_id: branch } = studio.branch
  const branchContext = studio.context.review_context_id
  const candidate = branchContext !== target.contextId
  const canRun = studio.membership.role !== 'viewer' && !studio.project.archived
  const canSetRules =
    ['owner', 'editor'].includes(studio.membership.role) &&
    !studio.project.archived &&
    !candidate
  const [tab, setTab] = useState<'checks' | 'quantities' | 'issues' | 'rules'>(
    () =>
      queryParam('quantityRun') && !queryParam('checkRun')
        ? 'quantities'
        : 'checks',
  )
  const [origin, setOrigin] = useState<IssueOrigin | null>(null)
  const [pickedBase, setPickedBase] = useState<{
    target: string
    value: string
  } | null>(null)
  const histories = useQuery({
    queryKey: [
      'analysis-history',
      project,
      branch,
      'checks',
      branchContext,
      target.contextId,
    ],
    queryFn: () => analysis.checks(project, branch),
    retry: false,
  })
  const quantities = useQuery({
    queryKey: [
      'analysis-history',
      project,
      branch,
      'quantities',
      branchContext,
      target.contextId,
    ],
    queryFn: () => analysis.takeoffs(project, branch),
    retry: false,
  })
  const issues = useQuery({
    queryKey: ['analysis-issues', project, branch],
    queryFn: () => analysis.issues(project, branch),
    retry: false,
  })
  const rules = useQuery({
    queryKey: [
      'analysis-rule-pack',
      project,
      studio.context.rule_pack_version_id,
    ],
    queryFn: () => analysis.pack(project, studio.context.rule_pack_version_id),
    retry: false,
    staleTime: Infinity,
  })
  const prior = useQuery({
    queryKey: [
      'analysis-previous-change',
      project,
      studio.latest?.change_set_id,
    ],
    queryFn: () =>
      api
        .GET('/projects/{project_id}/change-sets/{change_set_id}', {
          params: {
            path: {
              project_id: project,
              change_set_id: studio.latest!.change_set_id,
            },
          },
        })
        .then(read),
    enabled: !!studio.latest,
    staleTime: Infinity,
    retry: false,
  })
  const base =
    pickedBase?.target === target.contextId
      ? pickedBase.value || null
      : (target.baselineId ?? null)
  const contexts = new Set([
    branchContext,
    target.contextId,
    ...[target.baselineId, base, prior.data?.base_review_context_id].filter(
      (id): id is string => !!id,
    ),
  ])
  for (const r of [...(histories.data ?? []), ...(quantities.data ?? [])]) {
    contexts.add(r.review_context_id)
    if (r.baseline_review_context_id) contexts.add(r.baseline_review_context_id)
  }
  const checkAction = useRunAction(
    project,
    branch,
    'checks',
    target.contextId,
    base,
  )
  const quantityAction = useRunAction(
    project,
    branch,
    'quantities',
    target.contextId,
    base,
  )
  const matches = (r: analysis.Check | analysis.Takeoff) =>
    r.review_context_id === target.contextId &&
    (r.baseline_review_context_id ?? null) === base
  const matchingChecks = histories.data?.filter(matches) ?? []
  const matchingQuantities = quantities.data?.filter(matches) ?? []
  const checkId =
    checkAction.runId ??
    matchingChecks.find((r) => r.check_run_id === checkAction.job?.result_id)
      ?.check_run_id ??
    matchingChecks[0]?.check_run_id
  const quantityId =
    quantityAction.runId ??
    matchingQuantities.find(
      (r) => r.quantity_run_id === quantityAction.job?.result_id,
    )?.quantity_run_id ??
    matchingQuantities[0]?.quantity_run_id
  const check = useQuery({
    queryKey: [
      'analysis-check',
      project,
      checkId,
      branchContext,
      target.contextId,
    ],
    queryFn: () => analysis.check(project, checkId!),
    enabled: !!checkId,
    refetchInterval: ({ state }) =>
      state.data?.freshness === 'candidate' ? 5000 : false,
    retry: false,
  })
  const quantity = useQuery({
    queryKey: [
      'analysis-quantity',
      project,
      quantityId,
      branchContext,
      target.contextId,
    ],
    queryFn: () => analysis.takeoff(project, quantityId!),
    enabled: !!quantityId,
    refetchInterval: ({ state }) =>
      state.data?.freshness === 'candidate' ? 5000 : false,
    retry: false,
  })
  const version = check.data?.context?.requirement_set_version_id
  const requirements = useQuery({
    queryKey: ['analysis-requirements', project, version],
    queryFn: () =>
      api
        .GET(
          '/projects/{project_id}/requirement-sets/{requirement_set_version_id}',
          {
            params: {
              path: {
                project_id: project,
                requirement_set_version_id: version!,
              },
            },
          },
        )
        .then(read),
    enabled: !!version,
    staleTime: Infinity,
    retry: false,
  })
  function runCheck() {
    setTab('checks')
    checkAction.start()
  }
  function runQuantity() {
    setTab('quantities')
    quantityAction.start()
  }
  return (
    <section
      id="analysis-panel"
      className="analysis-panel"
      data-testid="analysis-panel"
      data-context-id={target.contextId}
      data-baseline-context-id={base ?? ''}
      data-scene-revision-id={target.sceneId}
    >
      <header className="analysis-heading">
        <h2>검사·수량</h2>
        <span>
          {candidate ? '승인 전 후보 장면' : '현재 저장 장면'} · v
          {studio.branch.branch_version}
        </span>
      </header>
      <div className="analysis-actions">
        <label>
          비교 기준{' '}
          <select
            aria-label="비교 기준"
            value={base ?? ''}
            onChange={(e) =>
              setPickedBase({ target: target.contextId, value: e.target.value })
            }
          >
            <option value="">비교 없이 산출</option>
            {[...contexts].map((id) => (
              <option key={id} value={id}>
                {id === target.baselineId
                  ? '제안 전'
                  : id === branchContext
                    ? '현재 저장'
                    : id === target.contextId
                      ? '화면 기준'
                      : '저장 기준'}{' '}
                · {id}
              </option>
            ))}
          </select>
        </label>
        <button
          className="action primary"
          disabled={!canRun || checkAction.pending}
          onClick={runCheck}
        >
          검사 실행
        </button>
        <button
          className="action"
          disabled={!canRun || quantityAction.pending}
          onClick={runQuantity}
        >
          수량 산출
        </button>
      </div>
      {checkAction.job && (
        <p
          role="status"
          data-testid="check-job"
          data-status={checkAction.job.status}
        >
          검사 {runStatus[checkAction.job.status]} ·{' '}
          {checkAction.job.progress_stage}
        </p>
      )}
      {quantityAction.job && (
        <p
          role="status"
          data-testid="quantity-job"
          data-status={quantityAction.job.status}
        >
          수량 {runStatus[quantityAction.job.status]} ·{' '}
          {quantityAction.job.progress_stage}
        </p>
      )}
      {[
        checkAction.error,
        quantityAction.error,
        histories.error?.message,
        quantities.error?.message,
        issues.error?.message,
        check.error?.message,
        quantity.error?.message,
        rules.error?.message,
        requirements.error?.message,
      ]
        .filter(Boolean)
        .map((err, i) => (
          <p key={i} role="alert">
            {err}
          </p>
        ))}
      <nav className="analysis-tabs" aria-label="검토 항목">
        {(
          [
            ['checks', '검사 결과'],
            ['quantities', '수량 결과'],
            ['issues', '검토 이슈'],
            ['rules', '적용 규칙'],
          ] as const
        ).map(([value, label]) => (
          <button
            type="button"
            key={value}
            aria-pressed={tab === value}
            onClick={() => setTab(value)}
          >
            {label}
          </button>
        ))}
      </nav>
      {tab === 'checks' && (
        <>
          <label>
            검사 이력{' '}
            <select
              aria-label="검사 이력"
              value={checkId ?? ''}
              onChange={(e) => checkAction.select(e.target.value)}
            >
              {!checkId && <option value="">선택한 기준의 검사 없음</option>}
              {checkId &&
                !histories.data?.some((r) => r.check_run_id === checkId) && (
                  <option value={checkId}>{checkId}</option>
                )}
              {histories.data?.map((r) => (
                <option key={r.check_run_id} value={r.check_run_id}>
                  {r.freshness} · {r.check_run_id}
                </option>
              ))}
            </select>
          </label>
          {check.data && (
            <CheckResults
              project={project}
              run={check.data}
              active={target.contextId}
              focus={onFocus}
              requirements={requirements.data?.requirements ?? []}
              makeIssue={
                canRun
                  ? (finding) => {
                      setOrigin({ run: check.data!, finding })
                      setTab('issues')
                    }
                  : undefined
              }
            />
          )}
        </>
      )}
      {tab === 'quantities' && (
        <>
          <label>
            수량 이력{' '}
            <select
              aria-label="수량 이력"
              value={quantityId ?? ''}
              onChange={(e) => quantityAction.select(e.target.value)}
            >
              {!quantityId && (
                <option value="">선택한 기준의 수량 산출 없음</option>
              )}
              {quantityId &&
                !quantities.data?.some(
                  (r) => r.quantity_run_id === quantityId,
                ) && <option value={quantityId}>{quantityId}</option>}
              {quantities.data?.map((r) => (
                <option key={r.quantity_run_id} value={r.quantity_run_id}>
                  {r.freshness} · {r.quantity_run_id}
                </option>
              ))}
            </select>
          </label>
          {quantity.data && (
            <Quantities
              project={project}
              run={quantity.data}
              active={target.contextId}
              select={onSelect}
            />
          )}
        </>
      )}
      {tab === 'issues' && (
        <AnalysisIssues
          studio={studio}
          items={issues.data ?? []}
          origin={origin}
          onClose={() => setOrigin(null)}
          refresh={issues.refetch}
          onOpenRun={(id) => {
            checkAction.select(id)
            setTab('checks')
          }}
        />
      )}
      {tab === 'rules' && rules.data && (
        <RulePackEditor
          key={rules.data.rule_pack_version_id}
          studio={studio}
          pack={rules.data}
          onSaved={refresh}
          readOnly={!canSetRules}
        />
      )}
    </section>
  )
}
