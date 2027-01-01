import type { Domain } from '@groundcheck/contracts'
import {
  axes,
  color,
  formatXY,
  metres,
  mm,
  names,
  pathName,
  relation,
  roles,
  target,
  type Capture,
  type Frame,
  type Stroke,
  type Target,
} from './buildingLines'
import { stateLabel } from './buildingHeight'

function EdgeComparison({
  frame,
  current,
  choose,
}: {
  frame: Frame
  current: Target
  choose: (t: Target) => void
}) {
  const { path, edge } = current
  const selected = path.edges[edge]
  const match = selected.match
  const same = frame.drawing.paths.find((p) => p.id === match?.path_id)
  const neighbor = frame.drawing.paths.find(
    (p) => p.id === path.adjacent?.path_id,
  )
  const opposite = same && match && same.edges[match.edge].points
  const near = path.edges.filter((e) => e.match?.relation === 'near')
  return (
    <section className="bl-compare" data-testid="line-comparison">
      <h4>
        원문 {edge + 1}번 변 {selected.curved ? '· 곡선' : ''}
      </h4>
      <dl>
        <dt>A</dt>
        <dd>{formatXY(selected.points[0])}</dd>
        <dt>B</dt>
        <dd>{formatXY(selected.points.at(-1)!)}</dd>
      </dl>
      {match && same && opposite && (
        <>
          <p className="bl-measure">
            <b style={{ color: color[match.relation] }}>
              {relation[match.relation]}
            </b>
            <strong>{mm(match.deviation_m)}</strong>
          </p>
          <button
            className="bl-inline"
            onClick={() => choose(target(same, match.edge))}
          >
            {pathName(same)} · {match.edge + 1}번 변{' '}
            {match.reversed ? '역방향' : '정방향'} ↗
          </button>
          <p>
            같은 배치에서 두 끝점의 최대 편차가 가장 작은 해치 변입니다. 두 변이
            다르면 같은 경계로 보지 않습니다.
          </p>
          {selected.alternatives && (
            <details data-testid="line-alternatives">
              <summary>
                비슷한 해치 변 {selected.alternatives.length}개 더 보기
              </summary>
              <p>
                최소 편차와 차이가 0.0001 mm 이내입니다. 한 변으로 귀속하지
                않습니다.
              </p>
              {selected.alternatives.map((m) => {
                const peer = frame.drawing.paths.find((s) => s.id === m.path_id)
                return (
                  peer && (
                    <p key={m.path_id + '/' + m.edge}>
                      <button
                        className="bl-inline"
                        onClick={() => choose(target(peer, m.edge))}
                      >
                        {pathName(peer)} · {m.edge + 1}번 변{' '}
                        {m.reversed ? '역방향' : '정방향'} ↗
                      </button>
                      <br />
                      {relation[m.relation]} · {mm(m.deviation_m)}
                    </p>
                  )
                )
              })}
            </details>
          )}
          <details>
            <summary>두 끝점의 편차와 비교 기준</summary>
            <dl>
              {['A', 'B'].map((v, i) => (
                <div key={v}>
                  <dt>{v}</dt>
                  <dd>
                    {mm(
                      Math.hypot(
                        ...selected.points[i].map(
                          (x, k) => x - opposite[match.reversed ? 1 - i : i][k],
                        ),
                      ),
                    )}
                  </dd>
                </div>
              ))}
            </dl>
            <p>
              대응 ≤ 0.0001 mm, 근접 ≤ 0.1 mm. 판독과 전달 정밀도에 따른
              구분이며 시공 허용차로 쓰지 않습니다.
            </p>
          </details>
        </>
      )}
      {near.length > 0 && (
        <div className="bl-near">
          근접 변{' '}
          {near.map((e) => (
            <button key={e.index} onClick={() => choose(target(path, e.index))}>
              {e.index + 1}번
            </button>
          ))}
        </div>
      )}
      {neighbor && path.adjacent && (
        <p>
          구간을 가장 길게 공유하는 해치{' '}
          <button
            className="bl-inline"
            onClick={() => choose(target(neighbor))}
          >
            {pathName(neighbor)} · {metres(path.adjacent.length_m)} ↗
          </button>
        </p>
      )}
      {path.boundary_handles.length > 0 && (
        <p>해치의 원 경계 {path.boundary_handles.join(' · ')}</p>
      )}
      {path.kind === 'HATCH' && (
        <div>
          이 루프를 지지하는 원선
          <div>
            {frame.drawing.paths
              .filter((p) => p.adjacent?.path_id === path.id)
              .map((s) => (
                <button key={s.id} onClick={() => choose(target(s))}>
                  {pathName(s)}
                </button>
              ))}
          </div>
        </div>
      )}
    </section>
  )
}

