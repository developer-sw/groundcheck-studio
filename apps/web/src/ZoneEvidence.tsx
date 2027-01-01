import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import type { XY } from './model'

type Proposal = Domain['HeightZoneProposal']
type Support = Domain['HeightZoneSupportLine']
type Cut = Domain['HeightZoneCut']

const style = {
  common: ['공통선', '#036c64'],
  cross: ['교차 쌍', '#496cba'],
  hatch: ['해치', '#007aa5'],
  offset: ['별도 평행선', '#815494'],
  direct: ['모델 공간', '#63665a'],
  gap: ['근거 단절', '#c85221'],
  footprint: ['돌출부 주변', '#b04761'],
} as const
type Category = keyof typeof style
type Mark = {
  kind: Category
  name: string
  points: XY[]
  offset?: number
  id?: string
}

export const meters = (m: number) =>
  Math.abs(m) < 0.01 && m !== 0
    ? (m * 1000).toFixed(4) + ' mm'
    : Number(m.toFixed(6)) + ' m'
export const length = (points: XY[]) =>
  points
    .slice(1)
    .reduce(
      (a, [x, y], i) => a + Math.hypot(x - points[i][0], y - points[i][1]),
      0,
    )
const correction = (x: number) =>
  x > 0 ? '연장 ' + meters(x) : x < 0 ? '절단 ' + meters(-x) : '일치'

function inventory(p: Proposal, cut: Cut) {
  const from = (kind: Category, rows: Support[] = []): Mark[] =>
    rows.map((s) => ({
      kind,
      points: s.points,
      name: [s.layer, s.handle].filter(Boolean).join(' · '),
      offset: s.offset_m,
      id: s.evidence_id,
    }))
  return [
    ...cut.segments.map(
      (s): Mark => ({
        kind: s.secondary ? 'cross' : 'common',
        points: s.points,
        name: s.handles.join(' / ') + ' · ' + [...new Set(s.layers)].join(', '),
      }),
    ),
    ...(cut.gaps ?? []).map(
      (points): Mark => ({ kind: 'gap', name: '추정 연결', points }),
    ),
    ...from('hatch', cut.hatches),
    ...from('offset', cut.parallels),
    ...from('direct', cut.model_lines),
    ...from('footprint', p.projection_lines),
  ]
}

export function ProjectionNote({
  p,
  accepted,
}: {
  p: Proposal
  accepted: boolean
}) {
  const parts = p.projections
  if (!parts?.length) return null
  return (
    <div className="projection-note" data-testid="projection-note">
      <strong>높이 근거 부족 · 외곽 돌출부 {parts.length}곳</strong>
      <p>
        블록 선형 범위를 벗어난 면적{' '}
        {parts.reduce((sum, r) => sum + r.area_m2, 0).toFixed(4)} ㎡ · 최대 폭{' '}
        {meters(Math.max(...parts.map((r) => r.depth_m)))}
      </p>
      <p>
        분홍색 영역은 원본 평면에 남습니다. 주변 선·기호만으로 용도와 지붕
        높이를 확인할 수 없습니다.
        {accepted
          ? ' 인접 구역 높이를 적용한 비교 가설입니다.'
          : ' 보류하면 이 건물 전체를 장면과 출력에서 제외합니다.'}
      </p>
    </div>
  )
}

