import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { useUI, type Entity, type XY } from './model'
import type { Edit } from './api'
import './zoneReview.css'

type Proposal = Domain['HeightZoneProposal']
type Decision = Domain['HeightZoneDecision']
type Cut = Domain['HeightZoneCut']
type Model = Domain['HeightZoneModel']
const length = ([p, q]: XY[]) => Math.hypot(q[0] - p[0], q[1] - p[1])
export const meters = (m: number) =>
  Math.abs(m) < 0.001 && m !== 0
    ? (m * 1000).toFixed(4) + ' mm'
    : Number(m.toFixed(5)) + ' m'
const label = (x: number) =>
  x > 0 ? '연장 ' + meters(x) : x < 0 ? '절단 ' + meters(-x) : '일치'

function CutFacts({ cut }: { cut: Cut }) {
  return (
    <div className="cut-facts">
      <b>외곽 교차 길이 {meters(length(cut.points))}</b>
      <p>
        시점 {label(cut.delta_m[0])} · 종점 {label(cut.delta_m[1])}
      </p>
      {cut.segments.map((s, i) => (
        <div key={i}>
          <code>{s.handles.join(' / ')}</code> · {meters(length(s.points))}
        </div>
      ))}
    </div>
  )
}

function Offset({
  index,
  value,
  set,
}: {
  index: number
  value: string
  set: (value: string) => void
}) {
  return (
    <div className="cut-shift">
      <label>
        경계 {index + 1} 이동 (m)
        <input
          required
          type="number"
          step="any"
          value={value}
          onChange={(e) => set(e.target.value)}
        />
      </label>
      <button type="button" className="action" onClick={() => set('0')}>
        원본 축 스냅
      </button>
    </div>
  )
}

function Drawing({
  p,
  active,
  choose,
}: {
  p: Proposal
  active: number
  choose: (i: number) => void
}) {
  const x = p.rings[0].map((a) => a[0]),
    y = p.rings[0].map((a) => a[1])
  const l = Math.min(...x),
    t = Math.max(...y),
    w = Math.max(...x) - l,
    h = t - Math.min(...y)
  const scale = Math.min(646 / w, 195 / h)
  const point = ([x, y]: XY) => [27 + (x - l) * scale, 24 + (t - y) * scale]
  const path = (pts: XY[]) =>
    pts
      .map(point)
      .map((p) => p.join(','))
      .join(' ')
  return (
    <svg
      className="zone-sketch"
      viewBox={'0 0 ' + (w * scale + 54) + ' ' + (h * scale + 48)}
      aria-label="공통선과 직선 연장 제안"
    >
      <path
        d={p.rings.map((r) => 'M' + path(r) + 'Z').join(' ')}
        fillRule="evenodd"
        fill="#deebe7"
        stroke="#34585d"
        strokeWidth={2}
      />
      {p.seams.flatMap((c) =>
        c.segments.map((s, i) => (
          <polyline
            key={c.boundary_id + i}
            points={path(s.points)}
            stroke="#8195a1"
            strokeWidth={2}
          />
        )),
      )}
      {p.cuts.map((c, i) => (
        <g
          key={c.boundary_id}
          style={{ cursor: 'pointer' }}
          onClick={() => choose(i)}
        >
          <polyline
            points={path(c.points)}
            stroke="transparent"
            strokeWidth={18}
          />
          <polyline
            points={path(c.points)}
            stroke="#d96b23"
            strokeDasharray="5 4"
            strokeWidth={active === i ? 5 : 3}
          />
          {c.segments.map((s, j) => (
            <polyline
              key={j}
              points={path(s.points)}
              stroke="#007c78"
              strokeWidth={active === i ? 5 : 3}
            />
          ))}
          <text
            x={point(c.points[1])[0]}
            y={point(c.points[1])[1] - 6}
            textAnchor="middle"
            fontSize={14}
            fontWeight="bold"
            fill="#163f38"
          >
            {i + 1}
          </text>
        </g>
      ))}
      {p.labels.map((f) => (
        <text
          key={f.handle}
          x={point(f.point)[0]}
          y={point(f.point)[1]}
          fontSize={14}
          fontWeight="bold"
          stroke="#fff"
          strokeWidth={3}
          paintOrder="stroke"
          fill="#153b46"
          pointerEvents="none"
        >
          {f.floors}F
        </text>
      ))}
    </svg>
  )
}