function WallProof({
  frame,
  current,
  choose,
}: {
  frame: Frame
  current: Target
  choose: (t: Target) => void
}) {
  const { path, link } = current
  const zone = frame.zones?.find((z) => z.zone_id === link?.zone_id)
  const labels = frame.drawing.floor_labels.filter(
    (t) => !zone || zone.evidence_ids.includes(t.evidence_id),
  )
  return (
    <section>
      <h4>
        승인 외벽과의 평면 대응 <span>{path.supports.length}구간</span>
      </h4>
      {path.supports.length ? (
        <div className="bl-wall-list">
          {path.supports.map((s, i) => (
            <button
              key={i}
              data-link={i}
              aria-pressed={s === link}
              onClick={() => choose(target(path, s.edge, s))}
            >
              <span>{s.edge + 1}번 변</span>
              <span>{axes(s.normal)}</span>
              <b>{metres(s.length_m)}</b>
            </button>
          ))}
        </div>
      ) : null}
      {link ? (
        <div className="bl-linked">
          <dl>
            <dt>외벽 높이</dt>
            <dd>
              {metres(link.top_m - link.base_m)} ·{' '}
              {zone ? '가정' : stateLabel[frame.resolved.heightState]}
            </dd>
            <dt>층수</dt>
            <dd>
              {link.floors}층 · 층당 {metres(link.storey_m)}
            </dd>
            <dt>양 끝 이격</dt>
            <dd>{link.offsets_m.map((v) => mm(Math.abs(v))).join(' / ')}</dd>
          </dl>
          <details>
            <summary>투영 범위와 외향 법선</summary>
            <p>외벽 {link.wall_index + 1}번 · 사용 단위 m</p>
            <dl>
              <dt>원선</dt>
              <dd>{link.source.map(formatXY).join(' → ')}</dd>
              <dt>투영</dt>
              <dd>{link.wall.map(formatXY).join(' → ')}</dd>
              <dt>법선 XY</dt>
              <dd>{formatXY(link.normal)}</dd>
              <dt>높이 범위</dt>
              <dd>
                {metres(link.base_m)} ~ {metres(link.top_m)}
              </dd>
            </dl>
            {link.zone_id && <p>구역 {link.zone_id}</p>}
            {labels?.map((t) => (
              <p key={t.handle}>
                {t.floors}F · 문자 {t.handle}
              </p>
            ))}
            <p>
              양 끝 이격 20 mm 이내, 방향 차이 0.2° 이내의 평면 투영입니다.
              원선의 높이·용도·마감은 미확정입니다.
            </p>
          </details>
        </div>
      ) : (
        <p className="bl-warn">
          이 변에서 외벽 구간과 높이를 함께 특정할 수 없습니다. 기준면에서
          확인하세요.
        </p>
      )}
    </section>
  )
}

