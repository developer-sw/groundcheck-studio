import { useEffect, useMemo, useState } from 'react'
import type { Domain } from '@groundcheck/contracts'

import { useQuery } from '@tanstack/react-query'
import { definitions as cadDefinitions, instanceReader } from './cadEdition'
import { visitCadPaths } from './cadDisplayPaths'
import { CadAreaReview } from './CadAreaReview'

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
  sourceUnit,
  focusEvidence,
  pinnedQuote,
  projectId,
  sourceId,
}: {
  candidates: Candidate[]
  selected: string | null
  onSelect: (id: string) => void
  kind: 'dxf' | 'ifc'
  projectId: string
  sourceId: string
  focusEvidence?: boolean
  pinnedQuote?: string
  sourceUnit?: string | null
}) {
  const [search, setSearch] = useState(''),
    [turn, setTurn] = useState(0),
    [zoom, setZoom] = useState(1),
    [focus, setFocus] = useState(!!focusEvidence)
  const features = useMemo(
    () =>
      candidates.flatMap((c) =>
        c.feature ? [{ id: c.candidate_id, f: c.feature }] : [],
      ),
    [candidates],
  )
  const [space, setSpace] = useState('model'),
    [layer, setLayer] = useState('')
  const indexed = features.some(
    ({ f }) => f.attributes.space === 'model' || f.attributes.space === 'paper',
  )
  const chosen = features.find((c) => c.id === selected)
  const at = pinnedQuote && chosen ? points(chosen.f)[0] : undefined
  const attrs = chosen?.f.attributes
  const defId =
    attrs?.cad_role === 'instance' && typeof attrs.definition_id === 'string'
      ? attrs.definition_id
      : undefined
  const definitions = useQuery({
    ...cadDefinitions(projectId, {
      source_version_id: sourceId,
      reader_version: instanceReader(attrs?.reader_version)
        ? attrs.reader_version
        : 3,
    }),
    enabled: !!defId,
  })
  const symbol = useMemo(() => {
    if (!chosen || !definitions.data || !defId) return undefined
    const m = chosen.f.attributes.transform
    if (!Array.isArray(m) || m.length !== 16 || !m.every(Number.isFinite))
      return undefined
    const defs = new Map(
      definitions.data.definitions.map((d) => [d.definition_id, d]),
    )
    const root = defs.get(defId)
    if (!root) return undefined
    const paths: XY[][] = []
    const result = visitCadPaths(
      defs,
      root,
      (line) => {
        paths.push(
          line.map(([x, y, z]) => [
            x * m[0] + y * m[4] + z * m[8] + m[12],
            x * m[1] + y * m[5] + z * m[9] + m[13],
          ]),
        )
      },
      { placements: 4096, points: 32000 },
    )
    if (!paths.length || result.limited) return undefined
    return {
      d: paths
        .map((line) => 'M' + line.map((p) => p.join(' ')).join('L'))
        .join(' '),
      bounds: paths.map((line) => ({
        ...chosen.f,
        geometry: { type: 'polyline' as const, coordinates: line },
      })),
    }
  }, [defId, chosen, definitions.data])
  const chosenSpace = chosen?.f.attributes.space
  useEffect(() => {
    if (indexed && typeof chosenSpace === 'string') {
      setSpace(chosenSpace)
      setLayer('')
    }
  }, [chosen?.id, chosenSpace, indexed])
  const displayed = useMemo(
    () =>
      features.filter(
        ({ f }) =>
          !indexed ||
          (f.attributes.space === space && (!layer || f.layer === layer)),
      ),
    [features, indexed, space, layer],
  )
  const fitFeatures = useMemo(() => {
    const working = displayed.filter(
      ({ f }) =>
        f.attributes.cad_role === 'instance' && f.attributes.space === 'model',
    )
    if (working.length && !layer) return working.map(({ f }) => f)
    const shapes = displayed.filter(({ f }) => f.attributes.cad_role !== 'xref')
    return (shapes.length ? shapes : displayed).map(({ f }) => f)
  }, [displayed, layer])
  const view = useMemo(
    () =>
      frame(
        focus && chosen && points(chosen.f).length
          ? (symbol?.bounds ?? [chosen.f])
          : fitFeatures,
        turn,
        zoom,
      ),
    [fitFeatures, chosen, symbol, turn, zoom, focus],
  )
  const visible = displayed.filter((c) =>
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
            if (indexed && typeof chosen?.f.attributes.space === 'string') {
              setSpace(chosen.f.attributes.space)
              setLayer('')
            }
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
      {indexed && (
        <div className="cad-filters">
          <label>
            도면 공간
            <select
              value={space}
              onChange={(e) => {
                setSpace(e.target.value)
                setLayer('')
                setFocus(false)
                setZoom(1)
              }}
            >
              <option value="model">모델 공간</option>
              <option value="paper">배치·수량표</option>
            </select>
          </label>
          <label>
            도면 레이어
            <select
              value={layer}
              onChange={(e) => {
                setLayer(e.target.value)
                setFocus(false)
                setZoom(1)
              }}
            >
              <option value="">전체 레이어</option>
              {[
                ...new Set(
                  features
                    .filter(({ f }) => f.attributes.space === space)
                    .map(({ f }) => f.layer),
                ),
              ]
                .sort()
                .map((l) => (
                  <option key={l}>{l}</option>
                ))}
            </select>
          </label>
        </div>
      )}
      <svg
        role="img"
        aria-label="원본 좌표와 선택한 요소"
        viewBox={view.box}
        className="source-geometry"
      >
        <g transform={`rotate(${turn * 90}) scale(1 -1)`}>
          {displayed.map(({ id, f }) => (
            <g
              key={id}
              className={id === selected ? 'selected' : ''}
              data-source-key={f.key}
              onClick={pinnedQuote ? undefined : () => onSelect(id)}
            >
              <title>
                {f.label} · {f.key}
              </title>
              {shape(f, view.radius)}
            </g>
          ))}
          {chosen && (!indexed || chosen.f.attributes.space === space) && (
            <g pointerEvents="none" className="selected">
              {symbol ? (
                <path data-cad-definition={defId} fill="none" d={symbol.d} />
              ) : (
                shape(chosen.f, view.radius)
              )}
            </g>
          )}
        </g>
        {at && chosen && pinnedQuote && (!indexed || chosenSpace === space) && (
          <g
            pointerEvents="none"
            transform={`rotate(${turn * 90}) translate(${at[0]} ${-at[1]}) rotate(${-turn * 90}) scale(${view.radius})`}
          >
            <line
              x1="0"
              y1="-1"
              x2="0"
              y2="-7"
              stroke="#b4470c"
              strokeWidth=".35"
            />
            <rect
              x="-34"
              y="-15"
              width="68"
              height="8"
              rx="1.5"
              fill="#823109"
            />
            <text textAnchor="middle" y="-9.8" fontSize="3.2" fill="white">
              #{chosen.f.key} ·{' '}
              {pinnedQuote.length > 25
                ? pinnedQuote.slice(0, 24) + '…'
                : pinnedQuote}
            </text>
          </g>
        )}
      </svg>
      {!pinnedQuote && (
        <>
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
        </>
      )}
      {chosen && (
        <details key={chosen.id} open className="feature-meta">
          <summary>
            {idLabel} <code>{chosen.f.key}</code>
          </summary>
          <p>
            {chosen.f.label} · {chosen.f.layer}
          </p>
          {!chosen.f.geometry && <p>평면 형상 없음</p>}
          <CadAreaReview
            feature={chosen.f}
            features={features}
            onSelect={onSelect}
            unit={sourceUnit}
          />
          <dl>
            {Object.entries(chosen.f.attributes)
              .filter(
                ([key]) =>
                  ![
                    'cad_area_review',
                    'cad_topology_proposal',
                    'building_review',
                    'source_boundary_handles',
                  ].includes(key),
              )
              .map(([key, value]) => (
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
