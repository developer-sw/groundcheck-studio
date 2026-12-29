import type { Domain } from '@groundcheck/contracts'
import type { Entity } from './model'
import { Fragment, useState } from 'react'
import { BoundaryEvidence, mm, side, type Probe } from './BoundaryEvidence'

type Reading = Domain['TreeReading']
type Decision = Domain['TreeDecision']
const sign = (x: number, digits = 4) => (x > 0 ? '+' : '') + x.toFixed(digits)

function PlotReading({ plot }: { plot: Domain['TreePlot'] }) {
  const { distance_m: d, overlap_m2: area, boundary_review: review } = plot
  const raw = review?.source_distance_m
  const detail = review?.detail
  const mismatch = detail
    ? detail.relation === 'different'
    : raw != null && side(raw) !== side(d)
  return (
    <>
      <span>
        {review ? '채택 ' + mm(d) : sign(d, 6)} {side(d)}
      </span>
      {review && (
        <small className={mismatch ? 'warn' : undefined}>
          {raw == null
            ? detail
              ? '원문 판독 보류'
              : '원호 판독 보류'
            : (detail ? '원문 ' : '원호 ') + mm(raw) + ' ' + side(raw)}
          {mismatch && <strong> · 경계 판정 다름</strong>}
        </small>
      )}
      {detail?.reason && (
        <small className="boundary-hold" title={detail.reason}>
          {detail.status === 'unavailable'
            ? detail.reason
            : detail.contacts
              ? '원문 교차·접촉 · 의도 보류'
              : '채택선 보정 검토'}
        </small>
      )}
      <div>{area == null ? 'W 보류' : area.toFixed(6) + ' ㎡'}</div>
    </>
  )
}

const time = (m: number) =>
  [Math.floor(m / 60), m % 60, 30]
    .map((v) => String(v).padStart(2, '0'))
    .join(':')
const gap = (d: number | null) =>
  d === null
    ? '보류'
    : sign(d) + (d < 0 ? ' 겹침' : d === 0 ? ' 접촉' : ' 여유')
const rayName = {
  clear: '직사 가능',
  blocked: '차폐',
  night: '야간',
  unknown: '보류',
}

function Ray({ row, entities }: { row: Reading; entities: Entity[] }) {
  const r = row.ray,
    h = r.hit
  const e = entities.find((v) => v.entity_id === h?.entity_id)
  const zone = e?.height_zones?.zones.find((z) => z.zone_id === h?.zone_id)
  return (
    <>
      <b className={'light-' + r.state}>{rayName[r.state]}</b>
      {h && (
        <div>
          {e?.label ?? h.entity_id} {zone?.floors && zone.floors + '층'}
          <br />
          수평 {h.distance_m.toFixed(4)}
          <br />
          광선 {h.ray_m.toFixed(4)}
          <br />
          지붕 {h.roof_m} m
          <details>
            <summary>차폐 근거</summary>
            {h.zone_id} ·{' '}
            {zone
              ? zone.floors + '층 × ' + zone.floor_height_m + ' m 가정'
              : '판본 높이'}
            <br />
            {[...(e?.evidence_ids ?? []), ...(zone?.evidence_ids ?? [])].join(
              ' · ',
            )}
          </details>
        </div>
      )}
      {r.reason && <small>{r.reason}</small>}
    </>
  )
}

