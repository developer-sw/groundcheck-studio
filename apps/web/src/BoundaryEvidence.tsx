import type { Domain } from '@groundcheck/contracts'
import type { XY } from './model'

type Hit = Domain['BoundaryWitness']
type Check = NonNullable<Domain['TreePlot']['boundary_review']>
export type Probe = {
  review: Domain['TreeReview']
  phase: 'before' | 'after'
  plot: Domain['TreePlot']
  check: Check
  detail: Domain['BoundaryDetail']
}

export const sourceColor = '#862db6',
  adoptedColor = '#087484'
export function mm(m: number) {
  const n = m * 1000
  return (
    (m > 0 ? '+' : '') +
    (m !== 0 && Math.abs(n) < 0.001 ? n.toPrecision(3) : n.toFixed(3)) +
    ' mm'
  )
}
export const side = (m: number) => (m < 0 ? '안' : m > 0 ? '밖' : '접촉')
const xy = (p: number[]) => p.map((n) => n.toFixed(8)).join(' / ') + ' m'
const roleIndex = ['base', 'green', 'primary', 'planting', 'facility']
const name = (p: Probe) =>
  p.phase === 'before' ? '편집 시작' : p.review.move.label + '안'
function sourceId(p: Probe) {
  return p.review.move.drawing_ids[roleIndex.indexOf(p.plot.drawing)]
}

// Display only. Subdivide the actual primitive with a scale-dependent
// chord error. Keep the point of minimum distance from the server.
export function trace(hit: Hit, tolerance: number): XY[] {
  const s = hit.segment
  if (s.length === 4)
    return [
      [s[0], s[1]],
      [s[2], s[3]],
    ]
  const ellipse = s.length === 6
  const [cx, cy] = ellipse ? s : s.slice(4)
  const u = ellipse ? s.slice(2, 4) : [s[0] - cx, s[1] - cy]
  const v = ellipse ? s.slice(4) : [-u[1], u[0]]
  const angle = ellipse ? 2 * Math.PI : s[6]
  const r = Math.max(Math.hypot(...u), Math.hypot(...v))
  const n = Math.max(
    8,
    Math.min(4096, Math.ceil(Math.abs(angle) * Math.sqrt(r / (8 * tolerance)))),
  )
  return Array.from({ length: n + 1 }, (_, i): XY => {
    if (!ellipse && (i === 0 || i === n))
      return i === 0 ? [s[0], s[1]] : [s[2], s[3]]
    const t = (angle * i) / n,
      c = Math.cos(t),
      d = Math.sin(t)
    return [cx + c * u[0] + d * v[0], cy + c * u[1] + d * v[1]]
  })
}

export function marks(probe: Probe) {
  const { nearest_source, nearest_adopted } = probe.detail
  const hits = [{ hit: nearest_adopted, color: adoptedColor, role: '채택' }]
  if (nearest_source)
    hits.push({ hit: nearest_source, color: sourceColor, role: '원문' })
  return hits
}

function Diagram({ probe }: { probe: Probe }) {
  const { review, phase, plot, check } = probe
  const [x, y] = review.comparison[phase].xy
  const scale =
    52 /
    Math.max(
      0.000001,
      Math.abs(plot.distance_m),
      Math.abs(check.source_distance_m ?? 0),
    )
  const map = ([u, v]: XY): XY => [138 + (u - x) * scale, 75 - (v - y) * scale]
  return (
    <svg
      role="img"
      aria-label="교목 중심 기준 원문과 채택 최근접 구간 확대"
      viewBox="0 0 276 150"
      overflow="hidden"
    >
      <path d="M0 75H276M138 0V150" stroke="#d3dfdf" strokeDasharray="2 3" />
      {marks(probe).map(({ hit, role, color }) => {
        const [u, v] = map(hit.xy)
        return (
          <g key={role} stroke={color} data-edge={hit.edge_idx}>
            <polyline
              points={trace(hit, 0.12 / scale)
                .map((p) => map(p).join(','))
                .join(' ')}
              fill="none"
              strokeWidth={role === '원문' ? 2 : 3.5}
              strokeDasharray={role === '원문' ? '6 2' : undefined}
            />
            <line x1="138" y1="75" x2={u} y2={v} strokeDasharray="3 2" />
            <circle cx={u} cy={v} r="3" fill="#fff" strokeWidth="2" />
          </g>
        )
      })}
      <circle cx="138" cy="75" r="4" fill="#172f3a" stroke="white" />
      <path d="M12 135v4h44v-4" stroke="#223f46" fill="none" />
      <text
        x="12"
        y="131"
        fill="#223f46"
        stroke="#fff"
        strokeWidth="3"
        paintOrder="stroke"
        fontSize="10"
      >
        {Number((44000 / scale).toPrecision(3))} mm
      </text>
    </svg>
  )
}