function EvidenceMap({
  p,
  index,
  choose,
  lines,
  mark,
}: {
  p: Proposal
  index: number
  choose?: (i: number) => void
  lines: Mark[]
  mark: number
}) {
  const outer = p.rings[0],
    xs = outer.map((a) => a[0]),
    ys = outer.map((a) => a[1])
  const l = Math.min(...xs),
    t = Math.max(...ys),
    w = Math.max(...xs) - l,
    h = t - Math.min(...ys)
  const scale = Math.min(680 / w, 335 / h)
  const point = ([x, y]: XY) => [
    380 + (x - l - w / 2) * scale,
    200 + (t - y - h / 2) * scale,
  ]
  const path = (pts: XY[]) =>
    pts
      .map(point)
      .map((p) => p.join(','))
      .join(' ')
  const selected = lines[mark]
  return (
    <svg
      className="zone-sketch"
      viewBox="0 0 760 400"
      aria-label="경계와 원본 근거 대조"
    >
      <path
        d={p.rings.map((r) => 'M' + path(r) + 'Z').join(' ')}
        fillRule="evenodd"
        fill="#e7f1ed"
        stroke="#274849"
        strokeWidth={2.5}
      />
      {p.mismatch_rings?.map((rings, i) => (
        <path
          key={'difference' + i}
          d={rings.map((r) => 'M' + path(r) + 'Z').join(' ')}
          fillRule="evenodd"
          fill="#f0d298"
        />
      ))}
      {p.projections?.map((part, i) => (
        <path
          key={i}
          d={part.rings.map((r) => 'M' + path(r) + 'Z').join(' ')}
          fillRule="evenodd"
          fill="#f1b3bd"
          stroke="#b33858"
          strokeWidth={2}
        />
      ))}
      {p.projection_lines?.map((l, i) => (
        <polyline
          key={'near' + i}
          points={path(l.points)}
          fill="none"
          stroke="#913348"
          opacity={0.4}
          strokeWidth={1.1}
          pointerEvents="none"
        />
      ))}
      {p.seams.flatMap((c) =>
        c.segments.map((s, i) => (
          <polyline
            key={c.boundary_id + i}
            points={path(s.points)}
            stroke="#65817e"
            strokeDasharray="3 4"
            strokeWidth={2}
          />
        )),
      )}
      {p.cuts.map((c, i) => {
        const [x, y] = point(c.points[1])
        return (
          <g
            key={c.boundary_id}
            style={{ cursor: choose ? 'pointer' : 'default' }}
            onClick={() => choose?.(i)}
          >
            <polyline
              points={path(c.points)}
              stroke="transparent"
              strokeWidth={20}
            />
            <polyline
              points={path(c.points)}
              stroke="#d96b23"
              strokeDasharray="6 4"
              strokeWidth={index === i ? 5 : 3}
            />
            {c.segments.map((s, j) => (
              <polyline
                key={j}
                points={path(s.points)}
                stroke={s.secondary ? style.cross[1] : style.common[1]}
                strokeWidth={index === i ? 5 : 3}
              />
            ))}
            <g
              transform={`translate(${x + (p.axis === 'Y' ? 16 : 0)} ${y - (p.axis === 'Y' ? 0 : 16)})`}
            >
              <circle r="13" fill={i === index ? '#175e58' : '#667d7a'} />
              <text
                y={5}
                fontSize="16"
                fontWeight="bold"
                fill="white"
                textAnchor="middle"
              >
                {i + 1}
              </text>
            </g>
          </g>
        )
      })}
      {selected && (
        <g pointerEvents="none">
          <polyline
            points={path(selected.points)}
            fill="none"
            stroke="#ffe98b"
            strokeWidth={9}
            strokeLinecap="round"
          />
          <polyline
            points={path(selected.points)}
            fill="none"
            stroke={style[selected.kind][1]}
            strokeWidth={4}
          />
          {[selected.points[0], selected.points.at(-1)!].map((v, i) => (
            <circle
              key={i}
              cx={point(v)[0]}
              cy={point(v)[1]}
              r={4}
              stroke={style[selected.kind][1]}
              strokeWidth={2}
              fill="white"
            />
          ))}
        </g>
      )}
      {p.labels.map((f) => (
        <text
          key={f.handle}
          x={point(f.point)[0]}
          y={point(f.point)[1]}
          fontSize={16}
          fontWeight="bold"
          stroke="#fff"
          strokeWidth={4}
          paintOrder="stroke"
          fill="#143c3c"
          pointerEvents="none"
        >
          {f.floors}F
        </text>
      ))}
      <g transform="translate(42 344)" stroke="#395c59" fill="#395c59">
        <path
          d="M0 0V-24m-4 5l4 -5l4 5M0 0h24m-5 -4l5 4l-5 4"
          fill="none"
          strokeWidth={2}
        />
        <text y={-32} x={-9}>
          +Y
        </text>
        <text x={29} y={5}>
          +X
        </text>
      </g>
    </svg>
  )
}

