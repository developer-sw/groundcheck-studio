import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { applyField, decideField, reportAction } from './fieldApi'
import {
  actionLabels,
  reviewLabels,
  requestKinds,
  stageLabels,
  RequestSources,
  type FieldRecord,
  type FieldWrite,
} from './FieldRequest'
import { FieldProof, SourcePins, ProofLinks } from './FieldEvidence'
import { impactHistoryURL, type ImpactRun } from './changeImpactApi'
import { sceneURL } from './SceneArchive'

export function FieldDecisions({
  record,
  run,
  save,
  busy,
  canWrite,
  canReview,
}: {
  record: FieldRecord
  run?: ImpactRun
  save: FieldWrite
  busy: boolean
  canWrite: boolean
  canReview: boolean
}) {
  const [reason, setReason] = useState(''),
    [answers, setAnswers] = useState<Record<number, string>>({})
  const rev = record.revision_id,
    project = record.project_id,
    stage = record.review_status
  const outstanding =
    run?.graph.findings
      .map((f, i) => ({ f, i }))
      .filter(({ f }) =>
        ['mismatch', 'missing', 'unverified'].includes(f.status),
      ) ?? []
  function decide(status: Domain['DecideFieldChange']['status']) {
    const approval =
      status === 'approved' && run
        ? {
            impact_run_id: run.run_id,
            preview_id: run.pins.preview_id,
            candidate_sha256: run.pins.candidate_sha256,
            payload_sha256: run.pins.payload_sha256,
            review_notes: outstanding.map(({ i }) => ({
              finding_index: i,
              note: answers[i]?.trim() ?? '',
            })),
          }
        : {}
    return save(() =>
      decideField(record, {
        revision_id: rev,
        reason: reason.trim(),
        status,
        ...approval,
      }),
    )
  }
  const approved = record.decisions.find(
    (d) => d.revision_id === rev && d.status === 'approved',
  )
  return (
    <section data-testid="field-decisions">
      <h3>검토 결정과 설계 반영</h3>
      {run && (
        <>
          <a
            href={impactHistoryURL(project, run.run_id)}
            target="_blank"
            rel="noreferrer"
          >
            연결된 P3 영향 분석 열기
          </a>
          <RequestSources project={project} run={run} />
        </>
      )}
      {['draft', 'submitted', 'in_review'].includes(stage) && (
        <label>
          결정 사유
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </label>
      )}
      {stage === 'draft' && canWrite && (
        <button
          disabled={busy || !reason.trim()}
          onClick={() => void decide('submitted')}
        >
          검토 제출
        </button>
      )}
      {stage === 'submitted' && canReview && (
        <button
          disabled={busy || !reason.trim()}
          onClick={() => void decide('in_review')}
        >
          검토 시작
        </button>
      )}
      {stage === 'in_review' && canReview && (
        <>
          <div>
            {outstanding.map(({ f, i }) => (
              <label key={i}>
                {f.target_label} · {f.reason}
                <textarea
                  aria-label={'영향 판단 ' + i}
                  value={answers[i] ?? ''}
                  onChange={(e) =>
                    setAnswers({ ...answers, [i]: e.target.value })
                  }
                />
              </label>
            ))}
          </div>
          <button
            disabled={
              busy ||
              !reason.trim() ||
              !run ||
              run.freshness !== 'candidate' ||
              outstanding.some(({ i }) => !answers[i]?.trim())
            }
            onClick={() => void decide('approved')}
          >
            제품 내 검토 승인
          </button>
          <button
            disabled={busy || !reason.trim()}
            onClick={() => void decide('rejected')}
          >
            검토 거절
          </button>
        </>
      )}
      {canWrite && ['draft', 'submitted', 'in_review'].includes(stage) && (
        <button
          disabled={busy || !reason.trim()}
          onClick={() => void decide('withdrawn')}
        >
          요청 철회
        </button>
      )}
      {approved && !record.application && (
        <p>
          설계 반영 대기{' '}
          {canWrite && (
            <button
              disabled={busy}
              onClick={() =>
                void save(() =>
                  applyField(record, {
                    revision_id: rev,
                    decision_id: approved.decision_id,
                  }),
                )
              }
            >
              승인한 변경 설계에 적용
            </button>
          )}
        </p>
      )}
      {record.application && (
        <p>
          {record.design_status === 'reverted'
            ? '실행 취소됨 · 당시 영수증'
            : record.design_status === 'changed_since_apply'
              ? '적용 후 대상 변경 · 당시 영수증'
              : '설계 반영 완료 · 영수증'}{' '}
          {record.application.receipt.receipt_id} ·{' '}
          <a
            href={sceneURL(
              project,
              record.application.receipt.scene_revision_id,
            )}
            target="_blank"
            rel="noreferrer"
          >
            적용한 장면
          </a>
        </p>
      )}
    </section>
  )
}
export function FieldAction({
  record,
  save,
  busy,
  canWrite,
  canReview,
}: {
  record: FieldRecord
  save: FieldWrite
  busy: boolean
  canWrite: boolean
  canReview: boolean
}) {
  const [kind, setKind] =
      useState<Domain['ReportFieldAction']['kind']>('ordinary'),
    [status, setStatus] = useState<Domain['ReportFieldAction']['status']>(
      canWrite ? 'reported_in_progress' : 'verified',
    ),
    [note, setNote] = useState('')
  const [evidence, setEvidence] = useState<string[]>([]),
    [photos, setPhotos] = useState<string[]>([]),
    [measures, setMeasures] = useState<Domain['FieldMeasurement'][]>([])
  return (
    <details data-testid="field-action">
      <summary>현장 조치 신고·증빙 확인</summary>
      <p>조치 상태 · {actionLabels[record.action_status]}</p>
      <form
        className="field-form"
        onSubmit={(e) => {
          e.preventDefault()
          void save(() =>
            reportAction(record, {
              revision_id: record.revision_id,
              kind,
              status,
              note: note.trim(),
              evidence_ids: evidence,
              photo_version_ids: photos,
              measurements: measures,
            }),
          )
        }}
      >
        <label>
          조치 유형
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value as typeof kind)}
          >
            <option value="ordinary">현장 조치</option>
            <option value="verbal">구두 요청</option>
            <option value="temporary">임시 조치</option>
            <option value="work_ahead">선시공 신고</option>
          </select>
        </label>
        <label>
          신고할 조치 상태
          <select
            value={status}
            onChange={(e) => setStatus(e.target.value as typeof status)}
          >
            {Object.entries(actionLabels)
              .filter(
                ([k]) =>
                  k !== 'not_reported' &&
                  (k === 'verified' ? canReview : canWrite),
              )
              .map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
          </select>
        </label>
        <label>
          조치 내용
          <textarea
            required
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </label>
        <SourcePins
          project={record.project_id}
          selected={evidence}
          onChange={setEvidence}
        />
        <FieldProof
          project={record.project_id}
          pins={evidence}
          photos={photos}
          changePhotos={setPhotos}
          measurements={measures}
          changeMeasurements={setMeasures}
        />
        <button
          disabled={
            busy ||
            !note.trim() ||
            (status === 'verified'
              ? !canReview ||
                record.action_status !== 'reported_done' ||
                (!photos.length && !measures.some((m) => m.evidence_id))
              : !canWrite)
          }
        >
          현장 조치 기록
        </button>
      </form>
    </details>
  )
}
export function FieldHistory({ record }: { record: FieldRecord }) {
  return (
    <section data-testid="field-history">
      <h3>요청·검토·조치 이력</h3>
      {[...record.revisions].reverse().map((r) => (
        <details key={r.revision_id}>
          <summary>
            요청 판본 {r.version} · {r.request_text}
          </summary>
          <p>
            {r.actor} · {new Date(r.created_at).toLocaleString('ko-KR')} ·{' '}
            {r.reason}
          </p>
          <p>
            {requestKinds[r.request_kind]} · 공정 상태{' '}
            {stageLabels[r.procurement_stage]}
          </p>
          <p>
            기준 {r.base_review_context_id} · 업무 기준{' '}
            {r.impact_basis_version_id ?? '미설정'} · {r.revision_id}
          </p>
          {r.location && (
            <p>
              위치 {r.location.xy_m.join(', ')} m ·{' '}
              {r.location.frame_version_id}
            </p>
          )}
          <div className="field-links">
            {r.target_entity_ids.map((id) => (
              <a
                key={id}
                href={sceneURL(record.project_id, r.base_scene_revision_id, id)}
                target="_blank"
                rel="noreferrer"
              >
                {id} 원 장면
              </a>
            ))}
          </div>
          <ProofLinks proof={r} project={record.project_id} />
          {record.decisions
            .filter((d) => d.revision_id === r.revision_id)
            .map((d) => (
              <article key={d.decision_id}>
                <strong>{reviewLabels[d.status]}</strong> · {d.actor} ·{' '}
                {new Date(d.created_at).toLocaleString('ko-KR')}
                <p>{d.reason}</p>
                {d.impact_run_id && (
                  <a
                    href={impactHistoryURL(record.project_id, d.impact_run_id)}
                  >
                    당시 영향 분석
                  </a>
                )}
                {d.review_notes.map((n) => (
                  <p key={n.finding_index}>{n.note}</p>
                ))}
              </article>
            ))}
          {record.actions
            .filter((a) => a.revision_id === r.revision_id)
            .map((a) => (
              <article key={a.action_id}>
                <strong>
                  {a.kind === 'ordinary' ? '현장 조치' : requestKinds[a.kind]} ·{' '}
                  {actionLabels[a.status]}
                </strong>{' '}
                · {a.actor} · {new Date(a.created_at).toLocaleString('ko-KR')}
                <p>{a.note}</p>
                <ProofLinks project={record.project_id} proof={a} />
              </article>
            ))}
        </details>
      ))}
    </section>
  )
}
