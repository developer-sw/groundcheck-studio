import { useRef, useState } from 'react'
import { AiProvider, AiUsage } from './AiExecution'
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { loadStudio, StudioError } from './api'
import { Brand, ProjectSettings, projectURL, roles } from './Projects'
import { sourcesURL } from './SourcesScreen'
import { sources as sourceList, type Source } from './sourceApi'
import * as req from './requirementsApi'
import { CandidateCard, ReadRequirement, actions } from './RequirementReview'
import { ConflictIssues } from './ReviewedConflicts'
import './requirements.css'

export function requirementsURL(
  project: string,
  run?: string | null,
  version?: string | null,
) {
  const params = new URLSearchParams({ project, view: 'requirements' })
  if (run) params.set('run', run)
  if (version) params.set('version', version)
  return '?' + params
}
const modes: Record<req.Mode, string> = {
  live: '라이브 AI',
  replay: '저장된 결과 재생',
  manual: '수동 검수',
}
const jobStates = {
  queued: '대기',
  running: '처리 중',
  succeeded: '완료',
  failed: '실패',
  cancelled: '취소',
}
const codeMessages: Record<string, string> = {
  SOURCE_REIMPORT_REQUIRED:
    '자료 반입에서 해당 원본의 새 반입 작업을 실행한 뒤, 갱신된 원문 위치로 다시 추출하세요.',
  SOURCE_POLICY_DENIED:
    '프로젝트와 선택 원본의 외부 AI 사용 정책을 확인하세요.',
  EXTERNAL_AI_DENIED:
    '이 입력으로 외부 AI를 호출하려면 프로젝트와 각 원본 버전 모두 외부 AI 사용을 허용해야 합니다.',
  AI_NOT_CONFIGURED: '라이브 AI 키 또는 모델이 설정되지 않았습니다.',
  AI_TIMEOUT: '라이브 AI 응답 시간이 초과되었습니다.',
  AI_INVALID_OUTPUT:
    'AI 응답의 구조를 확인할 수 없어 후보를 저장하지 않았습니다.',
  AI_AUTH_FAILED: '라이브 AI 인증 정보를 확인하세요.',
  AI_RATE_LIMITED: '라이브 AI 호출 한도에 도달했습니다.',
  REVIEW_NOTE_REQUIRED:
    '수정·충돌·확인 질문에 대한 판단 또는 보류·거절 사유를 기록하세요.',
  REVIEW_CONFLICT: '다른 검수자가 결정을 변경했습니다. 최신 기록을 검토하세요.',
  APPROVAL_REQUIRED:
    '승인 결정이 변경되었습니다. 최신 승인 요구를 다시 선택하세요.',
  REQUIREMENT_CONFLICT:
    '같은 대상에 충돌하는 요구가 있습니다. 기존 요구의 대체 여부를 검토하세요.',
  SOURCE_MANIFEST_REQUIRED:
    '자료 반입 화면에서 검토한 원본 버전을 활성화하세요.',
}
function issue(message: string) {
  return [
    Object.entries(codeMessages).find(([code]) => message.includes(code))?.[1],
    message,
  ]
    .filter(Boolean)
    .join(' · ')
}
function pending(job?: Domain['Job']) {
  return job?.status === 'queued' || job?.status === 'running'
}
type Task = (work: () => Promise<void>) => void

