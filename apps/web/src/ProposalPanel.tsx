import { AiProvider, AiUsage } from './AiExecution'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read, type Studio } from './api'
import { parameterLabels } from './editing'
import { kinds, objectName } from './model'
import { job as getJob } from './requirementsApi'
import { sourcesURL } from './SourcesScreen'
import {
  approvePreview,
  getProposal,
  loadPreview,
  reviseProposal,
  startProposal,
  type Mode,
  type Proposal,
  type CandidateView,
} from './proposalApi'
import './proposals.css'
import { LocalFindings } from './LocalFindings'
import { ChangeImpactPanel } from './ChangeImpactPanel'

const outcomeLabels = {
  explanation: '설명',
  clarification: '확인 질문',
  change: '변경 제안',
  blocked: '변경 불가',
}
const statusLabels = {
  queued: '처리 대기',
  running: '요청 해석 중',
  succeeded: '제안 생성 완료',
  failed: '제안 생성 실패',
  cancelled: '작업 취소됨',
}
const errorMessages: Record<string, string> = {
  EXTERNAL_AI_DISABLED:
    '이 프로젝트 또는 원본 자료에서 외부 AI를 허용하지 않습니다.',
  AI_NOT_CONFIGURED: '라이브 AI 모델 또는 인증 정보가 설정되지 않았습니다.',
  AI_TIMEOUT: '라이브 AI 응답 시간이 초과됐습니다.',
  AI_INVALID_OUTPUT: '모델 응답을 허용된 변경으로 해석할 수 없습니다.',
  PROPOSAL_SUPERSEDED: '수정된 제안이 있어 이전 미리보기는 승인할 수 없습니다.',
}
function errorText(text: string) {
  const match = Object.keys(errorMessages).find((key) => text.includes(key))
  return match ? [errorMessages[match], text].join(' · ') : text
}
function changeDelta(before: number | null, after: number, unit: string) {
  if (before === null) return '미확인'
  const difference = Number((after - before).toFixed(6))
  return (difference > 0 ? '+' : '') + difference + ' ' + unit
}
function Evidence({
  project,
  ids,
  label = '원문 근거',
}: {
  project: string
  ids: string[]
  label?: string
}) {
  return ids.length ? (
    <nav className="proposal-evidence" aria-label={label}>
      {ids.map((id, index) => (
        <a
          key={id}
          data-evidence-id={id}
          href={sourcesURL(project, null, id)}
          target="_blank"
          rel="noreferrer"
        >
          {label} {index + 1}
        </a>
      ))}
    </nav>
  ) : null
}
function locationIds() {
  const params = new URLSearchParams(location.search)
  return { job: params.get('proposalJob'), proposal: params.get('proposal') }
}
function remember(jobId: string | null, proposalId: string | null) {
  const url = new URL(location.href)
  for (const [key, value] of [
    ['proposalJob', jobId],
    ['proposal', proposalId],
  ] as const) {
    if (value) url.searchParams.set(key, value)
    else url.searchParams.delete(key)
  }
  history.replaceState(history.state, '', url)
}

