import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { useUI, type Entity } from './model'
import type { Edit } from './api'
import {
  meters,
  length,
  ProjectionNote,
  BoundaryEvidence,
} from './ZoneEvidence'
import './zoneReview.css'

type Proposal = Domain['HeightZoneProposal']
type Decision = Domain['HeightZoneDecision']
type Model = Domain['HeightZoneModel']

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
  const [extend, setExtend] = useState(false)
  const projection = !!p.projections?.length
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
      <BoundaryEvidence
        key={p.cuts[index].boundary_id}
        p={p}
        index={index}
        choose={choose}
        url={url}
      />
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
        <a target="_blank" rel="noreferrer" href={url(p.insert.evidence_id)}>
          블록 배치 · {p.insert.handle}
        </a>
      </nav>
      <p>
        공통선의 용도는 미확인입니다. 양끝과 중간 틈을 직선으로 보정하고 같은
        높이 사이에는 벽을 두지 않는 가설입니다.
      </p>
      {current?.state === 'assumed' && (
        <p>
          채택한 층고 {meters(current.floor_height_m)} · 임시 기준면{' '}
          {meters(current.base_m)}
        </p>
      )}
      <ProjectionNote
        p={p}
        accepted={current?.state === 'assumed' && !!current.confirm_projection}
      />
      <fieldset disabled={disabled}>
        {projection && (
          <label className="projection-consent">
            <input
              type="checkbox"
              checked={extend}
              onChange={(ev) => setExtend(ev.target.checked)}
            />{' '}
            돌출부 전체에 인접 구역 높이를 적용하는 비교 가설을 채택합니다
          </label>
        )}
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
                setExtend(false)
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
                setExtend(false)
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
              (projection && !extend) ||
              !base.trim() ||
              !(Number(floor) > 0 && Number(floor) <= 100)
            }
            onClick={() =>
              save({
                handle: p.handle,
                basis_hash: p.basis_hash,
                state: 'assumed',
                ...(projection ? { confirm_projection: true as const } : {}),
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
  const project = new URLSearchParams(window.location.search).get('project')
  const source = project
    ? (evidence: string) =>
        '?' + new URLSearchParams({ project, view: 'sources', evidence })
    : undefined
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
      <ProjectionNote p={m.proposal} accepted={!!m.confirm_projection} />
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
          <BoundaryEvidence
            key={edge.boundary_id}
            p={m.proposal}
            index={i}
            url={source}
          />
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
          {m.proposal.offset_direction ? (
            <>
              양수는 +{m.proposal.axis} 방향입니다. 이동 단위벡터 (
              {m.proposal.offset_direction
                .map((n) => Number(n.toFixed(5)))
                .join(', ')}
              ).
            </>
          ) : (
            '원본 공통선에서 시점 → 종점 방향의 오른쪽이 양수입니다.'
          )}{' '}
          양쪽 구역의 층수 원문은 유지해야 합니다.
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