function Published({
  project,
  version,
  sources,
  active,
}: {
  project: string
  version: req.RequirementSet
  sources: Source[]
  active: boolean
}) {
  const decisions = useQueries({
    queries: (version.review_ids ?? []).map((id) => ({
      queryKey: ['requirement-decision', project, id],
      queryFn: () => req.decision(project, id),
      retry: false,
      staleTime: Infinity,
    })),
  })
  return (
    <section
      className="req-published"
      data-testid="published-version"
      data-version-id={version.requirement_set_version_id}
    >
      <div className="req-version-id">
        <b>{active ? '현재 적용 버전' : '과거 버전'}</b>{' '}
        <code>{version.requirement_set_version_id}</code>
      </div>
      {version.reason && (
        <p>
          <strong>발행 사유</strong> {version.reason} · {version.reviewer_id}
        </p>
      )}
      {version.previous_set_version_id && (
        <small>
          이전 버전 <code>{version.previous_set_version_id}</code>
        </small>
      )}
      {version.requirements.length ? (
        version.requirements.map((r) => (
          <div className="req-archive-item" key={r.requirement_id}>
            <ReadRequirement project={project} item={r} sources={sources} />
          </div>
        ))
      ) : (
        <p>확정된 요구사항이 없습니다.</p>
      )}
      {decisions.length > 0 && (
        <details>
          <summary>이 버전의 검토 기록 ({decisions.length})</summary>
          {decisions.map((r, i) => (
            <div key={version.review_ids?.[i]} className="req-archive-item">
              {r.error ? (
                <p role="alert">
                  {r.error.message}{' '}
                  <button onClick={() => void r.refetch()}>다시 조회</button>
                </p>
              ) : r.data ? (
                <>
                  <strong>
                    {actions[r.data.action]} · {r.data.reviewer_id}
                  </strong>
                  <p>{r.data.note}</p>
                  <small>
                    {new Date(r.data.reviewed_at).toLocaleString('ko-KR')}
                  </small>
                  <ReadRequirement
                    project={project}
                    sources={sources}
                    item={r.data.requirement}
                  />
                </>
              ) : (
                <p>검토 기록 불러오는 중</p>
              )}
            </div>
          ))}
        </details>
      )}
    </section>
  )
}

