import { useState, useMemo } from 'react'
import type { Item, Landscape } from './siteModel'
import {
  type Trace,
  type InkRole,
  type Machine,
  colors,
  enabled,
  tracePoints,
  traceName,
  drawingY,
} from './siteEquipment'
import './equipment.css'

const roleLabel: Record<InkRole, string> = {
  body: '본체',
  safety: '안전거리',
  dimension: '치수',
  axis: '중심선',
  hatch: '해치',
  label: '문자 기준점',
}
const zoneOf = (m: Machine) =>
  (m.unit.caption?.label ?? '명칭 미확인') +
  (m.unit.caption?.gap_m ? ' 후보' : '') +
  ' · ' +
  (m.unit.zone ?? '구역 미확인')
export function EquipmentJumps({
  items,
  open,
}: {
  items: Item[]
  open: (x: Item) => void
}) {
  const zones = useMemo(() => {
    const zones = new Map<string, Item[]>()
    for (const i of items) {
      if (!i.equipment) continue
      const zone = zoneOf(i.equipment)
      if (!zones.has(zone)) zones.set(zone, [])
      zones.get(zone)!.push(i)
    }
    return [...zones]
  }, [items])
  if (!zones.length) return null
  return (
    <select
      className="site-layer equipment-jump"
      value=""
      aria-label="놀이·운동시설 바로 찾기"
      onChange={(e) => {
        const selected = items.find((i) => i.id === e.target.value)
        if (selected) open(selected)
      }}
    >
      <option value="" disabled>
        놀이·운동시설
      </option>
      {zones.map(([zone, group]) => {
        const area = items.find(
          (i) =>
            i.area?.kind === 'detail' &&
            i.path === group[0].equipment!.unit.zone,
        )
        return (
          <optgroup key={zone} label={zone}>
            {area && (
              <option value={area.id}>구역 보기 · {group.length}배치</option>
            )}
            {group.map((i) => (
              <option key={i.id} value={i.id}>
                {i.label} · {i.path}
              </option>
            ))}
          </optgroup>
        )
      })}
    </select>
  )
}

export function SafetyToggle({ state }: { state: Landscape }) {
  const mask = state.display.equipment
  return (
    <button
      type="button"
      data-testid="equipment-safety"
      aria-pressed={enabled(mask, 'safety')}
      onClick={() =>
        state.setEquipment?.({ ...mask, safety: !enabled(mask, 'safety') })
      }
    >
      안전거리선
    </button>
  )
}

function Source({ trace, state }: { trace: Trace; state: Landscape }) {
  const { run, index } = trace
  const record = run.parts.get(run.batch.handles[index])
  const sp = run.batch.spline
  const p = tracePoints(trace)
  return (
    <div
      data-testid="equipment-source"
      data-path={traceName(trace)}
      className="equipment-note"
    >
      <strong>{traceName(trace)}</strong>　{run.batch.kind} · {run.batch.layer}
      <p>
        {roleLabel[run.batch.role]} ·{' '}
        {record?.text ?? (run.batch.closed ? '닫힌 기호' : '열린 경로')} ·
        표시점 {p.length}개
        {record?.parts && <> · 경계 {record.parts.length}개</>}
      </p>
      {sp && (
        <p>
          {sp.degree}차 · 매듭 {sp.knots} · 제어점 {sp.controls} · 가중치{' '}
          {sp.weights} · 적합점 {sp.fit} · {sp.periodic ? '주기' : '비주기'}{' '}
          (변환본)
        </p>
      )}
      {record?.pattern && (
        <p>
          {record.pattern} · 중첩 깊이 {record.depths?.join(' / ')} ·{' '}
          {record.boundary_refs?.flat().join(' · ') || '참조 경계 미기록'} ·{' '}
          {record.hatch_note ??
            (record.faces
              ? '평면 채움'
              : '무늬 선 ' + (record.strokes?.length ?? 0) + '개')}
        </p>
      )}
      {record?.widths_bulges && (
        <p>
          원본 정점 {record.widths_bulges.length}개 · 유효 호{' '}
          {
            record.widths_bulges.filter(
              (v, j, a) => v[2] && (run.batch.closed || j < a.length - 1),
            ).length
          }
          개
        </p>
      )}
      <div className="site-actions">
        <button type="button" onClick={() => state.examine?.(trace, true)}>
          원선 확대
        </button>
        <button type="button" onClick={() => state.locate(state.active!)}>
          기구 전체
        </button>
      </div>
      <details>
        <summary>모형 공간의 삽입 경로와 변환</summary>
        {run.frame.chain.map((step, index) => (
          <div key={index}>
            {run.frame.names[index]} · {step.handle} → {step.definition_id}
            <br />
            기준 {step.base.join(' / ')} · 삽입 {step.insert.join(' / ')} · 축척{' '}
            {step.scale.join(' / ')} · 회전 {step.rotation_deg}° · 법선{' '}
            {step.extrusion.join(' / ')}
          </div>
        ))}
        시작 XY {p[0].map((v) => v.toFixed(7)).join(' / ')} m · 끝 XY{' '}
        {p
          .at(-1)!
          .map((v) => v.toFixed(7))
          .join(' / ')}{' '}
        m
        {record?.widths_bulges && (
          <p>
            도면상 폭과 bulge · 시작 / 끝 / bulge
            {record.widths_bulges.slice(0, 64).map((v, j) => (
              <span key={j}>
                <br />
                {record.vertex_handles?.[j] ?? j + 1}　{v.join(' / ')}
                {j === record.widths_bulges!.length - 1 && !run.batch.closed
                  ? ' · 마지막 호 미사용'
                  : ''}
                {record.tangents_deg?.[j] != null
                  ? ' · 접선 ' + record.tangents_deg[j] + '°'
                  : ''}
              </span>
            ))}
            {record.widths_bulges.length > 64 && ' · 첫 64개 표시'}
          </p>
        )}
      </details>
    </div>
  )
}

