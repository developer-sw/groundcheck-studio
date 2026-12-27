import type { Domain } from '@groundcheck/contracts'
import type { Entity } from './model'

type Reading = Domain['TreeReading']
type Decision = Domain['TreeDecision']
const sign = (x: number, digits = 4) => (x > 0 ? '+' : '') + x.toFixed(digits)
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
}: {
  review: Domain['TreeReview']
  entities: Entity[]
}) {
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
  const beds = plots.filter((pair) =>
    pair.some(
      (p) =>
        p &&
        ['groundcover', 'shrub'].includes(p.kind) &&
        (p.distance_m <= 1 || (p.overlap_m2 ?? 0) > 0),
    ),
  )
  const total = (r: Reading) => r.daily.reduce((n, row) => n + row.clear, 0)
  function plotRows(rows: typeof plots) {
    return rows.map((pair) => {
      const p = (pair[0] ?? pair[1])!
      return (
        <tr key={id(p)}>
          <th>
            {p.label}
            <small>{id(p)}</small>
          </th>
          {pair.map((q, i) => (
            <td key={i}>
              {q ? (
                <>
                  {sign(q.distance_m)}{' '}
                  {q.distance_m < 0 ? '안' : q.distance_m > 0 ? '밖' : '접촉'}
                  <br />
                  {q.overlap_m2 == null
                    ? 'W 보류'
                    : q.overlap_m2.toFixed(5) + ' ㎡'}
                </>
              ) : (
                '비교 제외'
              )}
            </td>
          ))}
        </tr>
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
}: {
  decisions: Decision[]
  entities: Entity[]
}) {
  if (!decisions.length) return null
  return (
    <details data-testid="tree-history">
      <summary>결정 이력 · {decisions.length}</summary>
      {[...decisions].reverse().map((d) => {
        const r = d.review,
          l = r.move.light
        return (
          <details key={d.id}>
            <summary>
              {{ apply: '채택', discard: '폐기', hold: '보류' }[d.action]} ·{' '}
              {r.move.label} · {d.reason}
            </summary>
            <p>
              {d.actor} · {new Date(d.created_at).toLocaleString()}
              <br />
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