export function RequirementsScreen({ project }: { project: string }) {
  const client = useQueryClient()
  const [mode, setMode] = useState<req.Mode>('live'),
    [instructions, setInstructions] = useState(''),
    [chosen, setChosen] = useState<string[]>([])
  const [runId, setRunId] = useState<string | null>(() =>
    new URL(location.href).searchParams.get('run'),
  )
  const [versionId, setVersionId] = useState<string | null>(() =>
      new URL(location.href).searchParams.get('version'),
    ),
    [settings, setSettings] = useState(false)
  const [chosenReviews, setChosenReviews] = useState<req.Decision[]>([]),
    [reason, setReason] = useState('')
  const [error, setError] = useState(''),
    [message, setMessage] = useState(''),
    [busy, setBusy] = useState(false)
  const inflight = useRef(false)
  const studio = useQuery({
    queryKey: ['studio', project, 'branch_main'],
    queryFn: () => loadStudio(project),
    retry: false,
  })
  const available = useQuery({
    queryKey: ['sources', project],
    queryFn: () => sourceList({ project_id: project }),
    retry: false,
  })
  const runs = useQuery({
    queryKey: ['requirement-jobs', project],
    queryFn: () => req.jobs(project),
    retry: false,
    refetchInterval: (q) =>
      q.state.data?.some((j) => pending(j)) ? 1200 : false,
  })
  const sets = useQuery({
    queryKey: ['requirement-sets', project],
    queryFn: () => req.versions(project),
    retry: false,
  })
  const selectedId = runId ?? runs.data?.[0]?.job_id
  const job = useQuery({
    queryKey: ['requirement-job', project, selectedId],
    queryFn: () => req.job(project, selectedId!),
    enabled: !!selectedId,
    retry: false,
    refetchInterval: (q) => (pending(q.state.data) ? 800 : false),
  })
  const record = job.data
  const resultId = record?.status === 'succeeded' ? record.result_id : null
  const result = useQuery({
    queryKey: ['requirement-result', project, resultId],
    queryFn: () => req.run(project, resultId!),
    enabled: !!resultId,
    retry: false,
  })
  const queries = useQueries({
    queries: (result.data?.requirement_candidate_ids ?? []).map((id) => ({
      queryKey: ['requirement-candidate', project, id],
      queryFn: () => req.candidate(project, id),
      retry: false,
    })),
  })
  const candidates = queries.flatMap((r) => (r.data ? [r.data] : []))
  const snapshot = studio.data
  const currentSetId = snapshot?.context.requirement_set_version_id
  const current = sets.data?.find(
    (s) => s.requirement_set_version_id === currentSetId,
  )
  const historical = sets.data?.find(
    (s) => s.requirement_set_version_id === (versionId ?? currentSetId),
  )
  const stale =
    !!record && record.review_context_id !== snapshot?.context.review_context_id
  const writable = !!snapshot && !studio.error && !snapshot.project.archived
  const canStart = writable && snapshot.membership.role !== 'viewer'
  const canReview =
    writable && ['owner', 'reviewer'].includes(snapshot.membership.role)
  const decisions = chosenReviews.filter((d) => {
    const visible = candidates.find(
      (c) => c.requirement_candidate_id === d.requirement_candidate_id,
    )
    return (
      d.base_review_context_id === snapshot?.context.review_context_id &&
      (!visible || visible.review?.review_id === d.review_id)
    )
  })
  const sources = available.data ?? []
  const basket = useQuery({
    queryKey: [
      'requirement-set-preview',
      project,
      snapshot?.context.review_context_id,
      decisions.map((d) => d.review_id),
    ],
    queryFn: ({ signal }) => req.previewSet(snapshot!, decisions, signal),
    enabled: canReview && !!snapshot && decisions.length > 0,
    retry: false,
  })
  const forbidden =
    studio.error instanceof StudioError &&
    [401, 403, 404].includes(studio.error.status)
  const readError =
    studio.error ??
    available.error ??
    runs.error ??
    sets.error ??
    job.error ??
    result.error ??
    queries.find((q) => q.error)?.error
  function openRun(id: string) {
    setRunId(id)
    history.replaceState(null, '', requirementsURL(project, id, versionId))
  }
  function openVersion(id: string) {
    setVersionId(id)
    history.replaceState(null, '', requirementsURL(project, selectedId, id))
  }
  async function refresh() {
    await Promise.all([
      studio.refetch(),
      available.refetch(),
      runs.refetch(),
      sets.refetch(),
      ...(selectedId ? [job.refetch()] : []),
      ...(resultId ? [result.refetch()] : []),
      ...queries.map((q) => q.refetch()),
    ])
  }
  const task: Task = async (work) => {
    if (inflight.current) return
    inflight.current = true
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await work()
    } catch (err) {
      setError(issue(err instanceof Error ? err.message : '작업 실패'))
      await refresh()
    } finally {
      inflight.current = false
      setBusy(false)
    }
  }
  function startRun(nextMode: req.Mode, ids: string[], hints: string | null) {
    if (!canStart || !snapshot || !ids.length) return
    task(async () => {
      const created = await req.start(project, {
        base_review_context_id: snapshot.context.review_context_id,
        source_version_ids: ids,
        instructions: hints?.trim() || null,
        mode: nextMode,
      })
      client.setQueryData(['requirement-job', project, created.job_id], created)
      openRun(created.job_id)
      setChosen(ids)
      setMode(nextMode)
      setInstructions(hints ?? '')
      await runs.refetch()
    })
  }
  function choose(d: req.Decision, include: boolean) {
    setChosenReviews((prev) => [
      ...prev.filter(
        (v) => v.requirement_candidate_id !== d.requirement_candidate_id,
      ),
      ...(include ? [d] : []),
    ])
  }
  return (
    <>
      <Brand>
        <a className="back-projects" href={projectURL(project)}>
          배치 스튜디오
        </a>
      </Brand>
      <main className="requirements-screen">
        <div className="project-heading">
          <div>
            <div className="project-path">
              프로젝트 <span>/</span> {snapshot?.project.name ?? project}
            </div>
            <h1>요구사항 검수</h1>
          </div>
          {snapshot && !forbidden && (
            <div className="branch">
              {roles[snapshot.membership.role]}{' '}
              {snapshot.membership.role === 'owner' && (
                <button
                  className="action"
                  aria-expanded={settings}
                  onClick={() => setSettings(!settings)}
                >
                  프로젝트 권한
                </button>
              )}
            </div>
          )}
        </div>
        {settings && snapshot && !forbidden && (
          <ProjectSettings data={snapshot} refresh={studio.refetch} />
        )}
        {(error || readError) && (
          <div className="alert" role="alert">
            <span>{error || issue(readError?.message ?? '조회 실패')}</span>
            <button
              onClick={() => {
                setError('')
                void refresh()
              }}
            >
              다시 조회
            </button>
          </div>
        )}
        {message && (
          <p className="req-saved" role="status">
            {message}
          </p>
        )}
        {!forbidden && snapshot && (
          <div className="req-layout">
            <aside className="req-sidebar">
              <section className="req-section">
                <h2>추출 입력</h2>
                <fieldset className="req-sources" disabled={!canStart || busy}>
                  <legend>원본 버전 선택</legend>
                  {sources.map((s) => (
                    <label className="req-check" key={s.source_version_id}>
                      <input
                        type="checkbox"
                        data-source-id={s.source_version_id}
                        checked={chosen.includes(s.source_version_id)}
                        onChange={(e) =>
                          setChosen((prev) =>
                            e.target.checked
                              ? [...prev, s.source_version_id]
                              : prev.filter((i) => i !== s.source_version_id),
                          )
                        }
                      />
                      <span>
                        {s.name}
                        <small>
                          {s.kind.toUpperCase()} · {s.revision_label} ·{' '}
                          {s.synthetic ? '합성' : '업로드'}
                        </small>
                      </span>
                    </label>
                  ))}
                  {!sources.length && !available.isLoading && (
                    <p>자료 반입 화면에서 원본을 등록하세요.</p>
                  )}
                </fieldset>
                <label>
                  추출 방식
                  <select
                    aria-label="추출 방식"
                    value={mode}
                    disabled={!canStart || busy}
                    onChange={(e) => setMode(e.target.value as req.Mode)}
                  >
                    {Object.entries(modes).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
                {mode === 'live' && <AiProvider project={project} />}
                {mode === 'live' && (
                  <small>
                    선택한 원본의 텍스트를 구성된 외부 AI로 전송합니다.
                    프로젝트와 원본의 사용 정책이 적용됩니다.
                  </small>
                )}
                {mode === 'replay' && (
                  <small>지원되는 합성 원본의 저장된 결과를 재생합니다.</small>
                )}
                {mode === 'manual' && (
                  <small>원문 근거에서 검수할 초안을 생성합니다.</small>
                )}
                <label>
                  추출 지시
                  <textarea
                    aria-label="추출 지시"
                    disabled={!canStart || busy}
                    value={instructions}
                    onChange={(e) => setInstructions(e.target.value)}
                    placeholder="집중해서 검토할 범위 (선택)"
                  />
                </label>
                {canStart ? (
                  <button
                    className="action primary"
                    disabled={busy || !chosen.length}
                    onClick={() => startRun(mode, chosen, instructions)}
                  >
                    추출 시작
                  </button>
                ) : (
                  <p>현재 권한은 조회 전용입니다.</p>
                )}
              </section>
              <section className="req-section">
                <h2>실행 기록</h2>
                {record && (
                  <AiUsage
                    project={project}
                    job={record.job_id}
                    status={record.status}
                    canCancel={canStart}
                  />
                )}
                <label>
                  추출 실행 선택
                  <select
                    aria-label="추출 실행 선택"
                    value={selectedId ?? ''}
                    onChange={(e) => openRun(e.target.value)}
                  >
                    {!runs.data?.length && <option value="">실행 없음</option>}
                    {runs.data?.map((j) => (
                      <option key={j.job_id} value={j.job_id}>
                        {j.extraction_mode
                          ? modes[j.extraction_mode] + ' · '
                          : ''}
                        {jobStates[j.status]} · {j.job_id}
                      </option>
                    ))}
                  </select>
                </label>
              </section>
            </aside>
            <div className="req-main">
              <section className="req-section">
                <header>
                  <h2>추출 결과</h2>
                  {record && (
                    <b
                      className="req-status"
                      data-testid="extraction-job"
                      data-status={record.status}
                    >
                      {jobStates[record.status]}
                    </b>
                  )}
                </header>
                {!record ? (
                  <p>
                    {selectedId
                      ? '실행을 불러오는 중입니다.'
                      : '원본과 추출 방식을 선택해 시작하세요.'}
                  </p>
                ) : (
                  <>
                    <p>
                      <strong>
                        {record.extraction_mode
                          ? modes[record.extraction_mode]
                          : '요구 추출'}
                      </strong>{' '}
                      · {record.progress_stage} · 시도 {record.attempt}
                    </p>
                    <div className="req-run-meta">
                      <span>
                        실행 ID <code>{record.job_id}</code>
                      </span>
                      <span>
                        검토 기준 <code>{record.review_context_id}</code>
                      </span>
                      {(record.source_version_ids ?? []).map((id) => (
                        <a key={id} href={sourcesURL(project, id)}>
                          {sources.find((s) => s.source_version_id === id)
                            ?.name ?? id}
                        </a>
                      ))}
                    </div>
                    {(result.data ||
                      record.model_id ||
                      record.input_sha256) && (
                      <details className="req-fingerprint">
                        <summary>실행 정보와 입력 해시</summary>
                        {Object.entries(
                          result.data?.fingerprint ?? {
                            model_id: record.model_id,
                            input_sha256: record.input_sha256,
                          },
                        ).map(([k, v]) => (
                          <p key={k}>
                            {k} <code>{v ?? '해당 없음'}</code>
                          </p>
                        ))}
                      </details>
                    )}
                    {record.status === 'failed' && (
                      <p className="req-notice" role="alert">
                        {issue(
                          record.error_code ?? '추출 작업이 실패했습니다.',
                        )}
                      </p>
                    )}
                    {stale && (
                      <p className="req-notice" role="status">
                        이 실행 이후 검토 기준이 변경되었습니다. 현재 기준에서
                        다시 추출한 후 검토하세요.
                      </p>
                    )}
                    {canStart &&
                      (record.status === 'failed' ||
                        record.status === 'cancelled' ||
                        stale) && (
                        <div className="req-actions">
                          <button
                            className="action"
                            disabled={
                              busy || !record.source_version_ids?.length
                            }
                            onClick={() =>
                              startRun(
                                record.extraction_mode ?? 'live',
                                record.source_version_ids ?? [],
                                record.instructions ?? null,
                              )
                            }
                          >
                            같은 방식으로 재시도
                          </button>
                          {record.extraction_mode !== 'manual' && (
                            <button
                              className="action"
                              disabled={
                                busy || !record.source_version_ids?.length
                              }
                              onClick={() =>
                                startRun(
                                  'manual',
                                  record.source_version_ids ?? [],
                                  record.instructions ?? null,
                                )
                              }
                            >
                              수동 검수로 시작
                            </button>
                          )}
                        </div>
                      )}
                    {result.data?.warnings.map((w, i) => (
                      <p className="req-notice" key={i}>
                        {w.startsWith('HOLD:')
                          ? w.split(':').slice(2).join(':')
                          : w}
                      </p>
                    ))}
                  </>
                )}
              </section>
              {result.data && (
                <section className="req-section">
                  <header>
                    <h2>요구 후보</h2>
                    <span>
                      {result.data.requirement_candidate_ids.length}건
                    </span>
                  </header>
                  {!canReview && (
                    <p>
                      프로젝트 소유자와 검수자가 후보를 승인·보류·거절할 수
                      있습니다.
                    </p>
                  )}
                  {!result.data.requirement_candidate_ids.length && (
                    <p>추출된 요구 후보가 없습니다.</p>
                  )}
                  {candidates.map((c) => (
                    <CandidateCard
                      key={
                        c.requirement_candidate_id +
                        ':' +
                        (c.review?.review_id ?? 'new')
                      }
                      project={project}
                      sources={sources}
                      candidate={c}
                      entities={snapshot.scene.entities}
                      peers={candidates}
                      current={current?.requirements ?? []}
                      comparisonBase={
                        stale ? null : result.data.base_review_context_id
                      }
                      busy={busy}
                      canReview={canReview && !stale}
                      decisionSelected={decisions.some(
                        (d) => d.review_id === c.review?.review_id,
                      )}
                      choose={choose}
                      submit={(action, item, note) =>
                        task(async () => {
                          const saved = await req.review(
                            project,
                            c.requirement_candidate_id,
                            {
                              action,
                              requirement: item,
                              note,
                              base_review_context_id:
                                result.data!.base_review_context_id,
                              previous_review_id: c.review?.review_id ?? null,
                            },
                          )
                          client.setQueryData(
                            [
                              'requirement-candidate',
                              project,
                              c.requirement_candidate_id,
                            ],
                            {
                              ...c,
                              review: saved,
                              review_history: [
                                saved,
                                ...(c.review_history ??
                                  (c.review ? [c.review] : [])),
                              ],
                            },
                          )
                          choose(saved, false)
                          setMessage(actions[action] + ' 결정을 저장했습니다.')
                        })
                      }
                    />
                  ))}
                </section>
              )}
              {canReview && (
                <section className="req-section">
                  <header>
                    <h2>승인 요구 발행</h2>
                    <span>{decisions.length}건 선택</span>
                  </header>
                  {decisions.length ? (
                    <ul>
                      {decisions.map((d) => (
                        <li key={d.review_id}>
                          {d.requirement.text}{' '}
                          <button onClick={() => choose(d, false)}>
                            선택 해제
                          </button>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p>
                      후보 카드에서 이번 버전에 포함할 승인 요구를 선택하세요.
                    </p>
                  )}
                  <label>
                    발행 사유
                    <input
                      aria-label="발행 사유"
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                    />
                  </label>
                  {!!decisions.length && (
                    <div
                      data-testid="publish-condition-check"
                      className="req-comparison"
                    >
                      <strong>선택한 승인 요구와 현재 확정 요구 비교</strong>
                      {basket.isPending ? (
                        <p>발행할 조건 비교 중</p>
                      ) : basket.error ? (
                        <p role="alert">
                          {issue(basket.error.message)}{' '}
                          <button onClick={() => void basket.refetch()}>
                            다시 비교
                          </button>
                        </p>
                      ) : basket.data?.issues.length ? (
                        <ConflictIssues
                          issues={basket.data.issues}
                          requirements={[
                            ...decisions.map((d) => d.requirement),
                            ...(current?.requirements ?? []),
                          ]}
                        />
                      ) : (
                        <p data-comparison="clear">
                          선택한 승인 요구를 함께 발행할 수 있습니다.
                        </p>
                      )}
                    </div>
                  )}
                  <button
                    className="action primary"
                    disabled={
                      busy ||
                      !decisions.length ||
                      !reason.trim() ||
                      !basket.data ||
                      !!basket.error ||
                      !!basket.data.issues.length
                    }
                    onClick={() =>
                      task(async () => {
                        const saved = await req.publish(
                          snapshot,
                          decisions,
                          reason.trim(),
                        )
                        setChosenReviews([])
                        setReason('')
                        openVersion(saved.requirement_set_version_id)
                        setMessage('승인한 요구를 새 버전으로 발행했습니다.')
                        await Promise.all([sets.refetch(), studio.refetch()])
                      })
                    }
                  >
                    승인 요구 발행
                  </button>
                </section>
              )}
              <section className="req-section">
                <h2>확정 요구와 버전 이력</h2>
                <label>
                  요구사항 버전
                  <select
                    aria-label="요구사항 버전"
                    value={historical?.requirement_set_version_id ?? ''}
                    onChange={(e) => openVersion(e.target.value)}
                  >
                    {sets.data?.map((s) => (
                      <option
                        key={s.requirement_set_version_id}
                        value={s.requirement_set_version_id}
                      >
                        {s.requirement_set_version_id === currentSetId
                          ? '현재'
                          : '과거'}{' '}
                        · {s.reason ?? '초기 요구사항'} ·{' '}
                        {s.requirement_set_version_id}
                      </option>
                    ))}
                  </select>
                </label>
                {historical && (
                  <Published
                    version={historical}
                    active={
                      historical.requirement_set_version_id === currentSetId
                    }
                    project={project}
                    sources={sources}
                  />
                )}
              </section>
            </div>
          </div>
        )}
      </main>
    </>
  )
}
