import type { Domain } from '@groundcheck/contracts'
import { useMemo } from 'react'
import type { Item, Landscape } from './siteModel'
import './route.css'

function Station({
  route,
  index,
}: {
  route: Domain['RoutePath']
  index: number
}) {
  const run = route.runs[index]
  const e = route.source.edges[run.edge]
  return (
    <div className="route-station">
      <strong>
        {run.edge + 1}번 ·{' '}
        {e?.kind === 'arc' ? '원호' : e?.kind === 'line' ? '직선' : '표시곡선'}
      </strong>
      <span>
        매개 구간 {run.t0.toFixed(6)} – {run.t1.toFixed(6)}
      </span>
      {e?.radius_m !== undefined && (
        <span>
          반경 {e.radius_m.toFixed(6)} m ·{' '}
          {e.sweep_rad! > 0 ? '반시계' : '시계'} 방향
        </span>
      )}
      {e?.kind === 'ellipse' && e.major && e.minor && (
        <span>
          반축 {Math.hypot(...e.major).toFixed(5)} /{' '}
          {Math.hypot(...e.minor).toFixed(5)} m · 회전{' '}
          {((e.sweep_rad! * 180) / Math.PI).toFixed(4)}°
        </span>
      )}
      {[run.points[0], run.points.at(-1)!].map((p, j) => (
        <span key={j}>
          {j ? '끝점' : '시점'}　{p.map((u) => u.toFixed(5)).join(' / ')} m
        </span>
      ))}
      {run.shared && <span>표시 구간 공유 · {run.shared.join(' · ')}</span>}
    </div>
  )
}

function Links({
  state,
  links,
}: {
  state: Landscape
  links: Domain['AnnexLink'][]
}) {
  if (!links.length) return null
  const map = new Map(state.items.map((i) => [i.id, i]))
  return (
    <details>
      <summary>이웃 원선과 근거 {links.length}건</summary>
      <div className="route-links">
        {links.map((l, j) => {
          const target = map.get(l.target)
          return (
            <button
              key={j}
              type="button"
              disabled={!target}
              onClick={() => target && state.locate(target)}
            >
              <b>{l.target}</b>
              <span>
                {l.relation}
                {l.distance_m !== undefined &&
                  ' · ' + l.distance_m.toFixed(4) + ' m'}
              </span>
            </button>
          )
        })}
      </div>
    </details>
  )
}

export function RoutePanel({ state }: { state: Landscape }) {
  const i = state.active
  if (i?.surface)
    return <Links key={i.id} state={state} links={i.surface.links} />
  if (!i?.route) return null
  const { route: r, proposal: c } = i
  const part = state.groundPart
  const source = r.source
  const peer =
    c && state.items.find((t) => t.id === 'base/' + c.boundary.handle)
  const frame =
    r.frame && state.site.layers.annex?.frames.find((x) => x.path === r.frame)
  return (
    <div
      key={i.id}
      className="site-ink route-evidence"
      data-testid="route-evidence"
      data-site-id={i.id}
      data-slot={part}
    >
      <div>
        <b>{source.layer}</b> · {source.kind} {source.handle}
      </div>
      {frame && (
        <span>
          배치 {frame.path} · {frame.names.join(' › ')}
        </span>
      )}
      <div className="route-readout">
        <span>{source.closed ? '폐합 원선' : '열린 원선'}</span>
        <strong>
          {r.length_m === null
            ? '해석 연장 미확인'
            : r.length_m.toFixed(6) + ' m'}
        </strong>
      </div>
      {r.unused_end_bulge !== undefined && r.unused_end_bulge !== 0 && (
        <p>
          마지막 bulge {r.unused_end_bulge.toFixed(8)} · 폐합 호는 만들지
          않습니다.
        </p>
      )}
      {c && (
        <section
          className="route-alternative"
          data-visible={!!state.proposalVisible}
        >
          <b>{state.proposalVisible ? '결합 후보 비교 중' : '도로 원선'}</b>
          <div>
            구역계 {c.boundary.handle} · {c.boundary.edge + 1}번 구간{' '}
            {c.closing_length_m.toFixed(6)} m
          </div>
          <div>
            후보 면적 <strong>{c.area_m2.toFixed(6)} m²</strong>
          </div>
          <p>
            두 도면 요소가 공유한 원선을 기준으로 검토합니다. 대지 경계·포장
            물량에 반영되지 않습니다.
          </p>
          <div className="site-actions">
            <button
              onClick={state.toggleProposal}
              aria-pressed={!!state.proposalVisible}
            >
              {state.proposalVisible ? '원선만 보기' : '결합 후보 비교'}
            </button>
            {peer && (
              <button onClick={() => state.locate(peer)}>구역계로 이동</button>
            )}
          </div>
        </section>
      )}
      <div className="site-actions">
        <select
          aria-label="경로의 원문 구간"
          value={part ?? ''}
          onChange={(e) =>
            state.inspectGround?.(
              e.target.value === '' ? undefined : +e.target.value,
            )
          }
        >
          <option value="">전체 경로 · {r.runs.length}구간</option>
          {r.runs.map((q, k) => (
            <option key={k} value={k}>
              {q.edge + 1}번 · {q.points.length > 2 ? '곡선' : '직선'}{' '}
              {q.shared ? ' · 공유' : ''}
            </option>
          ))}
        </select>
        {part !== undefined && (
          <button onClick={() => state.inspectGround?.(part, true)}>
            구간 확대
          </button>
        )}
        <button onClick={state.toggleOverlay} aria-pressed={state.overlay}>
          원선 겹치기
        </button>
      </div>
      {part !== undefined && r.runs[part] && <Station route={r} index={part} />}
      {r.notes.map((q, j) => (
        <div key={j}>{q}</div>
      ))}
      <p>상대 지면 0 m · 재료, 단차와 실제 통행 폭은 미확정입니다.</p>
      <Links state={state} links={r.links} />
    </div>
  )
}

function groundOptions(items: Item[]) {
  const routes: Item[] = [],
    faces: Item[] = [],
    notes: Item[] = []
  const ids = new Set(
    items.filter((i) => i.route || i.surface).map((i) => i.id),
  )
  for (const i of items) {
    if (i.surface) faces.push(i)
    else if (i.route && (i.route.role === 'border' || i.route.role === 'road'))
      routes.push(i)
    else if (
      i.annex &&
      (i.annex.label || i.annex.source.kind === 'LEADER') &&
      i.annex.links.some((l) => ids.has(l.target))
    )
      notes.push(i)
  }
  return [
    { label: '도로와 구역계', rows: routes },
    { label: '포장과 수경시설', rows: faces },
    { label: '관련 주석', rows: notes },
  ].filter((g) => g.rows.length)
}

export function GroundJumps({
  items,
  open,
}: {
  items: Item[]
  open: (i: Item) => void
}) {
  const groups = useMemo(() => groundOptions(items), [items])
  if (!groups.length) return null
  return (
    <select
      className="site-layer route-jump"
      aria-label="지면 원선 바로 찾기"
      value=""
      onChange={(e) => {
        const item = items.find((i) => i.id === e.target.value)
        if (item) open(item)
      }}
    >
      <option value="" disabled>
        도로 · 포장 · 수경
      </option>
      {groups.map((g) => (
        <optgroup key={g.label} label={g.label}>
          {g.rows.map((i) => (
            <option key={i.id} value={i.id}>
              {i.label} · {i.path}
              {i.surface
                ? ' · ' + i.surface.area_m2.toFixed(2) + ' m²'
                : i.proposal
                  ? ' · 원선과 결합 후보'
                  : ''}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  )
}
