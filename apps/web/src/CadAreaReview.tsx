import type { Domain } from '@groundcheck/contracts'

type Feature = NonNullable<Domain['ImportCandidate']['feature']>
type XY = [number, number]

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined
}
function pairs(value: unknown): XY[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((p) =>
    Array.isArray(p) &&
    p.length >= 2 &&
    Number.isFinite(p[0]) &&
    Number.isFinite(p[1])
      ? [[p[0], p[1]] as XY]
      : [],
  )
}
function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((v): v is string => typeof v === 'string')
    : []
}

function RepairPlan({
  proposal,
  original,
}: {
  proposal: Record<string, unknown>
  original: Feature['geometry']
}) {
  const gaps = (Array.isArray(proposal.gaps) ? proposal.gaps : [])
    .map((g) => {
      const endpoints = record(g)
      return pairs([endpoints?.from, endpoints?.to])
    })
    .filter((g) => g.length === 2)
  const surfaces = (
    Array.isArray(proposal.geometries) ? proposal.geometries : []
  ).flatMap((g) => {
    const rings = record(g)?.rings
    return Array.isArray(rings)
      ? rings.map(pairs).filter((r) => r.length >= 3)
      : []
  })
  const native =
    original?.type === 'polygon'
      ? original.rings
      : original?.type === 'polyline'
        ? [original.coordinates]
        : []
  let xMin = Infinity,
    yMin = Infinity,
    xMax = -Infinity,
    yMax = -Infinity
  for (const paths of [gaps, surfaces, native])
    for (const path of paths)
      for (const [x, y] of path) {
        xMin = Math.min(xMin, x)
        xMax = Math.max(xMax, x)
        yMin = Math.min(yMin, y)
        yMax = Math.max(yMax, y)
      }
  if (!Number.isFinite(xMin)) return null
  const pad = Math.max(xMax - xMin, yMax - yMin, 1e-6) * 0.08
  const box = [
    xMin - pad,
    -yMax - pad,
    xMax - xMin + 2 * pad,
    yMax - yMin + 2 * pad,
  ].join(' ')
  return (
    <figure className="cad-repair-plan">
      <svg
        role="img"
        aria-label="원래 경계 끝점과 형상 수정 후보 비교"
        viewBox={box}
      >
        <g transform="scale(1 -1)">
          {native.map((r, i) => (
            <polyline
              key={'original' + i}
              className="cad-original"
              points={r.map((p) => p.join(',')).join(' ')}
            />
          ))}
          {surfaces.map((r, i) => (
            <polygon
              key={'suggestion' + i}
              className="cad-suggestion"
              points={r.map((p) => p.join(',')).join(' ')}
            />
          ))}
          {gaps.map(([a, b], i) => (
            <g key={i}>
              <line
                x1={a[0]}
                y1={a[1]}
                x2={b[0]}
                y2={b[1]}
                className="cad-gap"
              />
              {[a, b].map(([x, y], j) => (
                <circle key={j} cx={x} cy={y} r={pad * 0.12} />
              ))}
            </g>
          ))}
        </g>
      </svg>
      <figcaption>
        원본 틈의 끝점은 주황색, 수정 후보 윤곽은 녹색 점선입니다.
      </figcaption>
    </figure>
  )
}

export function CadAreaReview({
  feature,
  features,
  onSelect,
  unit,
}: {
  feature: Feature
  features: { id: string; f: Feature }[]
  onSelect: (id: string) => void
  unit?: string | null
}) {
  const attrs = feature.attributes
  const review = record(attrs.cad_area_review),
    proposal = record(attrs.cad_topology_proposal)
  const groups = Array.isArray(attrs.source_boundary_handles)
    ? attrs.source_boundary_handles.map(strings)
    : []
  if (!review && !proposal && !groups.some((g) => g.length)) return null
  function links(keys: string[]) {
    if (!keys.length) return '없음'
    return keys.map((key) => {
      const next = features.find(
        ({ f }) => f.key === key || f.attributes.handle === key,
      )
      return next ? (
        <button
          type="button"
          className="action"
          key={key}
          onClick={() => onSelect(next.id)}
        >
          {key}
        </button>
      ) : (
        <code key={key}>{key} </code>
      )
    })
  }
  const sourceUnit = unit && unit !== 'unknown' ? unit : '원본 좌표 단위'
  return (
    <section className="cad-area-review" aria-label="CAD 경계 검수">
      <h4>경계 및 면적 검수</h4>
      {review && (
        <>
          <p>중복·겹침이 있어 전체 면적 집계를 보류합니다.</p>
          <p>같은 경계 {links(strings(review.duplicate_keys))}</p>
          <p>겹치는 경계 {links(strings(review.overlap_keys))}</p>
          {review.truncated === true && (
            <small>관련 경계가 많아 일부만 표시됩니다.</small>
          )}
        </>
      )}
      {groups.map(
        (keys, i) =>
          keys.length > 0 && (
            <p key={i}>
              HATCH 경계 {i + 1} 원문 {links(keys)}
            </p>
          ),
      )}
      {proposal && (
        <>
          <h4>원본 경계와 수정 후보</h4>
          <p>
            원본에 열린 경계가 있어 면적을 확정할 수 없습니다. 끝점 정렬 후보는
            장면에 적용되지 않았습니다.
          </p>
          <dl>
            <dt>수정 방법</dt>
            <dd>
              {proposal.method === 'align_edge_endpoints'
                ? '인접한 경계 끝점 맞춤'
                : String(proposal.method ?? '미기록')}
            </dd>
            <dt>검수 상태</dt>
            <dd>
              {proposal.state === 'needs_review'
                ? '후보 형상 검수 필요'
                : '정렬 후에도 유효 형상 미확인'}
            </dd>
            <dt>최대 틈</dt>
            <dd>
              {String(proposal.max_gap_source_units ?? '미확인')} {sourceUnit}
            </dd>
            <dt>허용 거리</dt>
            <dd>
              {String(proposal.tolerance_source_units ?? '미확인')} {sourceUnit}
            </dd>
          </dl>
          <RepairPlan proposal={proposal} original={feature.geometry} />
        </>
      )}
    </section>
  )
}