type ProofProps = {
  frame: Frame
  inspection?: Domain['FacadeBuilding']
  capture?: Capture
  choose: (t: Target) => void
  cycle: (index: number) => void
  clear: () => void
}
export default function BuildingLineProof({
  frame,
  inspection,
  capture,
  choose,
  cycle,
  clear,
}: ProofProps) {
  const { entity, drawing, resolved, zones } = frame
  const { source, paths } = drawing
  const current = capture?.hits[capture.index]
  const s = current?.path
  const band = inspection?.bands.find((b) => b.band_id === s?.band_id)
  const find = (id: string) => {
    const value = paths.find((t) => t.id === id)
    if (value) choose(target(value))
  }
  const pending = [...drawing.warnings, ...(s?.warnings ?? [])]
  const heights = zones?.map(
    (z) => z.floors + '층 ' + metres(z.floors * z.floor_height_m),
  ) ?? [
    (resolved.floors ? resolved.floors + '층 ' : '') +
      (resolved.heightM === null ? '미확인' : metres(resolved.heightM)),
  ]
  const lookup = (p: Stroke) => (
    <option key={p.id} value={p.id}>
      {pathName(p)} · {p.edges.length}변
    </option>
  )
  return (
    <aside className="bl-proof" aria-label="원선 근거">
      <div className="bl-proof-head">
        <strong>원문 근거</strong>
        {s && <button onClick={clear}>선택 해제</button>}
        <select
          value={s?.id ?? ''}
          aria-label="배치 내 원선 찾기"
          onChange={(e) => find(e.target.value)}
        >
          <option disabled value="">
            이 배치의 원선 {paths.length}개
          </option>
          {roles.map((r) => (
            <optgroup key={r} label={names[r]}>
              {paths.filter((p) => p.role === r).map(lookup)}
            </optgroup>
          ))}
        </select>
      </div>
      <div className="bl-proof-body" key={s?.id}>
        {s && current && capture && (
          <>
            <section
              data-testid="line-origin"
              data-path={s.id}
              data-handle={s.handle}
              data-edge={current.edge}
            >
              <div className="bl-id">
                <b style={{ color: color[s.role] }}>{names[s.role]}</b>
                <strong>{pathName(s)}</strong>
                <span>
                  {s.closed === null ? '개별 변' : s.closed ? '닫힘' : '열림'}
                </span>
              </div>
              <p>
                {s.kind} · {s.layer} · {s.edges.length}변
              </p>
              {capture.hits.length > 1 && (
                <div className="bl-cycle">
                  <button aria-label="이전 겹침" onClick={() => cycle(-1)}>
                    ‹
                  </button>
                  <span>
                    겹침 후보 {capture.index + 1} / {capture.hits.length}
                  </span>
                  <button aria-label="다음 겹침" onClick={() => cycle(1)}>
                    ›
                  </button>
                </div>
              )}
              <details>
                <summary>원시 첫점과 끝점 · {mm(s.gap_m)}</summary>
                <p>정의 좌표 XYZ · 도면 단위</p>
                {s.definition_ends.map((p, i) => (
                  <p key={i}>{p.join(', ')}</p>
                ))}
                <p>
                  장면 좌표 XY (m) ·{' '}
                  {s.closed
                    ? '끝점은 원문 폐합 변 직전의 정점입니다.'
                    : '미세 간격은 원본 좌표 차이에 배율과 보정을 적용했습니다.'}
                </p>
                <p>{s.ends.map(formatXY).join(' → ')}</p>
              </details>
              {pending.map((m, i) => (
                <p className="bl-warn" key={i}>
                  {m}
                </p>
              ))}
            </section>
            <WallProof frame={frame} current={current} choose={choose} />
            <EdgeComparison frame={frame} current={current} choose={choose} />
          </>
        )}
        {!s && (
          <section>
            <h4>{entity.label} · 한 동 보기</h4>
            <p>
              평면 원선이나 입체 외벽을 누르세요. 가려진 원선은 기준면 보기에서
              선택할 수 있습니다.
            </p>
            {pending.map((m, i) => (
              <p className="bl-warn" key={i}>
                {m}
              </p>
            ))}
          </section>
        )}
        <section>
          <h4>{entity.label} · 승인 형상</h4>
          <p>
            {heights.join(' / ')} ·{' '}
            {zones ? '높이 가정' : stateLabel[resolved.heightState]}
          </p>
          <p>
            기준면 {metres(frame.base)} ·{' '}
            {resolved.baseState === 'known' && !zones
              ? '확인'
              : '상대 표고 가정'}
          </p>
          {band?.floor_handle && <p>앞면 층수 문자 {band.floor_handle}</p>}
          {!!drawing.floor_labels.length && (
            <details>
              <summary>원문 층수 표기 {drawing.floor_labels.length}개</summary>
              {drawing.floor_labels.map((t) => (
                <p key={t.evidence_id}>
                  {t.handle} · {t.floors}F<br />
                  {formatXY(t.point)} m
                </p>
              ))}
              <p>
                문자 위치는 장면 좌표입니다. 층수만으로 실측 높이를 확정할 수
                없습니다.
              </p>
            </details>
          )}
          {inspection?.pilotis?.map((p) => (
            <p className="bl-warn" key={p.handle}>
              필로티 표기 {p.handle} · 하부 {p.withheld_floors}개 층의 창호만
              생략했습니다. 실제 개방 범위는 미확정입니다.
            </p>
          ))}
          {(entity.height_zones?.proposal.projections?.length ?? 0) > 0 && (
            <p className="bl-warn">
              분홍색 돌출부의 실제 수직 범위는 미확정입니다.
            </p>
          )}
          <p>
            외관 예시의 창호와 마감은 표시용 가정입니다. 기준면의 선은 수직
            형상의 근거로 사용하지 않습니다.
          </p>
        </section>
        {source && (
          <section>
            <h4>원본 배치</h4>
            <dl>
              <dt>경로</dt>
              <dd>{source.insert_path.join(' → ')}</dd>
              <dt>정의</dt>
              <dd>
                {source.definition_id} · {source.block_handle}
              </dd>
              <dt>외곽</dt>
              <dd>{source.outline_handle}</dd>
            </dl>
            <details>
              <summary>원본 지문과 고정 판본</summary>
              <p>모델 공간 · 판독기 {source.reader_version}</p>
              {source.originals.map((o) => (
                <p key={o.conversion_id}>
                  원본 {o.source_version_id}
                  <br />
                  SHA-256 {o.sha256}
                  <br />
                  변환 기록 {o.conversion_id}
                </p>
              ))}
              <p>
                DXF {source.source_version_id}
                <br />
                SHA-256 {source.source_sha256}
              </p>
              <p>객체 {entity.entity_id}</p>
              <p>객체 판본 {drawing.version_id}</p>
              <p>삽입 근거 {source.anchor_id}</p>
              <p>보정 {source.calibration_id ?? '선언 단위'}</p>
              {s && <p>원선 {s.id}</p>}
            </details>
          </section>
        )}
      </div>
    </aside>
  )
}