export function Comparison({
  review,
  entities,
  active,
  onFocus,
}: {
  review: Domain['TreeReview']
  entities: Entity[]
  active?: Probe
  onFocus?: (p?: Probe) => void
}) {
  const [history, setHistory] = useState<Probe>()
  const probe = onFocus
    ? active
    : history?.review === review
      ? history
      : undefined
  const select = onFocus ?? setHistory
  const { before: a, after: b } = review.comparison
  const label = (r: Reading) => r.walls.map((w) => w.label).join(' · ')
  const aWall = a.walls[0],
    bWall = b.walls[0]
  const id = (p: Domain['TreePlot']) => p.drawing + '/' + p.path
  const plots = [...new Set([...a.plots, ...b.plots].map(id))].map(
    (k) =>
      [
        a.plots.find((p) => id(p) === k),
        b.plots.find((p) => id(p) === k),
      ] as const,
  )
  const diagnostics = plots
    .flat()
    .flatMap((p) =>
      p?.boundary_review?.detail ? [p.boundary_review.detail] : [],
    )
  const repaired = plots
    .map((pair) => (pair[0] ?? pair[1])!)
    .filter((p) => p.boundary_review)
  const beds = plots.filter((pair) =>
    pair.some(
      (p) =>
        p &&
        (p.boundary_review?.detail?.relation === 'different' ||
          p.boundary_review?.detail?.status === 'unavailable' ||
          (['groundcover', 'shrub'].includes(p.kind) &&
            (p.distance_m <= 1 || (p.overlap_m2 ?? 0) > 0))),
    ),
  )
  const total = (r: Reading) => r.daily.reduce((n, row) => n + row.clear, 0)
  function plotRows(rows: typeof plots) {
    return rows.map((pair) => {
      const p = (pair[0] ?? pair[1])!
      return (
        <Fragment key={id(p)}>
          <tr data-plot={id(p)}>
            <th>
              {p.label}
              <small>{id(p)}</small>
              {!!p.boundary_review?.source_arc_count && (
                <small>원호 {p.boundary_review.source_arc_count}개</small>
              )}
            </th>
            {pair.map((q, i) => {
              const phase = i ? 'after' : 'before'
              const check = q?.boundary_review,
                detail = check?.detail
              const selected = probe?.plot === q && probe?.phase === phase
              return (
                <td
                  key={i}
                  data-source-m={check?.source_distance_m}
                  data-adopted-m={q?.distance_m}
                  data-side-check={detail?.relation}
                  data-reliability={detail?.status}
                >
                  {q ? <PlotReading plot={q} /> : '비교 제외'}
                  {q && check && detail && (
                    <button
                      className="plot-probe"
                      type="button"
                      data-probe-phase={phase}
                      aria-pressed={selected}
                      onClick={() =>
                        select(
                          selected
                            ? undefined
                            : { review, phase, plot: q, check, detail },
                        )
                      }
                    >
                      {selected ? '접기' : onFocus ? '2D·3D 근거' : '당시 근거'}
                    </button>
                  )}
                </td>
              )
            })}
          </tr>
          {probe && pair.includes(probe.plot) && (
            <tr>
              <td colSpan={3}>
                <BoundaryEvidence probe={probe} />
              </td>
            </tr>
          )}
        </Fragment>
      )
    })
  }
  return (
    <div data-testid="tree-report" data-hash={review.preview_sha256}>
      <table>
        <thead>
          <tr>
            <th>평면 · m</th>
            <th>편집 시작</th>
            <th>{review.move.label}안</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th>
              외벽 최단
              <small>{sign(bWall.distance_m - aWall.distance_m)} m</small>
            </th>
            {[a, b].map((r, i) => (
              <td key={i}>
                {label(r)}
                <br />
                <strong>{r.walls[0].distance_m.toFixed(5)}</strong>
              </td>
            ))}
          </tr>
          <tr>
            <th>수관 여유</th>
            {[a, b].map((r, i) => (
              <td key={i} className={(r.crown_gap_m ?? 1) <= 0 ? 'warn' : ''}>
                {r.crown_gap_m == null ? '미확정' : gap(r.crown_gap_m)}
              </td>
            ))}
          </tr>
          {b.crown_gap_m == null && (
            <tr>
              <th>기호만</th>
              <td>{gap(a.symbol_gap_m)}</td>
              <td>{gap(b.symbol_gap_m)}</td>
            </tr>
          )}
          {plotRows(beds)}
          <tr>
            <th>직사 · 지면</th>
            <td>
              <Ray row={a} entities={entities} />
            </td>
            <td>
              <Ray row={b} entities={entities} />
            </td>
          </tr>
          {!!b.daily.length && (
            <tr>
              <th>직사 / {b.daily.length * 600}회</th>
              <td>{total(a)}회</td>
              <td>
                <strong>
                  {total(b)}회 ({sign(total(b) - total(a), 0)})
                </strong>
              </td>
            </tr>
          )}
          <tr>
            <th>통행 폭</th>
            {[a, b].map((r, i) => (
              <td key={i}>
                {r.passage.width_m == null
                  ? '판단 보류'
                  : r.passage.width_m.toFixed(3)}
              </td>
            ))}
          </tr>
        </tbody>
      </table>
      {diagnostics.length > 0 && (
        <details>
          <summary>
            경계 판정 근거 · 위치별 차이{' '}
            {diagnostics.filter((x) => x.relation === 'different').length}건
          </summary>
          음수는 안, 양수는 밖, 0은 경계 접촉입니다. 원문 선과 원호는 교목
          중심에서 본 회전수의 홀짝으로 비교합니다. 채택 다각형이 중심 거리와
          수관 겹침 면적의 기준입니다.
          <p>
            판독 보류는 일치나 외부 판정이 아닙니다. 원문이 교차하는 경우 홀짝
            결과는 참고용입니다. 이 비교로 도면이나 경계를 바꾸지 않습니다.
          </p>
          <small>
            장면 {review.move.base_scene_revision_id} · 검토{' '}
            {review.move.base_review_context_id}
          </small>
        </details>
      )}
      {!diagnostics.length && repaired.length > 0 && (
        <details>
          <summary>경계 판정 근거 · 보정 검토 {repaired.length}건</summary>
          채택한 다각형으로 중심의 안팎과 수관이 겹친 면적을 계산합니다.
          확대율과 표시 기호는 계산에 쓰지 않습니다.
          <p>
            원문에서 한 고리를 이룬 원호는 교목 중심에서 뻗은 반직선과 홀수 번
            만나면 안쪽으로 봅니다. 판독이 모호하면 비교를 보류합니다.
          </p>
          원호 거리는 비교용입니다. 원도면의 교차·접촉과 구멍을 확인할 때까지
          경계 보정은 미확정입니다.
          <small>보정 판본 {review.move.calibration_id}</small>
        </details>
      )}
      {b.blocked_reasons.map((s) => (
        <p className="warn" key={s}>
          {s}
        </p>
      ))}
      <details>
        <summary>식재 · 시설 · 최근접 교목 · 통행 근거</summary>
        <table>
          <tbody>
            {plotRows(plots.filter((p) => !beds.includes(p)))}
            {[a, b].some((r) => r.neighbors.length > 0) && (
              <tr>
                <th>
                  주변 교목
                  <br />
                  중심 / 수관
                </th>
                {[a, b].map((r, i) => (
                  <td key={i}>
                    {r.neighbors.map((n) => (
                      <p key={n.path}>
                        {n.species} · {n.path}
                        <br />
                        {n.distance_m.toFixed(4)} / {gap(n.crown_gap_m)}
                      </p>
                    ))}
                  </td>
                ))}
              </tr>
            )}
            <tr>
              <th>외벽점 XY</th>
              {[a, b].map((r, i) => (
                <td key={i}>
                  {r.walls.map((w) => (
                    <div key={w.entity_id}>
                      {w.label} · {w.xy.map((x) => x.toFixed(5)).join(' / ')}
                    </div>
                  ))}
                </td>
              ))}
            </tr>
          </tbody>
        </table>
        구역은 중심에서 경계까지 거리와 수관 투영 교집합입니다. 수관 여유는 외벽
        거리 − W/2입니다. 겹침만으로 입체 충돌이나 시공성을 확정할 수 없습니다.
        <p>
          {b.passage.missing.join(' · ')}{' '}
          {b.passage.missing.length > 0 && '자료가 필요합니다.'}
        </p>
      </details>
      <details>
        <summary>직사 전환 · 광원과 분석 범위</summary>
        {b.daily.map((d, i) => (
          <p key={d.day}>
            {d.day} 08~18시 매분 30초 · 600회 · 직사 {a.daily[i].clear} →{' '}
            {d.clear}
            <br />
            차폐 / 야간 / 보류{' '}
            {[a.daily[i], d]
              .map((x) => [x.blocked, x.night, x.unknown].join('/'))
              .join(' → ')}
            <br />
            열림 {d.opened.map(time).join(' · ') || '없음'}
            <br />
            차폐 {d.closed.map(time).join(' · ') || '없음'}
          </p>
        ))}
        건물 판본의 가정 높이와 상대 지면 0 m를 사용합니다. 화면 조명·다른
        수목·지형 영향은 제외하며 현장 일조는 미확정입니다.
      </details>
    </div>
  )
}

