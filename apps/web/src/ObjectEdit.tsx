import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import type { Entity } from './model'
import type { Edit } from './api'
import { BuildingHeightEdit } from './BuildingDetails'
import { ZoneEdit } from './ZoneReview'
import { resolveBuilding } from './buildingHeight'
import {
  editableKeys,
  parameterLabels,
  propertyUnits,
  rotationCommand,
} from './editing'
export function ObjectEdit({
  entity: e,
  disabled,
  commit,
}: {
  entity: Entity
  disabled: boolean
  commit: (edit: Edit) => void
}) {
  const keys = editableKeys(e)
  const [key, setKey] = useState(keys[0]),
    [raw, setRaw] = useState(''),
    [state, setState] = useState<Domain['TypedValue']['state']>('assumed')
  const [angle, setAngle] = useState('15'),
    [reason, setReason] = useState(''),
    [deleting, setDeleting] = useState(false)
  const [offsetX, setOffsetX] = useState(''),
    [offsetY, setOffsetY] = useState('0'),
    [moveReason, setMoveReason] = useState('')
  const existing = e.properties.find((p) => p.key === key)
  const dimension =
    e.kind === 'facility' && (key === 'width_m' || key === 'length_m')
  const resizesFootprint = dimension && e.footprint_mode === 'catalog_rectangle'
  const command = (cmd: Domain['Command'], why: string) =>
    commit({ commands: [cmd], reason: why })
  return (
    <details className="editor">
      <summary>객체 편집</summary>
      {!e.height_zones && e.kind === 'building' &&
        !e.derived_mesh_asset_id &&
        resolveBuilding(e).floors !== null && (
          <BuildingHeightEdit entity={e} disabled={disabled} commit={commit} />
        )}
      <div className="editor-grid">
        {e.height_zones ? <ZoneEdit model={e.height_zones} id={e.entity_id} disabled={disabled || e.locked} commit={commit}/> : <>
        {(e.cad_instance || e.cad_class ||
          (e.kind === 'reference_proxy' && e.geometry.type === 'point')) && (
          <form
            onSubmit={(ev) => {
              ev.preventDefault()
              command(
                {
                  type: 'translate_entity',
                  entity_id: e.entity_id,
                  delta_m: [Number(offsetX), Number(offsetY), 0],
                  requirement_ids: [],
                },
                moveReason.trim(),
              )
            }}
          >
            <fieldset disabled={disabled || e.locked}>
              <legend>CAD 배치 이동</legend>
              <label>
                X 이동량 (m)
                <input
                  type="number"
                  step="any"
                  required
                  value={offsetX}
                  onChange={(ev) => setOffsetX(ev.target.value)}
                />
              </label>
              <label>
                Y 이동량 (m)
                <input
                  type="number"
                  step="any"
                  required
                  value={offsetY}
                  onChange={(ev) => setOffsetY(ev.target.value)}
                />
              </label>
              <label>
                이동 사유
                <input
                  required
                  value={moveReason}
                  onChange={(ev) => setMoveReason(ev.target.value)}
                />
              </label>
              <button
                className="action"
                disabled={
                  !moveReason.trim() ||
                  !offsetX.trim() ||
                  !offsetY.trim() ||
                  !(Math.hypot(Number(offsetX), Number(offsetY)) > 0)
                }
              >
                이동 미리보기
              </button>
            </fieldset>
          </form>
        )}

        <form
          onSubmit={(ev) => {
            ev.preventDefault()
            command(
              {
                type: 'set_property',
                entity_id: e.entity_id,
                property: {
                  key,
                  value: state === 'unknown' ? null : Number(raw),
                  unit: propertyUnits[key],
                  state,
                  evidence_ids: [],
                },
                requirement_ids: [],
              },
              '사용자가 제원 변경',
            )
          }}
        >
          <fieldset disabled={disabled || e.locked || !keys.length}>
            <legend>제원 변경</legend>
            <label>
              속성 키
              <select
                value={key ?? ''}
                onChange={(ev) => {
                  setKey(ev.target.value as typeof key)
                  setRaw('')
                  setState('assumed')
                }}
              >
                {keys.map((k) => (
                  <option key={k} value={k}>
                    {parameterLabels[k]} ({propertyUnits[k]})
                  </option>
                ))}
              </select>
            </label>
            <label>
              값 상태
              <select
                value={state}
                onChange={(ev) => setState(ev.target.value as typeof state)}
              >
                <option value="assumed">가정</option>
                <option value="known">확인</option>
                <option value="unknown" disabled={resizesFootprint}>
                  미확인
                </option>
              </select>
            </label>
            {dimension && (
              <small>
                {resizesFootprint
                  ? '시설 중심과 방향을 유지하며 해당 변의 길이를 조정합니다.'
                  : e.footprint_mode === 'reference' || !e.catalog_item_id
                    ? '참조 형상의 제원에 기록합니다.'
                    : '이전 배치의 형상 연동 여부는 서버가 생성 이력에서 확인합니다.'}
              </small>
            )}
            <label>
              속성 값
              <input
                type="number"
                step="any"
                disabled={state === 'unknown'}
                required={state !== 'unknown'}
                placeholder={String(existing?.value ?? '미확인')}
                value={raw}
                onChange={(ev) => setRaw(ev.target.value)}
              />
            </label>
            <button
              className="action"
              disabled={
                state !== 'unknown' &&
                (!raw.trim() ||
                  !Number.isFinite(Number(raw)) ||
                  (resizesFootprint && Number(raw) <= 0))
              }
            >
              {e.kind === 'building' && e.cad_class ? '속성 미리보기' : '속성 저장'}
            </button>
          </fieldset>
        </form>
        <form
          onSubmit={(ev) => {
            ev.preventDefault()
            command(rotationCommand(e, Number(angle)), '모델 XY 평면 회전')
          }}
        >
          <fieldset
            disabled={disabled || e.locked || e.geometry.type === 'point'}
          >
            <legend>회전</legend>
            <label>
              회전 각도
              <input
                required
                type="number"
                step="any"
                value={angle}
                onChange={(ev) => setAngle(ev.target.value)}
              />
            </label>
            <small>
              {e.geometry.type === 'point'
                ? '점 객체에는 회전할 평면 형상이 없습니다.'
                : '형상의 경계 상자 중심 기준 · 반시계 방향 (+°)'}
            </small>
            <button
              className="action"
              disabled={!angle.trim() || Number(angle) % 360 === 0}
            >
              회전 적용
            </button>
          </fieldset>
        </form>
        </>}
        <fieldset disabled={disabled}>
          <legend>잠금과 삭제</legend>
          <label>
            변경 이유
            <input
              value={reason}
              onChange={(ev) => setReason(ev.target.value)}
              placeholder="변경 이유 입력"
            />
          </label>
          <button
            className="action"
            disabled={!reason.trim()}
            onClick={() =>
              command(
                {
                  type: 'set_lock',
                  entity_id: e.entity_id,
                  locked: !e.locked,
                  reason: reason.trim(),
                  requirement_ids: [],
                },
                reason.trim(),
              )
            }
          >
            {e.locked ? '잠금 해제' : '잠금'}
          </button>
          {deleting ? (
            <>
              <p>이 버전에서 선택한 객체를 삭제합니다.</p>
              <button
                className="action danger"
                disabled={e.locked || !reason.trim()}
                onClick={() =>
                  command(
                    {
                      type: 'delete_entity',
                      entity_id: e.entity_id,
                      reason: reason.trim(),
                      requirement_ids: [],
                    },
                    reason.trim(),
                  )
                }
              >
                삭제 확정
              </button>
              <button className="action" onClick={() => setDeleting(false)}>
                취소
              </button>
            </>
          ) : (
            <button
              className="action danger"
              disabled={e.locked || !reason.trim()}
              onClick={() => setDeleting(true)}
            >
              객체 삭제
            </button>
          )}
        </fieldset>
      </div>
    </details>
  )
}