function Selection({ machine, state }: { machine: Machine; state: Landscape }) {
  const [filter, search] = useState('')
  const selection = state.trace
  const list = useMemo(() => {
    const q = filter.toLowerCase().trim()
    const result: Trace[] = []
    for (const run of machine.runs) {
      const all =
        !q ||
        [
          run.frame.path,
          run.batch.kind,
          run.batch.layer,
          roleLabel[run.batch.role],
        ].some((x) => x.toLowerCase().includes(q))
      for (let i = 0; i < run.batch.handles.length; i++) {
        if (
          all ||
          (run.frame.path + '/' + run.batch.handles[i])
            .toLowerCase()
            .includes(q)
        )
          result.push({ run, index: i })
      }
    }
    return result
  }, [filter, machine])
  const pos = selection
    ? list.findIndex(
        (t) => t.run === selection.run && t.index === selection.index,
      )
    : -1
  function step(n: number) {
    if (!list.length) return
    state.examine?.(list[(n + list.length) % list.length])
  }
  return (
    <>
      <div className="site-actions">
        <input
          type="search"
          placeholder="기구 내부 핸들 · 경로 · 유형 · 레이어"
          aria-label="기구 내부 원문 검색"
          value={filter}
          onChange={(e) => search(e.target.value)}
          onKeyDown={(e) => {
            if (!e.nativeEvent.isComposing && e.key === 'Enter') {
              e.preventDefault()
              step(0)
            }
          }}
        />
        <button
          type="button"
          disabled={!list.length}
          onClick={() => step(pos === -1 ? -1 : pos - 1)}
        >
          이전 원선
        </button>
        <span>
          {pos < 0 ? '—' : pos + 1} / {list.length}
        </span>
        <button
          type="button"
          disabled={!list.length}
          onClick={() => step(pos + 1)}
        >
          다음 원선
        </button>
      </div>
      {!list.length && (
        <span>일치하는 표시 경로가 없습니다. 보류 원문도 확인하세요.</span>
      )}
      {selection && <Source trace={selection} state={state} />}
    </>
  )
}