export function ZoneReview({
  proposal: p,
  decision,
  disabled,
  save,
  url,
}: {
  proposal: Proposal
  decision?: Decision
  disabled: boolean
  save: (d: Decision) => void
  url: (id: string) => string
}) {
  const [index, choose] = useState(0),
    [floor, setFloor] = useState(''),
    [base, setBase] = useState('0')
  const current = decision?.basis_hash === p.basis_hash ? decision : null
  const [consent, setConsent] = useState(false)
  return (
    <section
      data-testid="zone-review"
      data-state={current?.state ?? 'pending'}
      className="zone-review"
    >
      <div className="source-toolbar">
        <h3>층수 경계 검토</h3>
        <b>
          {current?.state === 'assumed'
            ? '가설 채택 · 적용 전 후보'
            : current
              ? '보류 · 출력 제외'
              : '원본 경계 미확정'}
        </b>
      </div>
      <div className="zone-evidence">
        <div>
          <Drawing p={p} active={index} choose={choose} />
          <p>
            <b style={{ color: '#007c78' }}>━ 원본 공통선</b>　
            <b style={{ color: '#b14c0e' }}>┄ 추정 연장</b>　━ 같은 높이 안의 선
          </p>
          <nav>
            {p.labels.map((l) => (
              <a
                key={l.handle}
                target="_blank"
                rel="noreferrer"
                href={url(l.evidence_id)}
              >
                {l.floors}층 · {l.handle}
              </a>
            ))}
            <a
              target="_blank"
              rel="noreferrer"
              href={url(p.insert.evidence_id)}
            >
              블록 배치 · {p.insert.handle}
            </a>
          </nav>
        </div>
        <div>
          <nav>
            {p.cuts.map((c, i) => (
              <button
                className="action"
                key={c.boundary_id}
                aria-pressed={index === i}
                onClick={() => choose(i)}
              >
                경계 {i + 1}
              </button>
            ))}
          </nav>
          {current?.state === 'assumed' && (
            <p>
              채택한 층고 {meters(current.floor_height_m)} · 임시 기준면{' '}
              {meters(current.base_m)}
            </p>
          )}
          <CutFacts cut={p.cuts[index]} />
          <p>
            공통선의 용도는 미확인입니다. 두 끝을 외곽까지 직선으로 보정하는
            가설입니다. 같은 높이 사이에는 벽을 만들지 않습니다.
          </p>
        </div>
      </div>
      <fieldset disabled={disabled}>
        <div className="source-controls">
          <label>
            가정 층고 (m){' '}
            <input
              type="number"
              step="any"
              min="0"
              placeholder="직접 입력"
              value={floor}
              onChange={(e) => {
                setFloor(e.target.value)
                setConsent(false)
              }}
            />
          </label>
          <label>
            임시 기준면 (m){' '}
            <input
              type="number"
              step="any"
              value={base}
              onChange={(e) => {
                setBase(e.target.value)
                setConsent(false)
              }}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={consent}
              onChange={(e) => setConsent(e.target.checked)}
            />{' '}
            전체 경계의 연장과 높이 가정을 검토했습니다
          </label>
        </div>
        <div className="source-controls">
          <button
            className="action"
            onClick={() =>
              save({
                handle: p.handle,
                basis_hash: p.basis_hash,
                state: 'held',
              })
            }
          >
            경계 검토 보류
          </button>
          <button
            className="action primary"
            disabled={
              !consent ||
              !base.trim() ||
              !(Number(floor) > 0 && Number(floor) <= 100)
            }
            onClick={() =>
              save({
                handle: p.handle,
                basis_hash: p.basis_hash,
                state: 'assumed',
                base_m: Number(base),
                floor_height_m: Number(floor),
                offsets_m: Object.fromEntries(
                  p.cuts.map((c) => [c.boundary_id, 0]),
                ),
              })
            }
          >
            직선 연장 가설로 후보 생성
          </button>
          <small>
            새 매핑 판본을 만듭니다. 장면 적용 후 경계별로 이동할 수 있습니다.
          </small>
        </div>
      </fieldset>
    </section>
  )
}

