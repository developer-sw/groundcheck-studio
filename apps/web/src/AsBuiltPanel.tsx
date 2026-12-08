import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import type { Studio } from './api'
import { AsBuiltMapping } from './AsBuiltMapping'
import { DesignApproval } from './DesignApproval'
import {
  getMappings,
  getReviews,
  startReview,
  getReview,
  addFindingNote,
} from './asBuiltApi'
import { fieldURL, listApprovals, waitJob } from './fieldApi'
import { sceneURL } from './SceneArchive'
import { cancelJob, retryJob } from './sourceApi'
import { sourcesURL } from './SourcesScreen'
import { ImpactEvidence } from './ImpactEvidence'
import type { FieldRecord } from './FieldRequest'

const statusText = {
  pass: '충족',
  mismatch: '확인된 불일치',
  unknown: '미확인',
  needs_review: '검토 필요',
}
const noteText = { open: '열림', in_review: '검토 중', resolved: '처리 완료' }
type Run = Domain['AsBuiltReviewRun']
type Note = Domain['ReviewAsBuiltFinding']
function Finding({
  run,
  f,
  busy,
  canReview,
  save,
}: {
  run: Run
  f: Domain['AsBuiltFinding']
  busy: boolean
  canReview: boolean
  save: (work: () => Promise<Run>) => Promise<void>
}) {
  const [reason, setReason] = useState(''),
    [state, setState] = useState<Note['state']>('in_review'),
    [assignee, setAssignee] = useState('')
  const notes = run.notes.filter((n) => n.finding_id === f.finding_id)
  return (
    <details
      className="field-finding"
      data-finding-id={f.finding_id}
      data-kind={f.kind}
      data-field={f.field}
      data-status={f.status}
    >
      <summary>
        <span className={'review-state result-' + f.status}>
          {statusText[f.status]}
        </span>{' '}
        · {f.field} · {f.entity_ids.join(', ') || f.scope} · 담당자{' '}
        {notes.length ? noteText[notes[notes.length - 1].state] : '미처리'}
      </summary>
      <div className="field-status">
        <p>
          승인 기준{' '}
          <strong>
            {f.expected ?? '미확인'} {f.unit}
          </strong>
        </p>
        <p>
          준공 기재{' '}
          <strong>
            {f.observed ?? '미확인'} {f.unit}
          </strong>
        </p>
        <p>
          차이{' '}
          <strong>
            {f.delta ?? '미확인'} {f.unit}
          </strong>
        </p>
      </div>
      <p>{f.reason}</p>
      <p>
        허용 오차 {f.tolerance} {f.unit} · {f.tolerance_basis}
      </p>
      <p>후속 조치 · {f.next_action}</p>
      <div className="field-links">
        {f.entity_ids.map((id) => (
          <a
            key={id}
            href={sceneURL(run.project_id, run.pins.scene_revision_id, id)}
            target="_blank"
            rel="noreferrer"
          >
            {id} 승인 장면 2D·3D
          </a>
        ))}
      </div>
      <div className="field-links" data-testid="design-sources">
        <strong>승인 근거</strong>
        {f.design_evidence.length
          ? f.design_evidence.map((p) => (
              <ImpactEvidence
                key={p.evidence_id}
                project={run.project_id}
                id={p.evidence_id}
                version={p.source_version_id}
              />
            ))
          : '제출 근거 없음'}
      </div>
      <div className="field-links" data-testid="asbuilt-sources">
        <strong>준공 원문</strong>
        {f.asbuilt_evidence.length
          ? f.asbuilt_evidence.map((p) => (
              <ImpactEvidence
                key={p.evidence_id}
                project={run.project_id}
                id={p.evidence_id}
                version={p.source_version_id}
              />
            ))
          : '제출 근거 없음'}
      </div>
      {notes.map((n) => (
        <p key={n.note_id}>
          {noteText[n.state]} · {n.reason} · {n.assignee ?? '담당자 미지정'} ·{' '}
          {n.actor} · {new Date(n.created_at).toLocaleString('ko-KR')}
        </p>
      ))}
      {canReview && (
        <div className="field-form">
          <label>
            처리 상태
            <select
              value={state}
              onChange={(e) => setState(e.target.value as Note['state'])}
            >
              {Object.entries(noteText).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            담당자 ID
            <input
              value={assignee}
              onChange={(e) => setAssignee(e.target.value)}
            />
          </label>
          <label>
            처리 사유
            <input value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <button
            disabled={busy || !reason.trim()}
            onClick={() =>
              void save(() =>
                addFindingNote(
                  run.project_id,
                  run.run_id,
                  f.finding_id,
                  run.review_version,
                  {
                    state,
                    reason: reason.trim(),
                    assignee: assignee.trim() || null,
                  },
                ),
              )
            }
          >
            검토 처리 기록
          </button>
        </div>
      )}
    </details>
  )
}
export function AsBuiltPanel({
  studio,
  basis,
  records,
  canReview,
  canRun,
}: {
  studio: Studio
  basis: string | null
  records: FieldRecord[]
  canReview: boolean
  canRun: boolean
}) {
  const project = studio.project.project_id,
    branch = studio.branch.branch_id
  const [error, setError] = useState(''),
    [busy, setBusy] = useState(false),
    lock = useRef(false)
  const [approved, chooseApproval] = useState(''),
    [mappingId, setMapping] = useState(''),
    [decisions, setDecisions] = useState<string[]>([])
  const [selected, chooseRun] = useState(''),
    [filter, setFilter] = useState('')
  const query = useQuery({
    queryKey: ['asbuilt-workspace', project],
    queryFn: async () => {
      const [approvals, mappings, runs] = await Promise.all([
        listApprovals(project),
        getMappings(project),
        getReviews(project),
      ])
      return { approvals, mappings, runs }
    },
    retry: false,
  })
  const approval =
    query.data?.approvals.find((a) => a.approval_id === approved) ||
    query.data?.approvals.find(
      (a) =>
        a.review_context_id === studio.context.review_context_id &&
        a.decision !== 'changes_requested',
    )
  const mappings =
    query.data?.mappings.filter(
      (m) => m.review_context_id === approval?.review_context_id,
    ) ?? []
  const mapping = mappings.find((m) => m.mapping_id === mappingId)
  const run =
    query.data?.runs.find((r) => r.run_id === selected) || query.data?.runs[0]
  const [lastJob, setJob] = useState(''),
    [jobProblem, setJobProblem] = useState(false),
    [editorKey, setEditorKey] = useState(0)
  async function act(work: () => Promise<void>) {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    try {
      await work()
      await query.refetch({ throwOnError: true })
    } catch (e) {
      setError(e instanceof Error ? e.message : '준공 검토 처리 실패')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }
  const decisionsAvailable = records
    .filter((r) => r.application)
    .map((r) => ({
      id: r.application!.decision_id,
      label:
        r.revisions.find((v) => v.revision_id === r.application!.revision_id)
          ?.request_text ?? r.field_id,
    }))
  return (
    <section className="field-card" data-testid="asbuilt-panel">
      <h2>승인 설계와 준공도서 대조</h2>
      <p>
        준공도서에 기록된 규격·수량·위치를 검토합니다. 실제 현장 상태는 별도
        증빙으로 확인합니다.
      </p>
      {(error || query.error) && (
        <div role="alert">
          {error || query.error?.message}{' '}
          <button onClick={() => void query.refetch()}>
            검토 이력 다시 읽기
          </button>
        </div>
      )}
      <DesignApproval
        studio={studio}
        canReview={canReview}
        busy={busy}
        act={act}
      />
      <label>
        최종 승인 설계
        <select
          value={approval?.approval_id ?? ''}
          onChange={(e) => {
            chooseApproval(e.target.value)
            setMapping('')
            setDecisions([])
          }}
        >
          <option value="">설계 승인 선택</option>
          {query.data?.approvals
            .filter((a) => a.decision !== 'changes_requested')
            .map((a) => (
              <option key={a.approval_id} value={a.approval_id}>
                {a.approval_id} · {a.reason} ·{' '}
                {new Date(a.created_at).toLocaleString('ko-KR')}
              </option>
            ))}
        </select>
      </label>
      {approval && (
        <p>
          승인자 {approval.actor_user_id} · 확정 기준{' '}
          {approval.review_context_id} · {approval.reason}
        </p>
      )}
      {canReview && (
        <AsBuiltMapping
          key={editorKey}
          studio={studio}
          all={query.data?.mappings ?? []}
          approval={approval}
          busy={busy}
          canReview={canReview}
          save={(work) =>
            act(async () => {
              const m = await work()
              setMapping(m.mapping_id)
              setEditorKey((v) => v + 1)
            })
          }
        />
      )}
      <div className="field-form">
        <label>
          검수된 준공 매핑
          <select
            value={mapping?.mapping_id ?? ''}
            onChange={(e) => setMapping(e.target.value)}
          >
            <option value="">매핑 판본 선택</option>
            {mappings.map((m) => (
              <option key={m.mapping_id} value={m.mapping_id}>
                {m.scope} · 판본 {m.sequence} · {m.mapping_id}
              </option>
            ))}
          </select>
        </label>
        {mapping && (
          <details>
            <summary>자료 판본과 대응 근거</summary>
            <p>
              {mapping.review_note} · {mapping.reviewed_by} · {mapping.sha256}
            </p>
            {mapping.sources.map((s) => (
              <p key={s.source_version_id}>
                <a
                  href={sourcesURL(project, s.source_version_id)}
                  target="_blank"
                  rel="noreferrer"
                >
                  {s.role} 원문
                </a>{' '}
                · {s.scope} · {s.coverage} · {s.parse_status} ·{' '}
                {s.source_sha256}
              </p>
            ))}
            {mapping.entries.map((e, i) => (
              <p key={i}>
                {e.field} · {e.entity_ids.join(', ')} · {e.match} · {e.note} ·{' '}
                {e.tolerance_basis}
              </p>
            ))}
          </details>
        )}
        {decisionsAvailable.length > 0 && (
          <label>
            조경 변경 승인·적용 영수증
            <select
              multiple
              value={decisions}
              onChange={(e) =>
                setDecisions(
                  Array.from(e.target.selectedOptions, (o) => o.value),
                )
              }
            >
              {decisionsAvailable.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.label} · {d.id}
                </option>
              ))}
            </select>
          </label>
        )}
        <button
          className="action"
          disabled={
            busy ||
            !canRun ||
            !approval ||
            !mapping ||
            approval.review_context_id !== studio.context.review_context_id
          }
          onClick={() =>
            void act(async () => {
              setJob('')
              setJobProblem(false)
              const job = await startReview(project, studio.etag, {
                branch_id: branch,
                approval_id: approval!.approval_id,
                review_context_id: approval!.review_context_id,
                mapping_id: mapping!.mapping_id,
                impact_basis_version_id: basis,
                field_decision_ids: decisions,
              })
              setJob(job.job_id)
              try {
                const r = await getReview(project, await waitJob(project, job))
                chooseRun(r.run_id)
                setFilter('')
                setJob('')
              } catch (err) {
                setJobProblem(true)
                throw err
              }
            })
          }
        >
          준공도서 자동 검토 실행
        </button>
        {busy && <p role="status">처리 중 {lastJob}</p>}
        {busy && lastJob && !jobProblem && (
          <button
            onClick={() =>
              void cancelJob(project, lastJob).catch((e) => setError(e.message))
            }
          >
            실행 취소 요청
          </button>
        )}
        {!busy && lastJob && jobProblem && canRun && (
          <button
            onClick={() =>
              void act(async () => {
                const r = await retryJob(project, lastJob)
                setJobProblem(false)
                try {
                  chooseRun(await waitJob(project, r))
                  setJob('')
                } catch (e) {
                  setJobProblem(true)
                  throw e
                }
              })
            }
          >
            동일 입력으로 재시도
          </button>
        )}
      </div>
      <h3>검토 실행과 과거 판정</h3>
      <label>
        조회할 준공 검토
        <select
          value={run?.run_id ?? ''}
          onChange={(e) => {
            chooseRun(e.target.value)
            setFilter('')
          }}
        >
          <option value="">실행 선택</option>
          {query.data?.runs.map((r) => (
            <option key={r.run_id} value={r.run_id}>
              {r.freshness === 'current' ? '현재 기준' : '과거 기준'} ·{' '}
              {new Date(r.created_at).toLocaleString('ko-KR')} · {r.run_id}
            </option>
          ))}
        </select>
      </label>
      {run && (
        <section
          data-testid="asbuilt-result"
          data-run-id={run.run_id}
          data-freshness={run.freshness}
        >
          <div className="workflow-kpi" aria-label="준공 판정 요약">
            {Object.entries(statusText).map(([key, label]) => (
              <div key={key}>
                <small>{label}</small>
                <strong>
                  {run.coverage[key as keyof typeof statusText]}건
                </strong>
              </div>
            ))}
          </div>
          <p>
            {run.freshness === 'current' ? '현재 기준' : '과거 기준'} ·{' '}
            {run.fingerprint.engine} {run.fingerprint.engine_version}
          </p>
          <p>
            설계 승인 {run.pins.approval_id} · 판본 {run.pins.mapping_id}
          </p>
          {run.pins.applied_changes.map((c) => (
            <p key={c.decision_id}>
              <a href={fieldURL(project, c.field_id)}>
                관련 변경 요청·현장 조치
              </a>{' '}
              · 승인 {c.decision_id} · 영수증 {c.receipt_id}
            </p>
          ))}
          <label>
            판정 필터
            <select value={filter} onChange={(e) => setFilter(e.target.value)}>
              <option value="">전체 결과</option>
              {Object.entries(statusText).map(([k, v]) => (
                <option key={k} value={k}>
                  {v} ({run.coverage[k as keyof Run['coverage']]})
                </option>
              ))}
            </select>
          </label>
          {run.findings
            .filter((f) => !filter || f.status === filter)
            .map((f) => (
              <Finding
                key={run.run_id + f.finding_id}
                f={f}
                run={run}
                busy={busy}
                canReview={canReview}
                save={(work) =>
                  act(async () => {
                    await work()
                  })
                }
              />
            ))}
        </section>
      )}
    </section>
  )
}
