import { useEffect, useMemo, useRef, useState } from 'react'
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { archivedScene, type Studio } from './api'
import { approvePreview, type CandidateView } from './proposalApi'
import { cancelJob, retryJob } from './sourceApi'
import { GenerationForm } from './GenerationForm'
import { GenerationBasis } from './GenerationBasis'
import {
  AlternativeCommands,
  AlternativeResults,
  ComparisonTable,
  constraintLabel,
} from './GenerationReview'
import {
  compareGeneration,
  generationHistory,
  getGeneration,
  metricNames,
  objectives,
  readComparison,
  reviseAlternative,
  startGeneration,
  type Alternative,
  type GenerationInput,
} from './generationApi'
import type { AlternativeDiff } from './AlternativeOverlay'
import type { Highlight } from './FindingHighlight'
import './generation.css'

export type AlternativeView = CandidateView & {
  differences: AlternativeDiff[]
  area?: number[]
  baseline: boolean
}
const statusLabel = {
  queued: '대기 중',
  running: '탐색 중',
  succeeded: '생성 완료',
  failed: '실패',
  cancelled: '취소됨',
}
function address(
  run: string | null,
  alt: string | null,
  comparison: string | null,
) {
  const url = new URL(location.href)
  for (const [k, v] of [
    ['generation', run],
    ['alternative', alt],
    ['comparison', comparison],
  ] as const) {
    if (v) url.searchParams.set(k, v)
    else url.searchParams.delete(k)
  }
  history.replaceState(history.state, '', url)
}
const param = (key: string) => new URLSearchParams(location.search).get(key)