type Props = {
  studio: Studio
  selected: string | null
  busy: boolean
  onCandidate: (candidate: CandidateView | null) => void
  focusEntity: (id: string) => void
  refresh: () => Promise<unknown>
}
export function ProposalPanel({
  studio,
  selected,
  busy,
  onCandidate,
  focusEntity,
  refresh,
}: Props) {
  const project = studio.project.project_id
  const canEdit =
    !studio.project.archived &&
    ['owner', 'editor'].includes(studio.membership.role)
  const cache = useQueryClient()
  const [ids, setIds] = useState(locationIds)
  const [request, setRequest] = useState('')
  const [mode, setMode] = useState<Mode>('local_rules')
  const [scope, setScope] = useState<string[]>(() => {
    const params = new URLSearchParams(location.search)
    if (params.has('fieldRequest')) {
      const targets = params.getAll('fieldTarget')
      if (targets.length) return targets
    }
    const initial = selected ?? params.get('entity')
    return initial ? [initial] : []
  })
  const [answer, setAnswer] = useState('')
  const [filter, setFilter] = useState('')
  const [scopePage, setScopePage] = useState(0)
  const scopeMatches = useMemo(() => {
    const needle = filter.trim().toLowerCase()
    return studio.scene.entities.filter((e) =>
      [objectName(e), e.label, e.entity_id, kinds[e.kind][0]].some((s) =>
        s.toLowerCase().includes(needle),
      ),
    )
  }, [studio.scene.entities, filter])
  const pageSize = 40
  const page = Math.min(
    scopePage,
    Math.max(0, Math.ceil(scopeMatches.length / pageSize) - 1),
  )
  const picked = studio.scene.entities.find((e) => e.entity_id === selected)
  const [showRequirements, setShowRequirements] = useState(false)
  const confirmed = useQuery({
    queryKey: [
      'approved-requirements',
      project,
      studio.context.requirement_set_version_id,
    ],
    queryFn: async () =>
      read(
        await api.GET(
          '/projects/{project_id}/requirement-sets/{requirement_set_version_id}',
          {
            params: {
              path: {
                project_id: project,
                requirement_set_version_id:
                  studio.context.requirement_set_version_id,
              },
            },
          },
        ),
      ),
    enabled: showRequirements,
    retry: false,
    staleTime: Infinity,
  })
  const [submittedScope, setSubmittedScope] = useState<string[] | null>(null)
  const [submittedMode, setSubmittedMode] = useState<Mode | null>(null)
  const [newResult, setNewResult] = useState(false)
  const entities = studio.scene.entities
  const validScope = scope.filter((id) =>
    entities.some((e) => e.entity_id === id),
  )
  const query = useQuery({
    queryKey: ['proposal-job', project, ids.job],
    queryFn: () => getJob(project, ids.job!),
    enabled: !!ids.job,
    retry: false,
    refetchInterval: ({ state }) =>
      state.data && ['queued', 'running'].includes(state.data.status)
        ? 600
        : false,
  })
  const job = query.data
  const jobBusy =
    !!ids.job &&
    (query.isPending || (!!job && ['queued', 'running'].includes(job.status)))
  const resultId =
    ids.proposal ?? (job?.status === 'succeeded' ? job.result_id : null)
  const result = useQuery({
    queryKey: ['scene-proposal', project, resultId],
    queryFn: () => getProposal(project, resultId!),
    enabled: !!resultId,
    retry: false,
    staleTime: Infinity,
  })
  const proposal = result.data
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState('')
  const submitting = useRef(false)
  const restored = useRef(false)
  useEffect(() => {
    if (proposal && !restored.current) {
      restored.current = true
      setRequest(proposal.request_text)
      setScope(proposal.scope_entity_ids)
      const restoredMode =
        proposal.fingerprint.execution_mode === 'live' ? 'live' : 'local_rules'
      setMode(restoredMode)
      setSubmittedMode(restoredMode)
      setSubmittedScope(proposal.scope_entity_ids)
    }
  }, [proposal])
  async function submit(text: string) {
    if (submitting.current || !canEdit || busy || jobBusy || !text.trim())
      return
    if (text.length > 4000) {
      setError('요청과 답변을 합쳐 4,000자 이하로 작성하세요.')
      return
    }
    submitting.current = true
    setCreating(true)
    setError('')
    try {
      const created = await startProposal(project, {
        review_context_id: studio.context.review_context_id,
        request_text: text.trim(),
        scope_entity_ids: validScope,
        evidence_ids: [],
        mode,
      })
      restored.current = true
      cache.setQueryData(['proposal-job', project, created.job_id], created)
      setIds({ job: created.job_id, proposal: null })
      setNewResult(true)
      setSubmittedMode(mode)
      setSubmittedScope(validScope)
      remember(created.job_id, null)
      setAnswer('')
      setRequest(text.trim())
      onCandidate(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : '제안 요청 실패')
      await refresh()
    } finally {
      submitting.current = false
      setCreating(false)
    }
  }
  function revised(next: Proposal) {
    setNewResult(true)
    cache.setQueryData(['scene-proposal', project, next.proposal_id], next)
    setIds({ ...ids, proposal: next.proposal_id })
    remember(ids.job, next.proposal_id)
  }
  const locked = busy || creating || jobBusy || !canEdit
  const message =
    error || query.error?.message || result.error?.message || job?.error_code
  return (
    <section
      id="proposal-panel"
      data-testid="proposal-panel"
      className="proposal-panel"
    >
      <header className="proposal-heading">
        <div>
          <h2>자연어 장면 편집</h2>
          <p>
            선택한 객체나 구역에 적용할 기준을 입력하고, 후보 장면을 검토한 뒤
            승인하세요.
          </p>
        </div>
        <span>기준 v{studio.branch.branch_version}</span>
      </header>
      <div className="assistant-context">
        <span>
          장면에서 선택한 대상{' '}
          <strong>{picked ? objectName(picked) : '선택 없음'}</strong>
        </span>
        {picked && !scope.includes(picked.entity_id) && (
          <button
            className="action"
            onClick={() => setScope([...scope, picked.entity_id])}
          >
            요청 대상에 추가
          </button>
        )}
        <button
          className="action"
          aria-expanded={showRequirements}
          onClick={() => setShowRequirements(!showRequirements)}
        >
          이 판본의 확정 요구 확인
        </button>
      </div>
      {showRequirements && (
        <div className="assistant-rules">
          {confirmed.isPending && (
            <p role="status">확정 요구를 불러오는 중입니다.</p>
          )}
          {confirmed.error && (
            <p role="alert">
              {confirmed.error.message}{' '}
              <button
                className="action"
                onClick={() => void confirmed.refetch()}
              >
                다시 조회
              </button>
            </p>
          )}
          {confirmed.data &&
            (confirmed.data.requirements.length ? (
              <ul>
                {confirmed.data.requirements.map((r) => (
                  <li key={r.requirement_id}>
                    <span>{r.text}</span>
                    <Evidence project={project} ids={r.evidence_ids} />
                  </li>
                ))}
              </ul>
            ) : (
              <p>이 판본에 확정된 요구가 없습니다.</p>
            ))}
        </div>
      )}
      <form
        className="proposal-form"
        onSubmit={(e) => {
          e.preventDefault()
          void submit(request)
        }}
      >
        <div className="proposal-request">
          <label>
            편집 요청
            <textarea
              aria-label="편집 요청"
              rows={3}
              maxLength={4000}
              value={request}
              placeholder="바꿀 치수와 목표값 또는 적용할 승인 기준을 입력하세요"
              onChange={(e) => setRequest(e.target.value)}
            />
          </label>
          <div className="proposal-actions">
            {mode === 'live' && <AiProvider project={project} />}
            <label>
              실행 방식
              <select
                aria-label="실행 방식"
                value={mode}
                onChange={(e) => setMode(e.target.value as Mode)}
              >
                <option value="local_rules">로컬 규칙</option>
                <option value="live">라이브 AI</option>
              </select>
            </label>
            <button
              className="action primary"
              disabled={locked || !request.trim()}
            >
              제안 만들기
            </button>
          </div>
        </div>
        {job && (
          <AiUsage
            project={project}
            job={job.job_id}
            status={job.status}
            canCancel={canEdit}
          />
        )}
        <fieldset className="proposal-scope">
          <legend>요청 대상</legend>
          <label className="scope-filter">
            <span>{validScope.length}개 선택</span>
            <input
              aria-label="요청 대상 검색"
              placeholder="이름 또는 ID 검색"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value)
                setScopePage(0)
              }}
            />
          </label>
          <div className="scope-list">
            {scopeMatches
              .slice(page * pageSize, (page + 1) * pageSize)
              .map((e) => (
                <label key={e.entity_id} data-entity-id={e.entity_id}>
                  <input
                    type="checkbox"
                    checked={validScope.includes(e.entity_id)}
                    onChange={(ev) =>
                      setScope(
                        ev.target.checked
                          ? [...validScope, e.entity_id]
                          : validScope.filter((id) => id !== e.entity_id),
                      )
                    }
                  />
                  <span>
                    {objectName(e)} <small>{kinds[e.kind][0]}</small>
                  </span>
                  {e.locked && <small>잠김</small>}
                </label>
              ))}
          </div>
          {scopeMatches.length > pageSize && (
            <div className="scope-pages">
              <button
                type="button"
                disabled={page === 0}
                onClick={() => setScopePage(page - 1)}
              >
                이전 대상
              </button>
              <span>
                {page * pageSize + 1}–
                {Math.min((page + 1) * pageSize, scopeMatches.length)} /{' '}
                {scopeMatches.length}
              </span>
              <button
                type="button"
                disabled={(page + 1) * pageSize >= scopeMatches.length}
                onClick={() => setScopePage(page + 1)}
              >
                다음 대상
              </button>
            </div>
          )}
        </fieldset>
      </form>
      {!canEdit && (
        <p className="proposal-note">
          소유자와 편집자가 장면 변경을 요청하고 승인할 수 있습니다.
        </p>
      )}
      {job && (
        <p
          role="status"
          data-testid="proposal-job"
          data-job-id={job.job_id}
          data-status={job.status}
        >
          {statusLabels[job.status]} · {job.job_id}
        </p>
      )}
      {message && (
        <p role="alert" className="proposal-warning">
          {errorText(message)}{' '}
          <span>실행 방식과 요청을 확인해 다시 제안할 수 있습니다.</span>
          {(query.error || result.error) && (
            <button
              type="button"
              className="action"
              onClick={() =>
                void (query.error ? query.refetch() : result.refetch())
              }
            >
              결과 다시 불러오기
            </button>
          )}
        </p>
      )}
      {proposal && (
        <ProposalResult
          key={proposal.proposal_id}
          studio={studio}
          proposal={proposal}
          busy={busy || creating}
          showNewCandidate={newResult}
          requestChanged={
            request.trim() !== proposal.request_text ||
            mode !== submittedMode ||
            (!!submittedScope &&
              (validScope.length !== submittedScope.length ||
                validScope.some((id) => !submittedScope.includes(id))))
          }
          canEdit={canEdit}
          onCandidate={onCandidate}
          focusEntity={focusEntity}
          onRevised={revised}
          refresh={refresh}
        >
          {proposal.outcome === 'clarification' && (
            <section className="proposal-questions">
              <ul>
                {proposal.clarification_questions.map((q, i) => (
                  <li key={i}>{q}</li>
                ))}
              </ul>
              <label>
                질문에 대한 답변
                <textarea
                  aria-label="질문에 대한 답변"
                  value={answer}
                  rows={2}
                  onChange={(e) => setAnswer(e.target.value)}
                />
              </label>
              <button
                className="action"
                disabled={locked || !answer.trim()}
                onClick={() =>
                  void submit([proposal.request_text, answer.trim()].join('\n'))
                }
              >
                답변으로 다시 제안
              </button>
            </section>
          )}
        </ProposalResult>
      )}
    </section>
  )
}

