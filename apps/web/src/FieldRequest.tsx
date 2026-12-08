import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import type { Studio } from './api'
import type { ImpactRun } from './changeImpactApi'
import { ImpactEvidence } from './ImpactEvidence'
import { FieldProof, SourcePins } from './FieldEvidence'
import { createField, reviseField } from './fieldApi'
export const reviewLabels = {
  draft: '작성 중',
  submitted: '제출',
  in_review: '검토 중',
  approved: '제품 내 승인',
  rejected: '거절',
  withdrawn: '철회',
}
export const actionLabels = {
  not_reported: '미신고',
  not_started: '미착수',
  reported_in_progress: '진행 신고',
  reported_done: '완료 신고',
  verified: '증빙 검토 완료',
}
export const requestKinds = {
  written: '서면 요청',
  verbal: '구두 요청',
  temporary: '임시 조치',
  work_ahead: '선시공 신고',
}
export const stageLabels = {
  unknown: '미확인',
  planned: '계획',
  ordered: '발주',
  delivered: '납품',
  installed: '시공',
}
export type FieldRecord = Domain['FieldChangeRecord']
export type FieldWrite = (fn: () => Promise<FieldRecord>) => Promise<void>
export function FieldRequest({
  studio,
  basis,
  record,
  runs,
  busy,
  save,
  initialRun,
}: {
  studio: Studio
  basis: string | null
  record: FieldRecord | null
  runs: ImpactRun[]
  busy: boolean
  save: FieldWrite
  initialRun?: string
}) {
  const rev = record?.revisions.find(
    (r) => r.revision_id === record.revision_id,
  )
  const [request, setRequest] = useState(rev?.request_text ?? ''),
    [why, setWhy] = useState(rev?.reason ?? '')
  const [kind, setKind] = useState<Domain['CreateFieldChange']['request_kind']>(
    rev?.request_kind ?? 'written',
  )
  const [stage, setStage] = useState<
    Domain['CreateFieldChange']['procurement_stage']
  >(rev?.procurement_stage ?? 'unknown')
  const [ids, setIds] = useState<string[]>(rev?.target_entity_ids ?? []),
    [pins, setPins] = useState<string[]>(rev?.evidence_ids ?? [])
  const [photos, setPhotos] = useState<string[]>(rev?.photo_version_ids ?? []),
    [measured, setMeasured] = useState<Domain['FieldMeasurement'][]>(
      rev?.measurements ?? [],
    )
  const [runId, setRun] = useState(initialRun ?? rev?.impact_run_id ?? '')
  const [x, setX] = useState(rev?.location?.xy_m[0].toString() ?? ''),
    [y, setY] = useState(rev?.location?.xy_m[1].toString() ?? '')
  const project = studio.project.project_id
  const choices = runs.filter(
    (r) =>
      r.freshness === 'candidate' &&
      r.pins.base_review_context_id === studio.context.review_context_id &&
      r.pins.impact_basis_version_id === basis,
  )
  const validLocation =
    (!x && !y) ||
    (x !== '' &&
      y !== '' &&
      Number.isFinite(Number(x)) &&
      Number.isFinite(Number(y)))
  function submit() {
    const body = {
      base_review_context_id: studio.context.review_context_id,
      impact_basis_version_id: basis,
      target_entity_ids: ids,
      request_text: request.trim(),
      reason: why.trim(),
      request_kind: kind,
      procurement_stage: stage,
      evidence_ids: pins,
      photo_version_ids: photos,
      measurements: measured,
      impact_run_id: runId || null,
      ...(x !== '' && y !== ''
        ? {
            location: {
              frame_version_id: studio.scene.frame_version_id,
              xy_m: [Number(x), Number(y)] as [number, number],
            },
          }
        : {}),
    }
    return save(() =>
      record
        ? reviseField(record, { ...body, revision_id: record.revision_id })
        : createField(project, studio.etag, {
            ...body,
            branch_id: studio.branch.branch_id,
          }),
    )
  }
  return (
    <form
      className="field-form"
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      <label>
        요청 구분
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value as typeof kind)}
        >
          {Object.entries(requestKinds).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </label>
      <label>
        대상 객체
        <select
          required
          multiple
          value={ids}
          onChange={(e) =>
            setIds(Array.from(e.target.selectedOptions, (o) => o.value))
          }
        >
          {studio.scene.entities.map((o) => (
            <option key={o.entity_id} value={o.entity_id}>
              {o.label} · {o.entity_id}
            </option>
          ))}
        </select>
      </label>
      <label>
        원본 요청 문장
        <textarea
          required
          value={request}
          onChange={(e) => setRequest(e.target.value)}
        />
      </label>
      <label>
        변경 사유
        <textarea
          required
          value={why}
          onChange={(e) => setWhy(e.target.value)}
        />
      </label>
      <label>
        관련 공정 상태
        <select
          value={stage}
          onChange={(e) => setStage(e.target.value as typeof stage)}
        >
          {Object.entries(stageLabels).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </label>
      <details>
        <summary>요청 위치 지정 (m)</summary>
        <label>
          X 좌표
          <input
            type="number"
            step="any"
            value={x}
            onChange={(e) => setX(e.target.value)}
          />
        </label>
        <label>
          Y 좌표
          <input
            type="number"
            step="any"
            value={y}
            onChange={(e) => setY(e.target.value)}
          />
        </label>
      </details>
      <SourcePins project={project} selected={pins} onChange={setPins} />
      <FieldProof
        project={project}
        pins={pins}
        photos={photos}
        changePhotos={setPhotos}
        measurements={measured}
        changeMeasurements={setMeasured}
      />
      <label>
        검토할 변경 영향 실행
        <select value={runId} onChange={(e) => setRun(e.target.value)}>
          <option value="">아직 연결하지 않음</option>
          {choices.map((r) => (
            <option key={r.run_id} value={r.run_id}>
              {new Date(r.created_at).toLocaleString('ko-KR')} ·{' '}
              {r.graph.changes.map((c) => c.entity_id).join(', ')} · {r.run_id}
            </option>
          ))}
        </select>
      </label>
      {runId && !choices.some((r) => r.run_id === runId) && (
        <p role="alert">선택한 실행이 현재 업무 기준과 다릅니다.</p>
      )}
      <button
        className="action"
        disabled={
          busy ||
          !ids.length ||
          !validLocation ||
          !request.trim() ||
          !why.trim() ||
          (!!runId && !choices.some((r) => r.run_id === runId))
        }
      >
        {record ? '새 요청 판본 저장' : '변경 요청 등록'}
      </button>
    </form>
  )
}
export function RequestSources({
  project,
  run,
}: {
  project: string
  run: ImpactRun
}) {
  return (
    <div>
      <p>
        검토 후보 {run.pins.preview_id} · 명령{' '}
        {run.pins.payload_sha256.slice(0, 12)} · 장면{' '}
        {run.pins.candidate_sha256.slice(0, 12)}
      </p>
      {run.graph.findings
        .filter((f) => f.status === 'mismatch')
        .map((f, i) => (
          <div key={i}>
            <strong>
              {f.target_label} · {f.expected} / {f.observed} {f.unit}
            </strong>
            <div className="field-links">
              {f.evidence.map((pin) => (
                <ImpactEvidence
                  key={pin.evidence_id}
                  project={project}
                  id={pin.evidence_id}
                />
              ))}
            </div>
          </div>
        ))}
    </div>
  )
}