export function BoundaryEvidence({ probe }: { probe: Probe }) {
  const { detail, review, phase, plot } = probe
  const { move } = review
  return (
    <section className="boundary-proof" data-testid="boundary-proof">
      <b>
        {name(probe)} · 교목 {move.path}
      </b>
      <small>
        {plot.drawing}/{plot.path} · 최근접 구간
      </small>
      <Diagram probe={probe} />
      <div className="boundary-key">
        <span>● 중심</span>
        {probe.check.source_distance_m != null && (
          <span style={{ color: sourceColor }}>
            ┄ 원문 {mm(probe.check.source_distance_m)}
          </span>
        )}
        <span style={{ color: adoptedColor }}>
          ━ 채택 {mm(plot.distance_m)}
        </span>
      </div>
      {detail.reason && <p>{detail.reason}</p>}
      <details>
        <summary>위치와 기준 판본</summary>
        <p>교목 중심 {xy(review.comparison[phase].xy)}</p>
        {marks(probe).map(({ hit, role }) => (
          <p key={role}>
            {role} {hit.loop_idx + 1}번 고리 · {hit.edge_idx + 1}번 구간
            <br />
            {xy(hit.xy)}
          </p>
        ))}
        {detail.contact_xy && (
          <p>
            교차·접촉한 구간 쌍 {detail.contacts}개 중 한 지점{' '}
            {xy(detail.contact_xy)}. 수치 차이의 원인으로 단정할 수 없습니다.
          </p>
        )}
        <small>
          경계 도면 {sourceId(probe)}
          <br />
          교목 도면 {move.drawing_ids[2]}
          <br />
          분기 {move.branch_id}
          <br />
          장면 {move.base_scene_revision_id}
          <br />
          검토 {move.base_review_context_id}
          <br />
          보정 {move.calibration_id}
        </small>
      </details>
    </section>
  )
}

export function BoundaryCaption({
  probe,
  clear,
  drawing,
}: {
  probe: Probe
  clear: () => void
  drawing?: string
}) {
  const { plot, check, detail } = probe
  const d = check.source_distance_m
  const id = sourceId(probe)
  return (
    <aside
      className="boundary-caption"
      data-testid="boundary-caption"
      data-version={id}
      data-probe={plot.drawing + '/' + plot.path}
      aria-live="polite"
    >
      <div>
        <strong>
          {name(probe)} · 교목 {probe.review.move.path} ↔ {plot.drawing}/
          {plot.path}
        </strong>
        <small title={id}>
          {drawing} · 도면 판본 {id?.slice(0, 8)} · 장면{' '}
          {probe.review.move.base_scene_revision_id.slice(0, 8)}
        </small>
      </div>
      <div className="boundary-key">
        <span style={{ color: sourceColor }}>
          {d == null ? '원문 판독 보류' : '┄ 원문 ' + mm(d) + ' ' + side(d)}
        </span>
        <span style={{ color: adoptedColor }}>
          ━ 채택 {mm(plot.distance_m)} {side(plot.distance_m)}
        </span>
        {detail.status !== 'measured' && (
          <small>
            {d == null
              ? detail.reason
              : '원문 홀짝은 참고용 · 설계 의도 미확정'}
          </small>
        )}
      </div>
      <button type="button" aria-label="경계 강조 해제" onClick={clear}>
        ×
      </button>
    </aside>
  )
}