export function GenerationPanel({
  studio,
  selected,
  busy,
  onView,
  onReviewLoading,
  onFocus,
  onSelect,
  refresh,
}: {
  studio: Studio
  selected: string | null
  busy: boolean
  onView: (v: AlternativeView | null) => void
  onReviewLoading: (pending: boolean) => void
  onFocus: (f: Highlight) => void
  onSelect: (id: string) => void
  refresh: () => Promise<unknown>
}) {
  const project = studio.project.project_id,
    branch = studio.branch.branch_id
  const canFork =
    !studio.project.archived &&
    ['owner', 'editor'].includes(studio.membership.role)
  const editable = canFork && !studio.branch.is_evaluated
  const cache = useQueryClient()
  const [runId, setRunId] = useState(() => param('generation')),
    [choice, setChoice] = useState(() => param('alternative')),
    [comparisonId, setComparisonId] = useState(() => param('comparison'))
  const [weights, setWeights] = useState<Record<string, number>>({
    movement_m: 1,
  })
  const [ack, setAck] = useState(false)
  const [switchingBasis, setSwitchingBasis] = useState(false)
  const [notice, setNotice] = useState('')
  const requestKey = useRef({ input: '', key: '' }),
    approvalKey = useRef({ input: '', key: '' })
  const historyKey = ['generation-history', project, branch]
  const historyQuery = useInfiniteQuery({
    queryKey: historyKey,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => generationHistory(project, branch, pageParam),
    getNextPageParam: (p) => p.next_cursor ?? undefined,
  })
  const runQuery = useQuery({
    queryKey: ['generation', project, runId],
    queryFn: () => getGeneration(project, runId!),
    enabled: !!runId,
    refetchInterval: (q) =>
      q.state.data && ['queued', 'running'].includes(q.state.data.status)
        ? 900
        : false,
  })
  const run = runQuery.data
  const alternatives = run?.alternatives ?? []
  const alt = alternatives.find((a) => a.alternative_id === choice)
  const old =
    !!run &&
    (run.branch_id !== branch ||
      run.freshness === 'stale' ||
      studio.context.review_context_id !== run.review_context_id ||
      studio.branch.branch_version !== run.pins.branch_version)
  const superseded =
    !!alt && alternatives.some((a) => a.parent_id === alt.alternative_id)
  const compareQuery = useQuery({
    queryKey: ['saved-generation-comparison', project, runId, comparisonId],
    queryFn: () => readComparison(project, runId!, comparisonId!),
    enabled: !!runId && !!comparisonId,
    retry: false,
  })
  const comparison = comparisonId
    ? (compareQuery.data ?? null)
    : (run?.comparison ?? null)
  const comparable = comparison
    ? alternatives.filter((a) =>
        comparison.scores.some((s) => s.alternative_id === a.alternative_id),
      )
    : alternatives.filter(
        (a) =>
          !alternatives.some((child) => child.parent_id === a.alternative_id),
      )
  const baselineId = run?.pins.base_context.scene_revision_id
  const baseQuery = useQuery({
    queryKey: ['alternative-scene', project, baselineId],
    queryFn: () => archivedScene(project, baselineId!),
    enabled: !!choice && !!baselineId,
    staleTime: Infinity,
  })
  const candidateId = alt?.preview.candidate_scene_revision_id
  const candidate = useQuery({
    queryKey: ['alternative-scene', project, candidateId],
    queryFn: () => archivedScene(project, candidateId!),
    enabled: !!candidateId,
    staleTime: Infinity,
  })
  const base = baseQuery.data?.scene
  const shown = choice === 'base' ? base : candidate.data?.scene
  const view = useMemo<AlternativeView | null>(() => {
    if (!choice || !base || !run || !shown || (!alt && choice !== 'base'))
      return null
    const changed = new Set(alt?.preview.changed_entity_ids ?? [])
    const before = new Map(
      base.entities
        .filter((e) => changed.has(e.entity_id))
        .map((e) => [e.entity_id, e]),
    )
    const after = new Map(
      shown.entities
        .filter((e) => changed.has(e.entity_id))
        .map((e) => [e.entity_id, e]),
    )
    return {
      scene: shown,
      contextId:
        alt?.preview.candidate_review_context_id ?? run.review_context_id,
      baselineId: run.review_context_id,
      baseline: choice === 'base',
      area: run.request.work_area,
      differences: [...changed].map((id) => ({
        before: before.get(id),
        after: after.get(id),
      })),
    }
  }, [choice, base, run, shown, alt])
  useEffect(() => {
    onView(view)
    return () => onView(null)
  }, [view, onView])
  useEffect(() => {
    onReviewLoading(!!choice && !view)
    return () => onReviewLoading(false)
  }, [choice, view, onReviewLoading])
  useEffect(() => {
    setAck(false)
  }, [choice, runId])
  useEffect(() => {
    if (
      run?.status === 'succeeded' ||
      run?.status === 'failed' ||
      run?.status === 'cancelled'
    )
      void cache.invalidateQueries({
        queryKey: ['generation-history', project, branch],
      })
  }, [run?.status, cache, project, branch])
  const operation = useMutation({
    mutationFn: (f: () => Promise<void>) => f(),
    retry: false,
    onMutate: () => setNotice(''),
  })
  const locked = busy || operation.isPending
  const canApply =
    !!alt &&
    !!view &&
    !locked &&
    editable &&
    !old &&
    !superseded &&
    run?.status === 'succeeded' &&
    alt.constraint_status !== 'violated' &&
    (alt.constraint_status !== 'unknown' || ack)
  function open(
    id: string,
    altId: string | null = null,
    cmp: string | null = null,
  ) {
    setRunId(id)
    setSwitchingBasis(false)
    setChoice(altId)
    setComparisonId(cmp)
    address(id, altId, cmp)
    setAck(false)
  }
  function choose(a: Alternative | 'base' | null) {
    const id = typeof a === 'string' ? a : (a?.alternative_id ?? null)
    setChoice(id)
    address(runId, id, comparisonId)
    setAck(false)
  }
  function generate(body: GenerationInput) {
    operation.mutate(async () => {
      const signature = studio.etag + JSON.stringify(body)
      if (requestKey.current.input !== signature)
        requestKey.current = { input: signature, key: crypto.randomUUID() }
      const job = await startGeneration(studio, body, requestKey.current.key)
      open(job.job_id)
      await cache.invalidateQueries({ queryKey: historyKey })
    })
  }
  function revise(commands: Domain['Command'][]) {
    if (!run || !alt) return
    operation.mutate(async () => {
      const next = await reviseAlternative(
        studio,
        run.generation_run_id,
        alt.alternative_id,
        commands,
      )
      cache.setQueryData(['generation', project, runId], next)
      const oldIds = new Set(alternatives.map((a) => a.alternative_id))
      open(
        next.generation_run_id,
        next.alternatives.find((a) => !oldIds.has(a.alternative_id))
          ?.alternative_id ?? null,
      )
      setNotice(
        '새 후보 버전을 저장했습니다. 이전 비교 결과는 당시 버전으로 열 수 있습니다.',
      )
    })
  }
  function approve() {
    if (!alt || !canApply) return
    operation.mutate(async () => {
      const hash = alt.preview.candidate_sha256
      if (approvalKey.current.input !== hash)
        approvalKey.current = { input: hash, key: crypto.randomUUID() }
      await approvePreview(studio, alt.preview, approvalKey.current.key)
      choose(null)
      await refresh()
      await runQuery.refetch()
      setNotice(
        '승인한 후보를 저장했습니다. 최근 변경 되돌리기에서 이 변경을 취소할 수 있습니다.',
      )
    })
  }
  const errors = [
    historyQuery.error,
    runQuery.error,
    operation.error,
    compareQuery.error,
    baseQuery.error,
    candidate.error,
  ].filter(Boolean)
  return (
    <section
      className="generation-panel"
      id="generation-panel"
      data-testid="generation-panel"
    >
      <h3>공간 대안 생성·비교</h3>
      <details open={!runId}>
        <summary>생성 조건</summary>
        <GenerationBasis
          key={branch + studio.context.review_context_id + (runId ?? '')}
          studio={studio}
          run={run}
          editable={canFork}
          busy={locked}
          onSwitching={setSwitchingBasis}
        >
          <GenerationForm
            key={studio.context.review_context_id}
            studio={studio}
            selected={selected}
            disabled={locked || !editable}
            submit={generate}
          />
        </GenerationBasis>
      </details>
      <label>
        저장된 생성 실행
        <select
          value={runId ?? ''}
          onChange={(e) => {
            if (e.target.value) open(e.target.value)
          }}
        >
          <option value="">선택하세요</option>
          {runId &&
            !historyQuery.data?.pages.some((p) =>
              p.items.some((r) => r.generation_run_id === runId),
            ) && <option value={runId}>{runId}</option>}
          {historyQuery.data?.pages
            .flatMap((p) => p.items)
            .map((r) => (
              <option key={r.generation_run_id} value={r.generation_run_id}>
                {statusLabel[r.status]} · v{r.branch_version} ·{' '}
                {r.generation_run_id}
              </option>
            ))}
        </select>
      </label>
      {historyQuery.hasNextPage && (
        <button onClick={() => void historyQuery.fetchNextPage()}>
          이전 실행 더 보기
        </button>
      )}
      {errors.map((e, i) => (
        <p role="alert" key={i}>
          {e!.message}
        </p>
      ))}
      {runId && runQuery.isPending && (
        <p role="status">버전이 고정된 생성 결과를 불러오는 중입니다.</p>
      )}
      {notice && <p role="status">{notice}</p>}
      {run && !switchingBasis && (
        <div
          data-testid="generation-result"
          data-run={run.generation_run_id}
          data-status={run.status}
        >
          <p>
            <strong>{statusLabel[run.status]}</strong> · v
            {run.pins.branch_version} · {old ? '과거 기준' : '현재 기준'} ·{' '}
            {run.alternatives.length}개 후보 버전
          </p>
          {old && (
            <p>
              기준 장면 또는 업무 기준이 달라졌습니다. 현재 기준으로 다시
              생성하세요.
            </p>
          )}
          {!!run.attempt_history?.length && (
            <details>
              <summary>실행·취소·재시도 기록</summary>
              <ul>
                {run.attempt_history.map((event, i) => (
                  <li key={i}>
                    {new Date(event.recorded_at).toLocaleString('ko-KR')} · 시도{' '}
                    {event.attempt} ·{' '}
                    {event.status === 'expired'
                      ? '임대 만료'
                      : statusLabel[event.status]}{' '}
                    {event.error_code ?? ''}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {editable &&
            ['queued', 'running', 'failed', 'cancelled'].includes(
              run.status,
            ) && (
              <button
                disabled={locked}
                onClick={() =>
                  operation.mutate(async () => {
                    const retry = ['failed', 'cancelled'].includes(run.status)
                    const j = await (retry ? retryJob : cancelJob)(
                      project,
                      run.generation_run_id,
                    )
                    open(j.job_id)
                    await runQuery.refetch()
                  })
                }
              >
                {['failed', 'cancelled'].includes(run.status)
                  ? '탐색 재시도'
                  : '탐색 취소'}
              </button>
            )}
          <details>
            <summary>고정된 검토 기준·입력 해시</summary>
            <p>
              알고리즘 {run.pins.algorithm_version} · 시드 {run.request.seed} ·
              범위{' '}
              {run.request.work_area
                ? '[' + run.request.work_area.join(', ') + '] m'
                : '장면 전체'}
              {run.request.work_area_entity_id &&
                ' · 구역 객체 ' + run.request.work_area_entity_id}
            </p>
            <dl>
              {Object.entries(run.pins.base_context).map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
            <p>
              업무 기준 {run.pins.impact_basis_version_id ?? '미확인'} · 관계{' '}
              {run.pins.graph_version_id ?? '미확인'} · 경제 입력{' '}
              {run.pins.input_version_id ?? '미확인'}
            </p>
            <p>장면 SHA-256 {run.pins.base_scene_sha256}</p>
            <pre>
              {JSON.stringify(
                {
                  fingerprint: run.fingerprint,
                  cad_sources: run.pins.cad_sources,
                  cad_bundles: run.pins.cad_bundles,
                  cad_conversions: run.pins.cad_conversions,
                  cad_calibrations: run.pins.cad_calibrations,
                },
                null,
                2,
              )}
            </pre>
          </details>
          {run.warnings.map((s, i) => (
            <p key={i}>{s}</p>
          ))}
          {run.unmet_requirement_ids.length > 0 && (
            <p>미충족 요구 · {run.unmet_requirement_ids.join(', ')}</p>
          )}
          {run.status === 'succeeded' && !alternatives.length && (
            <p>
              탐색 범위에서 적용 가능한 후보를 찾지 못했습니다. 작업 구역과 유지
              조건을 검토하세요.
            </p>
          )}
          {!!alternatives.length && (
            <>
              <div className="gen-inline">
                <button
                  aria-pressed={choice === 'base'}
                  onClick={() => choose('base')}
                >
                  고정 기준안 보기
                </button>
                {alternatives.map((a, i) => (
                  <button
                    key={a.alternative_id}
                    data-alternative={a.alternative_id}
                    aria-pressed={choice === a.alternative_id}
                    onClick={() => choose(a)}
                  >
                    안 {i + 1} ·{' '}
                    {objectives[a.objective_profile_id] ??
                      a.objective_profile_id}
                    {a.parent_id ? ' (수정)' : ''}
                  </button>
                ))}
                {choice && (
                  <button onClick={() => choose(null)}>
                    현재 저장 장면 보기
                  </button>
                )}
              </div>
              <ComparisonTable
                alternatives={comparable}
                comparison={comparison}
                select={choose}
              />
              <details>
                <summary>비교 가중치와 정규화 기준</summary>
                <p>
                  값 x와 기준 s를 사용해 z = 0.5 + 0.5 × x / (|x| + s)로 단위를
                  맞춥니다. 최대화 지표는 z, 최소화 지표는 1 − z를 사용하며
                  점수는 선택한 지표의 가중평균입니다.
                </p>
                <div className="gen-grid">
                  {Object.entries(metricNames).map(([id, label]) => (
                    <label key={id}>
                      {label}
                      <input
                        aria-label={label + ' 가중치'}
                        type="number"
                        step="any"
                        min="0"
                        value={weights[id] ?? 0}
                        onChange={(e) =>
                          setWeights({
                            ...weights,
                            [id]: Math.max(0, e.target.valueAsNumber || 0),
                          })
                        }
                      />
                    </label>
                  ))}
                </div>
                <button
                  disabled={
                    locked ||
                    !editable ||
                    !Object.values(weights).some((w) => w > 0)
                  }
                  onClick={() =>
                    operation.mutate(async () => {
                      const c = await compareGeneration(
                        project,
                        run.generation_run_id,
                        Object.fromEntries(
                          Object.entries(weights).filter(([, v]) => v > 0),
                        ),
                      )
                      cache.setQueryData(
                        [
                          'saved-generation-comparison',
                          project,
                          runId,
                          c.comparison_id,
                        ],
                        c,
                      )
                      setComparisonId(c.comparison_id)
                      void runQuery.refetch()
                      address(runId, choice, c.comparison_id)
                    })
                  }
                >
                  같은 후보 다시 평가
                </button>
                {comparison && (
                  <>
                    <label>
                      저장된 비교 버전
                      <select
                        value={comparison.comparison_id}
                        onChange={(e) => {
                          setComparisonId(e.target.value)
                          address(runId, choice, e.target.value)
                        }}
                      >
                        {(run.comparison_ids ?? [comparison.comparison_id]).map(
                          (id, i) => (
                            <option key={id} value={id}>
                              {i + 1} · {id}
                            </option>
                          ),
                        )}
                      </select>
                    </label>
                    <p>비교 ID {comparison.comparison_id}</p>
                    <ul>
                      {Object.entries(comparison.scales).map(([key, s]) => (
                        <li key={key}>
                          {metricNames[key] ?? key} ·{' '}
                          {s.direction === 'min' ? '최소화' : '최대화'} · 정규화
                          기준 {s.scale} {s.unit} · 가중치{' '}
                          {comparison.weights[key] ?? 0}
                        </li>
                      ))}
                    </ul>
                    <a
                      href={
                        '?' +
                        new URLSearchParams({
                          project,
                          branch,
                          generation: run.generation_run_id,
                          comparison: comparison.comparison_id,
                        })
                      }
                    >
                      이 비교 버전 링크
                    </a>
                  </>
                )}
              </details>
            </>
          )}
          {alt && (
            <div
              data-testid="selected-alternative"
              data-id={alt.alternative_id}
            >
              <p>
                <strong>{constraintLabel[alt.constraint_status]}</strong> ·{' '}
                {superseded
                  ? '새 수정본 있음 · 이전 평가'
                  : (objectives[alt.objective_profile_id] ??
                    alt.objective_profile_id)}
              </p>
              {alt.warnings.map((s, i) => (
                <p key={i}>{s}</p>
              ))}
              {alt.unmet_requirement_ids.length > 0 && (
                <p>미충족 요구 · {alt.unmet_requirement_ids.join(', ')}</p>
              )}
              <AlternativeCommands
                key={'commands-' + alt.alternative_id}
                alternative={alt}
                disabled={locked || !editable || old || superseded}
                revise={revise}
                focus={onSelect}
              />
              <AlternativeResults
                key={'analysis-' + alt.alternative_id}
                alternative={alt}
                project={project}
                onFocus={onFocus}
              />
              {alt.constraint_status === 'unknown' && (
                <label>
                  <input
                    type="checkbox"
                    checked={ack}
                    onChange={(e) => setAck(e.target.checked)}
                  />
                  미확인 조건 및 필요한 자료를 검토했습니다.
                </label>
              )}
              <button
                className="action primary"
                disabled={!canApply}
                onClick={approve}
              >
                이 후보 승인 및 저장
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