export function EquipmentPanel({ state }: { state: Landscape }) {
  const {
    active,
    items,
    display: { equipment: mask },
  } = state
  if (!active) return null
  const machine = active.equipment
  if (!machine) {
    if (active.area?.kind !== 'detail') return null
    const units = items.filter((i) => i.equipment?.unit.zone === active.path)
    if (!units.length) return null
    return (
      <div className="equipment-panel">
        <strong>
          {zoneOf(units[0].equipment!)} · 표시 중심 기준 {units.length}배치
        </strong>
        <div className="site-actions">
          {units.map((i) => (
            <button type="button" key={i.id} onClick={() => state.locate(i)}>
              {i.label} · {i.path}
            </button>
          ))}
        </div>
      </div>
    )
  }
  const { unit, held } = machine
  const { safety, caption } = unit
  const area = items.find(
    (i) => i.area?.kind === 'detail' && i.path === unit.zone,
  )
  const counts = new Map<InkRole, number>()
  for (const { batch } of machine.runs)
    counts.set(batch.role, (counts.get(batch.role) ?? 0) + batch.handles.length)
  const primary = state.site.drawings.find((s) => s.role === 'base')
  const dwg = state.site.layers.annex?.origins?.find(
    (s) => s.drawing === 'base',
  )
  return (
    <section
      className="equipment-panel"
      data-testid="equipment-panel"
      data-item={active.id}
    >
      <div className="equipment-header">
        <strong>{zoneOf(machine)}</strong>
        {state.focusBody && (
          <button type="button" onClick={state.focusBody}>
            본체 확대
          </button>
        )}
        {area && (
          <button type="button" onClick={() => state.locate(area)}>
            상세 구역 보기
          </button>
        )}
      </div>
      <div className="site-facts">
        <div>
          <b>배치 1개 · 원문 {unit.leaves.toLocaleString('ko')}건</b>
          <br />
          중첩 배치 {unit.frames.length - 1}회 · 표시 보류 {held.length}건
          {unit.zone_relation && (
            <div>
              표시 원선 {unit.stroke_count?.toLocaleString('ko')}건 ·{' '}
              {
                {
                  inside: '구역 안',
                  contact: '경계 접촉',
                  crossing: '경계 안팎에 걸침',
                  outside: '구역 밖',
                }[unit.zone_relation]
              }
            </div>
          )}
          {unit.labels.map((n) => (
            <div key={n.path}>
              {n.text} · {n.path}
            </div>
          ))}
        </div>
        <div>
          <b>평면 근거 · 기구 높이 미확정</b>
          <br />
          도면 Z{' '}
          {unit.z_range_m?.map((v) => v.toFixed(6)).join(' ~ ') ?? '미확인'} m ·
          3D 기준면 위 {drawingY * 1000} mm 표시는 화면 구분용
        </div>
        {caption && (
          <div>
            시설도 인출선 {caption.leader} → {caption.handle}
            <br />
            {caption.gap_m > 0
              ? '구역 바깥 ' +
                (caption.gap_m * 1000).toFixed(3) +
                ' mm · 근접 후보'
              : '인출점이 경계 안 또는 접점'}
          </div>
        )}
      </div>
      <div className="site-actions" aria-label="모든 기구의 표시 항목">
        <span>전체 기구 표시</span>
        {Array.from(counts, ([k, n]) => (
          <button
            key={k}
            type="button"
            aria-pressed={enabled(mask, k)}
            onClick={() =>
              state.setEquipment?.({ ...mask, [k]: !enabled(mask, k) })
            }
          >
            <i
              style={{
                background:
                  k === 'body' && unit.kind === 'exercise'
                    ? colors.exercise
                    : colors[k],
              }}
            />
            {roleLabel[k]} {n}
          </button>
        ))}
        <button type="button" onClick={() => state.setEquipment?.({})}>
          기본 표시
        </button>
      </div>
      {safety && (
        <div className="equipment-safety">
          <b>안전거리 선 길이</b>　원선 {safety.raw_m.toFixed(4)} m
          {safety.unique_m != null && (
            <>
              {' '}
              · 중복 제외 {safety.unique_m.toFixed(4)} m　
              <button
                type="button"
                aria-pressed={!!mask?.merged}
                onClick={() =>
                  state.setEquipment?.({
                    ...mask,
                    safety: true,
                    merged: !mask?.merged,
                  })
                }
              >
                {mask?.merged ? '원선으로 복귀' : '겹침 정리본 보기'}
              </button>
            </>
          )}
          <p>
            기호의 중복과 접점을 검토합니다. 안전구역의 유효성·시공 간섭은
            미판정입니다.
          </p>
          {safety.ends ? (
            <details>
              <summary>
                열린 끝점 {safety.ends.length}개 · 다른 선 내부 접촉{' '}
                {safety.ends.filter((x) => x.relation === 'interior').length} ·
                틈 {safety.ends.filter((x) => x.relation === 'gap').length}
              </summary>
              <p>
                각 끝점에서 가장 가까운 다른 원선까지의 거리입니다. 수치 오차
                0.00001 mm 이내만 접촉으로 보고 원본은 닫지 않습니다.
              </p>
              {safety.ends
                .filter((e) => e.relation !== 'endpoint')
                .map((e) => (
                  <div key={e.path + e.end}>
                    {e.path} {e.end ? '끝' : '시작'} →{' '}
                    {e.target
                      ? e.target + (e.arc ? ' 호' : ' 선')
                      : '같은 경로의 반대쪽 끝'}{' '}
                    ·{' '}
                    {e.relation === 'interior'
                      ? '내부 접촉'
                      : e.relation === 'gap'
                        ? '틈'
                        : '다른 경로 없음'}{' '}
                    {e.gap_m != null ? (e.gap_m * 1000).toFixed(7) + ' mm' : ''}
                  </div>
                ))}
            </details>
          ) : (
            <p>끝점 접촉 검토 보류 · 원선 종류와 축척 확인 필요</p>
          )}
        </div>
      )}
      <Selection machine={machine} state={state} key={active.id} />
      {unit.warnings.map((message, i) => (
        <p key={i}>{message}</p>
      ))}
      {held.length > 0 && (
        <details>
          <summary>표시 보류 · 원문과 사유 {held.length}건</summary>
          {held.map(({ frame, source }, i) => (
            <div key={i}>
              {frame.path}/{source.handle} · {source.kind} ·{' '}
              {source.reason === 'coincident arc angles'
                ? '시작각과 끝각 일치 · 원 전체로 해석하지 않음'
                : source.reason}
              {source.angles && (
                <>
                  {' '}
                  · {source.angles.join('° / ')}° · 반지름 {source.radius} 도면
                  단위
                </>
              )}
            </div>
          ))}
        </details>
      )}
      <details>
        <summary>도면 판본 · 모형 공간</summary>
        <div>
          변환본 {primary?.source_version_id} · {primary?.sha256}
        </div>
        {dwg?.originals.map((src) => (
          <div key={src.source_version_id}>
            원본 {src.source_version_id} · {src.sha256}
          </div>
        ))}
        {unit.frames[0]?.chain[0] && (
          <div>
            최상위 삽입 XYZ {unit.frames[0].chain[0].insert.join(' / ')} 도면
            단위 · 보정 후 원선 범위로 이동합니다.
          </div>
        )}
      </details>
    </section>
  )
}