type ResultProps = {
  requestChanged: boolean
  showNewCandidate: boolean
  studio: Studio
  proposal: Proposal
  busy: boolean
  canEdit: boolean
  onCandidate: Props['onCandidate']
  focusEntity: Props['focusEntity']
  onRevised: (next: Proposal) => void
  refresh: Props['refresh']
  children: React.ReactNode
}
function ProposalResult({
  requestChanged,
  showNewCandidate,
  studio,
  proposal,
  busy,
  canEdit,
  onCandidate,
  focusEntity,
  onRevised,
  refresh,
  children,
}: ResultProps) {
  const project = studio.project.project_id
  const [draft, setDraft] = useState(() =>
    proposal.edits.map((edit) => ({
      included: true,
      value: String(edit.after),
    })),
  )
  const [candidateView, setCandidateView] = useState(showNewCandidate)
  const [receipt, setReceipt] = useState<Domain['CommandReceipt'] | null>(null)
  const initialEtag = useRef(studio.etag).current
  const stale =
    proposal.review_context_id !== studio.context.review_context_id ||
    initialEtag !== studio.etag ||
    proposal.status === 'stale'
  const dirty = draft.some(
    (d, i) =>
      !d.included ||
      !d.value.trim() ||
      Number(d.value) !== proposal.edits[i].after,
  )
  const usable =
    draft.some((d) => d.included) &&
    draft.every(
      (d) =>
        !d.included || (d.value.trim() && Number.isFinite(Number(d.value))),
    )
  const changeId = proposal.candidate_change_set_ids[0]
  const preview = useQuery({
    queryKey: [
      'scene-proposal-preview',
      project,
      proposal.proposal_id,
      changeId,
    ],
    queryFn: ({ signal }) => loadPreview(project, changeId, signal),
    enabled: !!changeId && canEdit && !stale && !receipt,
    retry: false,
    staleTime: Infinity,
  })
  const reviewed = preview.data
  const approveKey = useRef(crypto.randomUUID()).current
  const requireSet = useQuery({
    queryKey: ['proposal-requirements', project, proposal.review_context_id],
    queryFn: async () => {
      const context = read(
        await api.GET('/projects/{project_id}/contexts/{review_context_id}', {
          params: {
            path: {
              project_id: project,
              review_context_id: proposal.review_context_id,
            },
          },
        }),
      )
      return read(
        await api.GET(
          '/projects/{project_id}/requirement-sets/{requirement_set_version_id}',
          {
            params: {
              path: {
                project_id: project,
                requirement_set_version_id: context.requirement_set_version_id,
              },
            },
          },
        ),
      )
    },
    enabled:
      !!proposal.requirement_ids.length ||
      proposal.issues.some((x) => x.requirement_ids.length > 0) ||
      proposal.edits.some((x) => x.requirement_ids.length > 0),
    staleTime: Infinity,
    retry: false,
  })
  const held = useRef(false)
  const revision = useMutation({
    mutationFn: async () =>
      reviseProposal(project, proposal.proposal_id, {
        base_review_context_id: proposal.review_context_id,
        edits: proposal.edits.flatMap((edit, i) =>
          draft[i].included
            ? [
                {
                  entity_id: edit.entity_id,
                  property_key: edit.property_key,
                  value: Number(draft[i].value),
                },
              ]
            : [],
        ),
      }),
    onSuccess: onRevised,
    onError: async () => {
      await refresh()
    },
    onSettled: () => {
      held.current = false
    },
    retry: false,
  })
  const approve = useMutation({
    mutationFn: () => approvePreview(studio, reviewed!.preview, approveKey),
    onSuccess: (saved) => {
      setReceipt(saved)
      onCandidate(null)
    },
    onSettled: async () => {
      try {
        await refresh()
      } finally {
        held.current = false
      }
    },
    retry: false,
  })
  const pending =
    busy || requestChanged || approve.isPending || revision.isPending
  const obsolete = [
    approve.error?.message,
    revision.error?.message,
    preview.error?.message,
  ].some((s) => s?.includes('PROPOSAL_SUPERSEDED'))
  const inactive = !!receipt || stale || obsolete
  const fieldRequest = new URLSearchParams(location.search).get('fieldRequest')
  const mayApprove =
    !fieldRequest &&
    canEdit &&
    !inactive &&
    !pending &&
    !dirty &&
    !!reviewed &&
    reviewed.preview.base_review_context_id ===
      studio.context.review_context_id &&
    reviewed.preview.blocking_errors.length === 0
  const compare = !!reviewed && !inactive && !dirty && !requestChanged
  useEffect(() => {
    onCandidate(
      compare && candidateView
        ? {
            scene: reviewed.scene,
            contextId: reviewed.preview.candidate_review_context_id,
            baselineId: reviewed.preview.base_review_context_id,
          }
        : null,
    )
    return () => onCandidate(null)
  }, [compare, candidateView, reviewed, onCandidate])
  const error =
    preview.error || revision.error || approve.error || requireSet.error
  const labels = new Map(
    studio.scene.entities.map((e) => [e.entity_id, e.label]),
  )
  function references(ids: string[], anchors?: string[]) {
    const cited = new Set<string>()
    const items = ids.map((id) => {
      const record = requireSet.data?.requirements.find(
        (r) => r.requirement_id === id,
      )
      const sources = record
        ? [
            ...new Set([
              ...record.evidence_ids,
              ...record.values.flatMap((v) => v.evidence_ids),
            ]),
          ]
        : []
      const links = sources.filter(
        (anchor) =>
          !cited.has(anchor) && (!anchors || anchors.includes(anchor)),
      )
      for (const link of links) cited.add(link)
      return { id, text: record?.text ?? id, links }
    })
    const other = (anchors ?? []).filter((anchor) => !cited.has(anchor))
    return (
      <>
        {items.length > 0 && (
          <ul className="proposal-requirements">
            {items.map(({ id, text, links }) => (
              <li key={id} data-requirement-id={id}>
                확정 요구 · {text}
                <Evidence
                  project={project}
                  ids={links}
                  label="확정 요구 원문 근거"
                />
              </li>
            ))}
          </ul>
        )}
        <Evidence
          project={project}
          ids={other}
          label={
            proposal.outcome === 'change' && (!ids.length || requireSet.data)
              ? '객체 근거'
              : '원문 근거'
          }
        />
      </>
    )
  }
  return (
    <article
      className="proposal-result"
      data-testid="proposal-result"
      data-proposal-id={proposal.proposal_id}
      data-outcome={proposal.outcome}
      data-preview-id={reviewed?.preview.preview_id}
      data-change-set-id={changeId}
      data-base-review-context-id={proposal.review_context_id}
      data-candidate-scene-revision-id={reviewed?.scene.scene_revision_id}
    >
      <header className="proposal-heading">
        <h3>{outcomeLabels[proposal.outcome]}</h3>
        <span>
          {proposal.fingerprint.execution_mode === 'live'
            ? '라이브 AI'
            : proposal.fingerprint.execution_mode === 'manual'
              ? '검토자 수정'
              : '로컬 규칙'}
          {proposal.fingerprint.model_id &&
            ' · ' + proposal.fingerprint.model_id}
        </span>
      </header>
      <blockquote>{proposal.request_text}</blockquote>
      <p className="proposal-summary">{proposal.summary}</p>
      {proposal.scope_entity_ids.length > 0 && (
        <p className="proposal-targets">
          요청 대상 ·{' '}
          {proposal.scope_entity_ids
            .map((id) => labels.get(id) || id)
            .join(', ')}
        </p>
      )}
      {proposal.outcome !== 'change' &&
        references(proposal.requirement_ids, proposal.evidence_ids)}
      {children}
      {proposal.issues.map((issue, i) => (
        <div
          data-testid="proposal-issue"
          data-entity-id={issue.entity_id ?? ''}
          key={i}
          className="proposal-warning"
        >
          {issue.entity_id && (
            <strong>{labels.get(issue.entity_id) || issue.entity_id} · </strong>
          )}
          {issue.reason}
          {references(issue.requirement_ids)}
        </div>
      ))}
      {proposal.edits.map((edit, i) => (
        <div
          key={edit.entity_id + ':' + edit.property_key}
          className="proposal-edit"
          data-testid="proposal-edit"
          data-entity-id={edit.entity_id}
          data-property-key={edit.property_key}
          data-before={edit.before ?? 'null'}
          data-after={edit.after}
        >
          <label>
            <input
              type="checkbox"
              aria-label="해당 변경 포함"
              checked={draft[i].included}
              disabled={!canEdit || inactive || pending}
              onChange={(e) =>
                setDraft(
                  draft.map((d, j) =>
                    i === j ? { ...d, included: e.target.checked } : d,
                  ),
                )
              }
            />
            <strong>{labels.get(edit.entity_id) || edit.entity_id}</strong>
          </label>
          <span>{parameterLabels[edit.property_key] || edit.property_key}</span>
          <span>
            현재{' '}
            <b>
              {edit.before === null ? '미확인' : edit.before + ' ' + edit.unit}
            </b>
          </span>
          <span>
            서버 제안{' '}
            <b>
              {edit.after} {edit.unit}
            </b>
          </span>
          <span>
            차이 <b>{changeDelta(edit.before, edit.after, edit.unit)}</b>
          </span>
          <label>
            수정할 값{' '}
            <input
              type="number"
              aria-label="제안 값"
              step="any"
              value={draft[i].value}
              disabled={!canEdit || inactive || pending || !draft[i].included}
              onChange={(e) =>
                setDraft(
                  draft.map((d, j) =>
                    i === j ? { ...d, value: e.target.value } : d,
                  ),
                )
              }
            />
            {edit.unit}
          </label>
          {references(edit.requirement_ids, edit.evidence_ids)}
        </div>
      ))}
      {dirty && !inactive && (
        <p className="proposal-note">
          선택한 변경과 수정값으로 미리보기를 갱신하세요.
        </p>
      )}
      {reviewed && !inactive && !dirty && !requestChanged && (
        <>
          <LocalFindings preview={reviewed.preview} />
          <ChangeImpactPanel
            key={reviewed.preview.preview_id + studio.etag}
            studio={studio}
            preview={reviewed.preview}
            focus={(id) => {
              setCandidateView(true)
              focusEntity(id)
            }}
          />
        </>
      )}
      {requestChanged && changeId && !inactive && (
        <p className="proposal-note">
          요청이나 대상이 달라졌습니다. 새 요청으로 제안을 만드세요.
        </p>
      )}
      {reviewed?.preview.warnings.map((s, i) => (
        <p key={i} className="proposal-warning">
          {s}
        </p>
      ))}
      {reviewed?.preview.blocking_errors.map((s, i) => (
        <p key={i} className="proposal-warning">
          {s}
        </p>
      ))}
      {error && (
        <p role="alert" className="proposal-warning">
          {errorText(error.message)}{' '}
          {preview.isError && !inactive && (
            <button className="action" onClick={() => void preview.refetch()}>
              미리보기 다시 불러오기
            </button>
          )}
        </p>
      )}
      {inactive && !receipt && (
        <p className="proposal-warning" role="status">
          기준 장면 또는 제안 버전이 변경됐습니다. 현재 기준으로 새 제안을
          요청하세요.
        </p>
      )}
      {changeId && (
        <div className="proposal-actions">
          <div className="switch" aria-label="검토할 장면">
            <button
              disabled={!compare}
              aria-pressed={!compare || !candidateView}
              onClick={() => setCandidateView(false)}
            >
              현재 장면
            </button>
            <button
              disabled={!compare}
              aria-pressed={compare && candidateView}
              onClick={() => setCandidateView(true)}
            >
              후보 장면
            </button>
          </div>
          <button
            className="action"
            disabled={!canEdit || inactive || !dirty || !usable || pending}
            onClick={() => {
              if (!held.current) {
                held.current = true
                revision.mutate()
              }
            }}
          >
            수정한 제안 미리보기
          </button>
          <button
            className="action primary"
            disabled={!mayApprove}
            onClick={() => {
              if (!held.current && mayApprove) {
                held.current = true
                approve.mutate()
              }
            }}
          >
            {fieldRequest ? '현장 요청 승인 후 적용' : '미리보기 승인'}
          </button>
        </div>
      )}
      {receipt && (
        <p
          className="proposal-saved"
          role="status"
          data-testid="proposal-receipt"
          data-receipt-id={receipt.receipt_id}
        >
          승인 완료 · 장면 v{receipt.branch_version}에 저장했습니다.
        </p>
      )}
    </article>
  )
}