export function BoundaryEvidence({
  p,
  index,
  choose,
  url,
}: {
  p: Proposal
  index: number
  choose?: (n: number) => void
  url?: (id: string) => string
}) {
  const [mark, setMark] = useState(-1)
  const [filter, setFilter] = useState('')
  const cut = p.cuts[index]
  const lines = inventory(p, cut)
  const axis = p.axis === 'Y' ? 'X' : p.axis === 'X' ? 'Y' : null
  const focus = lines[mark]
  const keyword = filter.trim().toLowerCase()
  const matches = lines
    .map((line, i) => ({ line, i }))
    .filter(({ line }) =>
      (style[line.kind][0] + ' ' + line.name).toLowerCase().includes(keyword),
    )
  const source = focus?.id ?? p.insert.evidence_id
  const advance = p.axis === 'X' ? 0 : 1
  const offset =
    cut.points[0][advance] - Math.min(...p.rings[0].map((x) => x[advance]))
  return (
    <div className="zone-evidence" data-testid="boundary-evidence">
      <div>
        <EvidenceMap
          p={p}
          index={index}
          choose={choose}
          lines={lines}
          mark={mark}
        />
        <p>
          <b style={{ color: '#007c78' }}>━ 공통선</b>　
          <b style={{ color: '#b14c0e' }}>┄ 추정 연장</b>　┈ 동일 층수　
          {p.projections?.length ? (
            <b style={{ color: '#af3555' }}>■ 돌출부</b>
          ) : null}
        </p>
        {p.footprint_overlap_m2 !== undefined && (
          <p>
            배치된 블록의 볼록 껍질과 겹침 {p.footprint_overlap_m2.toFixed(4)}{' '}
            ㎡ ·{' '}
            <b style={{ color: '#88591e' }}>
              바깥 {(p.missing_m2 ?? 0).toFixed(4)} ㎡
            </b>
          </p>
        )}
        {focus && (
          <p className="support-readout">
            <b>{style[focus.kind][0]}</b> {focus.name} ·{' '}
            {meters(length(focus.points))}
            {focus.offset !== undefined && ' · 축 편차 ' + meters(focus.offset)}
            {url && (
              <a href={url(source)} target="_blank" rel="noreferrer">
                원문 열기
              </a>
            )}
          </p>
        )}
      </div>
      <div>
        <nav>
          {choose &&
            p.cuts.map((c, i) => (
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
        <div className="cut-facts">
          <b>
            {axis && '+' + p.axis + ' 순서 · '}외곽 교차 길이{' '}
            {meters(length(cut.points))}
          </b>
          {axis && (
            <p>
              시점의 상대 {p.axis} {meters(offset)} · 외곽 최솟값 기준
            </p>
          )}
          <p>
            {axis ? '−' + axis : '시점'} {correction(cut.delta_m[0])} ·{' '}
            {axis ? '+' + axis : '종점'} {correction(cut.delta_m[1])}
          </p>
          {cut.raw_m !== undefined && (
            <p>
              공통선 합집합 {meters(cut.raw_m)} · 외곽 안{' '}
              {cut.supported_m !== undefined
                ? meters(cut.supported_m)
                : '미확인'}{' '}
              · 중간 틈 {meters(cut.gap_m ?? 0)}
            </p>
          )}
          {!!cut.primary_gaps?.length && (
            <p>
              주 선분 간격{' '}
              {cut.primary_gaps.map((g) => meters(length(g))).join(' / ')} ·
              짧은 교차 쌍을 포함해 빈 구간을 다시 계산했습니다.
            </p>
          )}
        </div>
        <small>
          근거를 선택해 위치를 대조하세요. 해치와 별도 선은 층수 변경을 입증하지
          않습니다.
        </small>
        {lines.length > 6 && (
          <label className="support-filter">
            <input
              type="search"
              placeholder="종류, 레이어 또는 handle"
              aria-label="근거 필터"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value)
                setMark(-1)
              }}
            />
            <span>
              {matches.length} / {lines.length}
            </span>
          </label>
        )}
        <div className="support-lines" role="group" aria-label="경계 근거">
          {matches.map(({ line: s, i }) => (
            <button
              key={i}
              type="button"
              data-kind={s.kind}
              aria-pressed={mark === i}
              onClick={() => setMark(i === mark ? -1 : i)}
            >
              <b style={{ color: style[s.kind][1] }}>{style[s.kind][0]}</b>
              <span>{s.name}</span>
              <span>{meters(length(s.points))}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}