export function TreeHistory({
  decisions,
  entities,
  receipts,
}: {
  decisions: Decision[]
  entities: Entity[]
  receipts?: Domain['CommandReceipt'][]
}) {
  if (!decisions.length) return null
  return (
    <details data-testid="tree-history">
      <summary>결정 이력 · {decisions.length}</summary>
      {[...decisions].reverse().map((d) => {
        const r = d.review,
          l = r.move.light,
          receipt = receipts?.find((v) => v.change_set_id === d.id)
        return (
          <details key={d.id}>
            <summary>
              {{ apply: '채택', discard: '폐기', hold: '보류' }[d.action]} ·{' '}
              {r.move.label} · {d.reason}
            </summary>
            <p>
              {d.actor} · {new Date(d.created_at).toLocaleString()}
              <br />
              {receipt && (
                <span className="tree-receipt" data-testid="tree-receipt">
                  적용 영수증 {receipt.receipt_id}
                  <br />
                  저장 판본 {receipt.scene_revision_id}
                </span>
              )}
              {r.move.path} · {r.move.base_scene_revision_id}
              <br />
              시작 {r.start_xy.join(' / ')} → {r.target_xy.join(' / ')} m<br />
              CAD Δ {r.move.delta_m.join(' / ')} m ·{' '}
              {l.mode === 'date'
                ? l.day +
                  ' ' +
                  time(l.minute) +
                  ' ' +
                  l.timezone +
                  ' · ' +
                  l.latitude +
                  '° ' +
                  l.longitude +
                  '° / 북 ' +
                  l.north_deg +
                  '°'
                : '고정각 ' + l.azimuth_deg + '° / ' + l.elevation_deg + '°'}
            </p>
            <Comparison review={r} entities={entities} />
            <small>
              도면 {r.move.drawing_ids.join(' · ')} · 보정{' '}
              {r.move.calibration_id} · 입력 {r.basis_sha256}
            </small>
          </details>
        )
      })}
    </details>
  )
}
