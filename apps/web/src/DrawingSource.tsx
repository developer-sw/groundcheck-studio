import { useMemo, useState } from 'react'
import type { Domain } from '@groundcheck/contracts'

type Candidate = Domain['ImportCandidate']
type Feature = NonNullable<Candidate['feature']>
type XY = [number, number]

function isXY(value: unknown): value is XY {
  return (
    Array.isArray(value) && value.length === 2 && value.every(Number.isFinite)
  )
}

function points(f: Feature): XY[] {
  const g = f.geometry
  if (g?.type === 'point') return [g.coordinates]
  if (g?.type === 'polyline') return g.coordinates
  if (g?.type === 'polygon') return g.rings.flat()
  const { source_anchor: anchor, source_baseline: baseline } = f.attributes
  if (!isXY(anchor)) return []
  return Array.isArray(baseline) &&
    baseline.length === 2 &&
    baseline.every(isXY)
    ? [anchor, ...baseline]
    : [anchor]
}
function frame(features: Feature[], turns: number, zoom: number) {
  let left = Infinity,
    right = -Infinity,
    top = Infinity,
    bottom = -Infinity
  for (const f of features)
    for (const [x, y] of points(f)) {
      const [u, v] = [
        [x, -y],
        [y, x],
        [-x, y],
        [-y, -x],
      ][turns]
      left = Math.min(left, u)
      right = Math.max(right, u)
      top = Math.min(top, v)
      bottom = Math.max(bottom, v)
    }
  if (!Number.isFinite(left)) return { box: '-10 -10 20 20', radius: 0.1 }
  const span = Math.max(right - left, bottom - top) || 1
  const width = (Math.max(right - left, span * 0.3) * 1.15) / zoom,
    height = (Math.max(bottom - top, span * 0.3) * 1.15) / zoom
  return {
    box: [
      (right + left - width) / 2,
      (top + bottom - height) / 2,
      width,
      height,
    ].join(' '),
    radius: Math.max(width, height) / 100,
  }
}
function shape(f: Feature, radius: number) {
  const g = f.geometry
  if (g?.type === 'polygon')
    return (
      <path
        fillRule="evenodd"
        d={g.rings
          .map((r) => 'M' + r.map((p) => p.join(' ')).join('L') + 'Z')
          .join('')}
      />
    )
  if (g?.type === 'polyline')
    return (
      <polyline
        fill="none"
        points={g.coordinates.map((p) => p.join(',')).join(' ')}
      />
    )
  const [anchor, start, end] = points(f)
  if (!anchor) return null
  return (
    <>
      {start && end && (
        <polyline
          fill="none"
          points={[start.join(','), end.join(',')].join(' ')}
        />
      )}
      <circle cx={anchor[0]} cy={anchor[1]} r={radius} />
    </>
  )
}

export function DrawingSource({
  candidates,
  selected,
  onSelect,
  kind,
}: {
  candidates: Candidate[]
  selected: string | null
  onSelect: (id: string) => void
  kind: 'dxf' | 'ifc'
}) {
  const [search, setSearch] = useState(''),
    [turn, setTurn] = useState(0),
    [zoom, setZoom] = useState(1),
    [focus, setFocus] = useState(false)
  const features = useMemo(
    () =>
      candidates.flatMap((c) =>
        c.feature ? [{ id: c.candidate_id, f: c.feature }] : [],
      ),
    [candidates],
  )
  const chosen = features.find((c) => c.id === selected)
  const view = useMemo(
    () =>
      frame(
        focus && chosen && points(chosen.f).length
          ? [chosen.f]
          : features.map((c) => c.f),
        turn,
        zoom,
      ),
    [features, chosen, turn, zoom, focus],
  )
  const visible = features.filter((c) =>
    [c.f.key, c.f.layer, c.f.label].some((v) =>
      v.toLowerCase().includes(search.toLowerCase()),
    ),
  )
  const idLabel = kind === 'dxf' ? 'DXF handle' : 'IFC GlobalId'
  return (
    <section className="drawing-source" data-testid="drawing-source">
      <div className="source-toolbar">
        <h3>원본 좌표 평면</h3>
        <button
          onClick={() => {
            setFocus(false)
            setZoom(1)
            setTurn(0)
          }}
        >
          전체 보기
        </button>
        <button
          disabled={!chosen || !points(chosen.f).length}
          onClick={() => {
            setFocus(true)
            setZoom(1)
          }}
        >
          선택 확대
        </button>
        <button
          aria-label="도면 확대"
          onClick={() => setZoom((v) => Math.min(20, v * 1.4))}
        >
          ＋
        </button>
        <button
          aria-label="도면 축소"
          onClick={() => setZoom((v) => Math.max(0.15, v / 1.4))}
        >
          −
        </button>
        <button onClick={() => setTurn((v) => (v + 1) % 4)}>90° 회전</button>
      </div>
      <svg
        role="img"
        aria-label="원본 좌표와 선택한 요소"
        viewBox={view.box}
        className="source-geometry"
      >
        <g transform={`rotate(${turn * 90}) scale(1 -1)`}>
          {features.map(({ id, f }) => (
            <g
              key={id}
              className={id === selected ? 'selected' : ''}
              data-source-key={f.key}
              onClick={() => onSelect(id)}
            >
              <title>
                {f.label} · {f.key}
              </title>
              {shape(f, view.radius)}
            </g>
          ))}
          {chosen && (
            <g pointerEvents="none" className="selected">
              {shape(chosen.f, view.radius)}
            </g>
          )}
        </g>
      </svg>
      <label>
        원본 요소 찾기
        <input
          placeholder={idLabel + ' 또는 레이어'}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </label>
      <select
        aria-label={idLabel + ' 선택'}
        value={chosen?.id ?? ''}
        onChange={(e) => onSelect(e.target.value)}
      >
        <option value="" disabled>
          원본 요소 선택
        </option>
        {visible.map(({ id, f }) => (
          <option key={id} value={id}>
            {f.key} · {f.label}
          </option>
        ))}
      </select>
      {chosen && (
        <details key={chosen.id} open className="feature-meta">
          <summary>
            {idLabel} <code>{chosen.f.key}</code>
          </summary>
          <p>
            {chosen.f.label} · {chosen.f.layer}
          </p>
          {!chosen.f.geometry && <p>평면 형상 없음</p>}
          <dl>
            {Object.entries(chosen.f.attributes).map(([key, value]) => (
              <div key={key}>
                <dt>{key}</dt>
                <dd>
                  {typeof value === 'string' ? value : JSON.stringify(value)}
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </section>
  )
}