export function ZoneInspector({ entity: e }: { entity: Entity }) {
  const { pickZone, zone, boundary, select } = useUI()
  const m = e.height_zones!
  const i = m.boundaries.findIndex((b) => b.boundary_id === boundary)
  const edge = m.boundaries[i]
  return (
    <section
      className="zone-panel"
      data-testid="zone-panel"
      data-zone={zone ?? ''}
      data-boundary={boundary ?? ''}
    >
      <div className="zone-head">
        <b>구역별 가정</b>
        <button
          className="action"
          onClick={() => select(e.entity_id)}
          aria-pressed={!zone && !boundary}
        >
          건물 전체
        </button>
      </div>
      <p>임시 기준면 {meters(m.base_m)} · 절대 표고 미확인</p>
      <div className="zone-choices">
        {m.zones.map((z) => (
          <button
            key={z.zone_id}
            className="zone-row"
            data-zone={z.zone_id}
            aria-pressed={zone === z.zone_id}
            onClick={() => pickZone(e.entity_id, z.zone_id)}
          >
            <b>
              {z.floors}층 × {z.floor_height_m} m
            </b>
            <strong>{meters(z.floor_height_m * z.floors)}</strong>
            <small>
              {z.area_m2.toFixed(3)} ㎡ · 원문{' '}
              {m.proposal.labels
                .filter((l) => z.evidence_ids.includes(l.evidence_id))
                .map((l) => l.handle)
                .join(', ')}
            </small>
          </button>
        ))}
      </div>
      <nav>
        {m.boundaries.map((b, i) => (
          <button
            key={b.boundary_id}
            className="action"
            aria-pressed={boundary === b.boundary_id}
            onClick={() => pickZone(e.entity_id, null, b.boundary_id)}
          >
            경계 {i + 1} · {m.zones[i].floors} / {m.zones[i + 1].floors}층
          </button>
        ))}
      </nav>
      {edge && (
        <>
          <p>
            양쪽 면적이 바뀝니다. 원본 축 대비 {meters(edge.offset_m)} · 현재
            길이 {meters(length(edge.points))} · 단차{' '}
            {meters(
              Math.abs(
                m.zones[i].floors * m.zones[i].floor_height_m -
                  m.zones[i + 1].floors * m.zones[i + 1].floor_height_m,
              ),
            )}
          </p>
          <CutFacts cut={m.proposal.cuts[i]} />
        </>
      )}
      <p>
        청록 실선은 원본, 주황 점선은 추정 연장, 보라색은 수정선입니다. 층수
        경계는 미확정이며 구역별 일조 분석은 지원하지 않습니다.
      </p>
    </section>
  )
}

export function ZoneEdit({
  model: m,
  id,
  disabled,
  commit,
}: {
  model: Model
  id: string
  disabled: boolean
  commit: (edit: Edit) => void
}) {
  const [edges, setEdges] = useState(
    m.boundaries.map((b) => String(b.offset_m)),
  )
  const [heights, setHeights] = useState(
    m.zones.map((z) => String(z.floor_height_m)),
  )
  return (
    <form
      data-testid="zone-edit"
      onSubmit={(ev) => {
        ev.preventDefault()
        commit({
          commands: [
            {
              entity_id: id,
              type: 'set_height_zones',
              review_hash: m.review_hash,
              requirement_ids: [],
              offsets_m: Object.fromEntries(
                m.boundaries.map((b, i) => [b.boundary_id, Number(edges[i])]),
              ),
              floor_heights_m: Object.fromEntries(
                m.zones.map((z, i) => [z.zone_id, Number(heights[i])]),
              ),
            },
          ],
          reason: '층수 경계와 구역별 층고 가정 검토',
        })
      }}
    >
      <fieldset disabled={disabled}>
        <legend>경계와 높이 가정</legend>
        <p>
          원본 공통선에서 시점 → 종점 방향의 오른쪽이 양수입니다. 양쪽 구역의
          층수 원문은 유지해야 합니다.
        </p>
        {m.boundaries.map((b, i) => (
          <Offset
            key={b.boundary_id}
            index={i}
            value={edges[i]}
            set={(v) => setEdges(edges.map((s, j) => (i === j ? v : s)))}
          />
        ))}
        {m.zones.map((z, i) => (
          <label key={z.zone_id}>
            {i + 1}구역 · {z.floors}층 가정 층고 (m)
            <input
              type="number"
              required
              min={0.001}
              max={100}
              step="any"
              value={heights[i]}
              onChange={(e) =>
                setHeights(
                  heights.map((s, j) => (i === j ? e.target.value : s)),
                )
              }
            />
          </label>
        ))}
        <button
          className="action primary"
          disabled={
            m.boundaries.every((b, i) => b.offset_m === Number(edges[i])) &&
            m.zones.every((z, i) => z.floor_height_m === Number(heights[i]))
          }
        >
          구역 변경 미리보기
        </button>
      </fieldset>
    </form>
  )
}
