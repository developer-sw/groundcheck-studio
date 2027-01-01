import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import type { Edit } from './api'
import type { Entity } from './model'
import { metres, resolveBuilding, stateLabel } from './buildingHeight'

export function BuildingMetrics({ entity }: { entity: Entity }) {
  const b = resolveBuilding(entity)
  const formula =
    b.source === 'floors'
      ? b.floors + '층 × ' + metres(b.floorHeight)
      : b.source === 'vertical'
        ? '상단 − 하단 표고'
        : b.source === 'height_m'
          ? '높이 속성'
          : b.conflict
            ? '상하단 표고와 높이 근거를 다시 검토하세요.'
            : b.floors
              ? '층수만으로 높이를 결정할 수 없습니다.'
              : '높이 근거가 없습니다.'
  return (
    <div
      className="building-metrics"
      data-testid="building-height"
      data-height-m={b.heightM}
      data-height-state={b.heightState}
      data-base-m={b.baseM}
      data-base-state={b.baseState}
      data-source={b.source}
    >
      <div>
        <small>물리 높이</small>
        <strong>{metres(b.heightM)}</strong>
        {b.heightM !== null && <span>{stateLabel[b.heightState]}</span>}
      </div>
      <div>
        <small>하단 표고</small>
        <strong>{metres(b.baseM)}</strong>
        {b.baseM !== null && <span>{stateLabel[b.baseState]}</span>}
      </div>
      <div>
        <small>{b.conflict ? '근거 충돌' : '높이 근거'}</small>
        <span role={b.conflict ? 'alert' : undefined}>{formula}</span>
      </div>
    </div>
  )
}

type HeightKey = 'floor_height_m' | 'base_elevation_m'
function reading(key: HeightKey, value: number | null): Domain['TypedValue'] {
  return {
    key,
    value,
    unit: 'm',
    state: value === null ? 'unknown' : 'assumed',
    evidence_ids: [],
  }
}

export function BuildingHeightEdit({
  entity,
  disabled,
  commit,
}: {
  entity: Entity
  disabled: boolean
  commit: (edit: Edit) => void
}) {
  const [floor, setFloor] = useState('')
  const [base, setBase] = useState('')
  const current = resolveBuilding(entity)
  const edits: Domain['TypedValue'][] = []
  if (floor.trim() && Number(floor) !== current.floorHeight)
    edits.push(reading('floor_height_m', Number(floor)))
  if (base.trim() && Number(base) !== current.baseM)
    edits.push(reading('base_elevation_m', Number(base)))
  const invalid = edits.some(
    (v) =>
      !Number.isFinite(v.value) ||
      (v.key === 'floor_height_m' && Number(v.value) <= 0),
  )
  const draft = resolveBuilding({
    ...entity,
    properties: [
      ...edits,
      ...entity.properties.filter((p) => !edits.some((v) => p.key === v.key)),
    ],
  })
  function preview(changes: Domain['TypedValue'][]) {
    commit({
      commands: changes.map((property) => ({
        type: 'set_property',
        entity_id: entity.entity_id,
        property,
        requirement_ids: [],
      })),
      reason: '건물 층고 및 하단 표고 가정 검토',
    })
  }
  const blocked = invalid || draft.conflict || !edits.length
  return (
    <form
      className="building-edit"
      onSubmit={(event) => {
        event.preventDefault()
        if (!blocked) preview(edits)
      }}
    >
      <fieldset disabled={disabled || entity.locked}>
        <legend>건물 높이 가정 · 원문 {current.floors}층</legend>
        <div>
          <label>
            가정 층고 (m)
            <input
              type="number"
              step="any"
              placeholder={String(current.floorHeight ?? '미확인')}
              value={floor}
              onChange={(event) => setFloor(event.target.value)}
            />
          </label>
          <label>
            가정 하단 표고 (m)
            <input
              type="number"
              step="any"
              placeholder={String(current.baseM ?? '미확인')}
              value={base}
              onChange={(event) => setBase(event.target.value)}
            />
          </label>
          <button className="action primary" disabled={blocked}>
            건물 높이 미리보기
          </button>
          {(['floor_height_m', 'base_elevation_m'] as const).map((key) =>
            entity.properties.some(
              (p) => p.key === key && p.state === 'assumed',
            ) ? (
              <button
                key={key}
                type="button"
                className="action"
                onClick={() => preview([reading(key, null)])}
              >
                {key === 'floor_height_m' ? '층고' : '하단 표고'} 가정 해제
              </button>
            ) : null,
          )}
        </div>
        <small role="status">
          {invalid
            ? '층고는 양수로, 하단 표고는 유효한 숫자로 입력하세요.'
            : draft.conflict
              ? '기록된 표고 또는 높이와 충돌합니다. 기존 근거를 먼저 확인하세요.'
              : edits.length
                ? '후보 높이 ' +
                  metres(draft.heightM) +
                  ' · 하단 표고 ' +
                  metres(draft.baseM)
                : '입력한 값만 변경합니다. 가정을 해제해도 층수와 원문은 남습니다.'}
        </small>
      </fieldset>
    </form>
  )
}
