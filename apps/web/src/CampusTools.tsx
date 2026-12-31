import { useMemo, useState } from 'react'
import type { Campus } from './campusEvidence'
import { intervalDistance } from './campusDistance'
import { box, type Block, type Topic } from './campusGeometry'
import { formatXY, metres, mm } from './buildingLines'
import type { XY } from './model'
import './campusEvidence.css'
import { EntranceProof, EntranceMenu } from './CampusEntrances'

const topics = {
  projection: '돌출부',
  tiles: '점자블록',
  passage: '필로티 표기',
  site: '주변 원선',
  entry: '출입부 대조',
}
const modes = { shell: '승인 본체', plane: '원문 평면', cut: '수평 단면' }
const from = {
  guide: '안내',
  search: '목록',
  plan: '2D 선택',
  model: '3D 선택',
}
const local = (p: XY, base: XY): XY => [p[0] - base[0], p[1] - base[1]]
const number = (v: number) => Number(v.toFixed(6))
const itemLabel = (c: Campus) =>
  c.tile?.chain.map((v) => v.handle).join(' / ') ||
  c.path?.handle ||
  c.opening?.handle ||
  c.note?.handle ||
  (c.reference ? c.reference.zone.floors + '층 구역' : '')
function passageHeight(b: Block) {
  const floors = Math.max(
    0,
    ...(b.facade?.pilotis?.map((v) => v.withheld_floors) ?? []),
  )
  const h = b.resolved.floorHeight
  return { floors, above: h && floors ? h * floors + 0.87 : null }
}
function Ruler({ c }: { c: Campus }) {
  const [draft, write] = useState<string>()
  const { ruler: r, profile: p, study: s, b, library: index, update } = c
  if (!r || !p || !s || !b || !index) return null
  const limits = p.sides.flatMap((side) =>
    [side.line, side.arc].flatMap((id) =>
      index.shapes
        .get(id)!
        .flat()
        .map((point) => point[r.k] - b.origin[r.k]),
    ),
  )
  const lo = Math.floor(Math.min(...limits)) - 1,
    hi = Math.ceil(Math.max(...limits)) + 1
  const delta =
    r.width != null && r.straight != null ? r.width - r.straight : null
  const set = (v: number) => {
    if (Number.isFinite(v)) update({ ordinate: Math.max(lo, Math.min(hi, v)) })
  }
  return (
    <div
      className="cv-row cv-ruler"
      data-testid="campus-ruler"
      data-intersections={r.range.flat().length}
      data-width={r.width ?? ''}
      data-straight={r.straight ?? ''}
    >
      {b.profiles.length > 1 && (
        <select
          aria-label="평면 경로"
          value={s.profile}
          onChange={(e) => update({ profile: +e.target.value })}
        >
          {b.profiles.map((x, i) => (
            <option key={i} value={i}>
              경로 {i + 1} · {x.axis}
            </option>
          ))}
        </select>
      )}
      <span>평면 {p.axis}</span>
      <input
        aria-label="평면 측정선 이동"
        type="range"
        min={lo}
        max={hi}
        step={0.001}
        value={s.ordinate}
        onChange={(e) => set(e.target.valueAsNumber)}
      />
      <input
        aria-label="평면 측정 위치"
        type="number"
        min={lo}
        max={hi}
        step="any"
        value={draft ?? s.ordinate}
        onChange={(e) => {
          write(e.target.value)
          set(e.target.valueAsNumber)
        }}
        onBlur={() => write(undefined)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur()
        }}
      />
      m<button onClick={() => set(0)}>외곽 최솟값</button>
      <button
        onClick={() =>
          set(
            number(
              (p.straight_range[0] + p.straight_range[1]) / 2 - b.origin[r.k],
            ),
          )
        }
      >
        직선부
      </button>
      <strong>{r.width == null ? '두 교점 미확인' : metres(r.width)}</strong>
      {delta != null && (
        <span>
          직선 대비 {delta > 1e-9 ? '+' : ''}
          {mm(delta)}
        </span>
      )}
      <button aria-pressed={s.green} onClick={c.toggleGreen}>
        녹지 대조
      </button>
      <span>평면 경로 간격 · 개방 범위 미확정</span>
    </div>
  )
}
function Guide({ c, b }: { c: Campus; b: Block }) {
  const s = c.study!,
    { floors, above } = passageHeight(b)
  const series =
    s.topic === 'tiles' ? b.grids : s.topic === 'projection' ? b.extensions : []
  return (
    <>
      <div className="cv-row">
        <button className="cv-back" onClick={c.back}>
          ← 단지로 복귀
        </button>
        <b>{b.entity.label}</b>
        <strong>{topics[s.topic]}</strong>
        {series.length > 1 &&
          series.map((_, i) => (
            <button
              key={i}
              data-cluster={i}
              aria-pressed={s.cluster === i}
              onClick={() => c.enter(b, s.topic, i)}
            >
              {i + 1}번 {s.topic === 'tiles' ? '띠' : '돌출부'}
            </button>
          ))}
        <span className="cv-segment">
          {(Object.keys(modes) as Array<keyof typeof modes>).map((k) => (
            <button
              key={k}
              data-mode={k}
              disabled={k === 'cut' && !b.height}
              aria-pressed={s.mode === k}
              onClick={() => c.update({ mode: k })}
            >
              {modes[k]}
            </button>
          ))}
        </span>
        {s.topic !== 'passage' && (s.green || c.matches.length > 0) && (
          <button aria-pressed={s.green} onClick={c.toggleGreen}>
            녹지 대조
          </button>
        )}
        <button onClick={() => c.refocus()} disabled={!c.hit}>
          선택 확대
        </button>
        <button onClick={() => c.enter(b, s.topic, s.cluster)}>
          처음 구도
        </button>
        <button
          onClick={() =>
            c.update({
              aim: {
                ...box(b.shape[0], 4),
                direction: [1.35, 0.67, 0.35],
                low: b.base,
                high: b.base + (b.height ?? 5),
              },
              mode: 'shell',
            })
          }
        >
          동 전체
        </button>
        {c.hit && (
          <span className="cv-key" data-testid="campus-pick">
            {from[s.from]} · {itemLabel(c)}
          </span>
        )}
        {s.hits.length > 1 && (
          <button
            data-testid="campus-next"
            onClick={() => c.update({ index: (s.index + 1) % s.hits.length })}
          >
            겹침 {s.index + 1}/{s.hits.length} ↻
          </button>
        )}
      </div>
      {s.mode === 'cut' && b.height != null && (
        <div className="cv-row cv-cut">
          <b>단면 검토</b> 상대 Z
          {[0.87, 4.31, ...(above ? [above] : [])]
            .filter((z) => z < b.height!)
            .map((z, i) => (
              <button
                key={z}
                data-cut={z}
                onClick={() => c.update({ cut: z })}
                aria-pressed={s.cut === z}
              >
                {i >= 2 ? '하부 ' + floors + '개 층 위 · ' : ''}
                {metres(z)}
              </button>
            ))}
          <span>채택된 본체의 수평 절단 · 저장 형상 유지</span>
        </div>
      )}
      {s.topic === 'passage' && <Ruler c={c} />}
    </>
  )
}
export function CampusTools({ c }: { c: Campus }) {
  const { study: s, library, b, query } = c
  if (!c.enabled || (!c.available && !query.isPending && !query.isError))
    return null
  const choice = (block: Block, topic: Topic, count: number) =>
    count > 0 && (
      <button
        key={block.id + topic}
        data-open={topic}
        data-tower={block.id}
        onClick={() => c.enter(block, topic)}
      >
        <b>{block.entity.label}</b> {topics[topic]}
        {topic === 'passage' ? '' : ' ' + count}
      </button>
    )
  return (
    <section
      className={'cv-tools' + (s ? ' inspecting' : '')}
      aria-label="단지 건축 상세"
      data-testid="campus-tools"
      data-ready={!!library}
      data-edition={library?.data.edition}
      data-scene={c.revision}
      data-binding={library?.data.binding_sha256}
      data-entity={b?.id}
      data-topic={s?.topic}
      data-id={c.hit?.id}
      data-from={s?.from}
      data-mode={s?.mode}
      data-index={s?.index}
      data-edge={c.hit?.edge}
      data-overlap={c.hit?.overlap}
    >
      {b && s ? (
        <Guide c={c} b={b} />
      ) : (
        <div className="cv-row">
          <strong className="cv-title">건축 상세</strong>
          {query.isError ? (
            <button onClick={() => query.refetch()}>
              원문 연결 실패 · 다시 시도
            </button>
          ) : !library ? (
            <span role="status">본도와 녹지 경계를 대조하는 중…</span>
          ) : (
            <>
              {library.buildings.map((block) =>
                choice(block, 'projection', block.extensions.length),
              )}
              {library.buildings.map((block) =>
                choice(
                  block,
                  'tiles',
                  block.grids.reduce((v, g) => v + g.items.length, 0),
                ),
              )}
              {library.buildings.map((block) =>
                choice(block, 'passage', block.pilotis.length),
              )}
              <EntranceMenu c={c} />
              <select
                aria-label="동별 주변 원선"
                value=""
                onChange={(e) => {
                  const block = library.buildings.find(
                    (b) => b.id === e.target.value,
                  )
                  if (block) c.enter(block, 'site')
                }}
              >
                <option value="" disabled>
                  주변 원선
                </option>
                {library.buildings.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.entity.label} · {b.strokes.length}경로
                  </option>
                ))}
              </select>
              <span className="cv-hint">본도와 조경 도면 · 검토 전용</span>
            </>
          )}
        </div>
      )}
    </section>
  )
}

function Passage({ c, b }: { c: Campus; b: Block }) {
  const { profile, ruler: r, library, study: s } = c
  const { floors } = passageHeight(b)
  return (
    <>
      <div className="cv-note">
        {b.pilotis.map((n) => (
          <button key={n.id} onClick={() => c.select([{ id: n.id }])}>
            {n.text} · {n.handle}
          </button>
        ))}
        <b>개방 위치·높이·기둥 미확정</b>
        <span>
          기존 외관은 아래 {floors}개 층의 반복 창호를 생략합니다. 승인 본체는
          막혀 있습니다. 원도 표기와 교점으로 통행 가능 여부를 판정할 수
          없습니다.
        </span>
      </div>
      {library && s && profile && r && (
        <div className="cv-columns">
          {profile.sides.map((side, i) => (
            <article key={side.line}>
              <strong>
                경로 {i + 1} ·{' '}
                {r.range[i]
                  .map(
                    ({ point, path }) =>
                      path.handle +
                      ' ' +
                      (r.k ? 'X' : 'Y') +
                      ' ' +
                      metres(point[r.along] - b.origin[r.along]),
                  )
                  .join(' / ') || '교점 없음'}
              </strong>
              <div className="cv-row">
                {[side.line, side.arc].map((id) => {
                  const path = library.paths.get(id)!
                  return (
                    <button
                      key={id}
                      data-stroke={path.handle}
                      aria-pressed={id === c.hit?.id}
                      onClick={() => c.select([{ id }])}
                    >
                      {path.handle} ·{' '}
                      {path.kind === 'ARC'
                        ? 'R ' + metres(path.edges[0].radius_m!)
                        : '직선'}
                    </button>
                  )
                })}
              </div>
              <details>
                <summary>연결 후보와 이격 {side.connections.length}건</summary>
                {side.connections.map((v, j) => (
                  <div key={j} className="cv-row">
                    <button onClick={() => c.select([{ id: v.path_id }])}>
                      {v.part === 'line' ? '직선' : '원호'} →{' '}
                      {library.paths.get(v.path_id)?.handle}
                    </button>
                    최근접 {mm(v.gap_m)} · 정점 {mm(v.vertex_gap_m)}
                  </div>
                ))}
              </details>
            </article>
          ))}
        </div>
      )}
    </>
  )
}
function SheetProof({ c }: { c: Campus }) {
  const d = c.library!.data,
    b = c.b!
  const t = c.tile,
    h = c.path,
    label = c.note
  const rel = (t ?? h ?? label)?.relations
  const edge = c.hit?.edge ?? (h?.edges.length === 1 ? 0 : undefined)
  const v = edge == null ? undefined : h?.edges[edge]
  const match =
    c.segment?.overlap == null ? undefined : d.matches[c.segment.overlap]
  const gap = useMemo(
    () =>
      match && v
        ? intervalDistance(v, match.green_from, match.green_to, b.shape)
        : null,
    [match, v, b.shape],
  )
  const target = d.drawings[h?.role === 'green' ? 1 : 0]
  const sources = d.originals[h?.role === 'green' ? 1 : 0]
  const [text, query] = useState('')
  const list = [...b.strokes, ...b.labels].filter((x) =>
    (x.handle + ' ' + x.layer + ' ' + ('text' in x ? x.text : ''))
      .toLowerCase()
      .includes(text.toLowerCase()),
  )
  const through = new Set(
    c.profile?.sides.flatMap((s) => [
      s.line,
      s.arc,
      ...s.connections.map((t) => t.path_id),
    ]),
  )
  const shared = c.matches.filter(
    (m) =>
      through.has(m.base_id) || m.base_id === h?.id || m.green_id === h?.id,
  )
  return (
    <>
      {t && (
        <div className="cv-note">
          <strong>
            {t.layer} · {t.frame_handle}
          </strong>
          <span>
            {t.dots.length}개 원 · 반지름 {mm(t.dots[0].radius_m)} · 삽입점 (
            {formatXY(local(t.placement, b.origin))}) m
          </span>
          <span>돌기 높이·바닥 두께·시공 물량 미확정</span>
        </div>
      )}
      {b.extensions.length > 0 && (
        <div className="cv-row">
          <b>
            돌출 평면 {number(b.extensions.reduce((n, g) => n + g.area, 0))} m²
          </b>
          {b.extensions.map((group, i) => (
            <span key={i} className="cv-row">
              {i + 1}번
              {group.items.map((part) => (
                <button
                  key={part.id}
                  data-projection={part.id}
                  style={{ borderInlineStart: '5px solid ' + part.color }}
                  aria-pressed={part === c.reference}
                  onClick={() => c.select([{ id: part.id }])}
                >
                  {part.zone.floors}층 구역 · {number(part.area)} m²
                </button>
              ))}
            </span>
          ))}
          <span>채택 높이와의 교차 · 수직 범위와 용도는 미확정</span>
        </div>
      )}
      {h && (
        <div className="cv-row">
          <strong>
            {h.handle} · {h.kind} · {h.layer}
          </strong>
          {h.closed ? '폐합' : '열림'} ·{' '}
          {edge == null
            ? '경로 전체 · ' + h.edges.length + '변'
            : '변 ' + (edge + 1) + '/' + h.edges.length}
          {c.segment && (
            <span>
              공통 구간 ({formatXY(local(c.segment.points[0], b.origin))}) → (
              {formatXY(
                local(c.segment.points[c.segment.points.length - 1], b.origin),
              )}
              ) m
            </span>
          )}
          {match && (
            <strong
              className="cv-key"
              data-testid="common-distance"
              data-distance-m={gap}
            >
              선택 구간 → {b.entity.label} 본체 평면 최단거리{' '}
              {gap == null ? '계산 보류' : '약 ' + metres(gap)}
            </strong>
          )}
          {v && (
            <span>
              {match && '원문 변 전체 '}({formatXY(local(v.start, b.origin))}) →
              ({formatXY(local(v.end, b.origin))}) m
            </span>
          )}
          {v?.sweep_rad && (
            <span>
              {v.sweep_rad > 0 ? '반시계' : '시계'} · R {metres(v.radius_m!)} ·{' '}
              {number((Math.abs(v.sweep_rad) * 180) / Math.PI)}°
            </span>
          )}
          {h.boundaries.length > 0 && (
            <span>참조 경계 {h.boundaries.join(' · ')}</span>
          )}
        </div>
      )}
      {label && (
        <p>
          {label.text} · {label.alignment} · 기준 (
          {formatXY(local(label.point, b.origin))}) m · 글자 상자는 대체 글꼴
          추정 · 지시 범위 미확정
        </p>
      )}
      {rel && (
        <div className="cv-row">
          {rel.map((r) => (
            <span key={r.entity_id}>
              {
                c.library?.buildings.find((x) => x.id === r.entity_id)?.entity
                  .label
              }{' '}
              ·{' '}
              {
                {
                  crosses: '평면 교차',
                  near: '근접 후보',
                  linked: '끝점 연결 후보',
                  projection: '돌출부 인접',
                  partial: '녹지 부분 대응',
                  text: '주변 문자',
                }[r.reason]
              }{' '}
              · {h ? '원문 경로 전체' : t ? '테두리 면' : '문자 기준점'}에서
              본체까지 {mm(r.distance_m)}
            </span>
          ))}
          {rel.length > 1 && <b>복수 동 후보 · 귀속 보류</b>}
        </div>
      )}
      {shared.length > 0 && (
        <details open={c.study?.green || undefined}>
          <summary>녹지 원문 대조 · {shared.length}구간</summary>
          <p>
            녹색 점선은 겹치는 부분입니다. 해치와 폴리선은 각각 추적합니다. 부분
            대응을 연장하지 않습니다.
          </p>
          {shared.map((m) => (
            <div key={m.overlap} className="cv-row">
              <button
                data-pair={m.overlap}
                aria-pressed={m.overlap === c.hit?.overlap}
                onClick={() => c.selectOverlap(m)}
              >
                {c.library!.paths.get(m.base_id)?.handle} ↔{' '}
                {c.library!.paths.get(m.green_id)?.handle} · 변{' '}
                {m.green_edge + 1}
              </button>
              <span>
                공통 {metres(m.length_m)} · 이 쌍에서 남은 본도{' '}
                {metres(m.residual_m)} · 이격 {mm(m.offset_m)}
              </span>
            </div>
          ))}
        </details>
      )}
      <details>
        <summary>원문 경로와 판본 · {target.name} · 모델 공간</summary>
        <p>
          외곽 최소 XY 기준 · 평면 m · 보정{' '}
          {metres(Math.hypot(d.matrix[0], d.matrix[3]))}/단위 ·{' '}
          {d.calibration_id}
        </p>
        <p>
          변환본 {target.source_version_id} · SHA-256 {target.sha256}
        </p>
        {sources.length ? (
          sources.map((s) => (
            <p key={s.conversion_id}>
              원본 {s.source_version_id} · 변환 {s.conversion_id} · SHA-256{' '}
              {s.sha256}
            </p>
          ))
        ) : (
          <p>이 저장본은 변환 원본 연결 미등록</p>
        )}
        <p>
          판본 {d.scene_revision_id} · {d.edition}
        </p>
        <p>
          외부참조{' '}
          {d.xrefs.map((v) => v.handle + ' → ' + v.definition_id).join(' / ')} ·
          공통 배치 기준 · 검토 판본 {d.review_context_id}
        </p>
        {t && (
          <>
            {t.chain.map((step, i) => (
              <p key={i}>
                배치 {step.handle} → 정의 {step.definition_id} · 돌출{' '}
                {step.extrusion.join(' / ')} · 배율 {step.scale.join(' / ')} ·
                회전 {number(step.rotation_deg)}° · 정의 기준점{' '}
                {step.base.join(' / ')} · 원본 삽입점 {step.insert.join(' / ')}
              </p>
            ))}
            <p>
              네 모서리{' '}
              {t.corners
                .map((p) => '(' + formatXY(local(p, b.origin)) + ')')
                .join(' · ')}
            </p>
            <p>원 {t.dots.map((x) => x.handle).join(' · ')}</p>
          </>
        )}
        {d.warnings.length > 0 && <p>판독 보류 · {d.warnings.join(' / ')}</p>}
      </details>
      <details>
        <summary>동 주변의 평면 경로 및 문자 찾기</summary>
        <input
          placeholder="핸들, 레이어, 문자"
          aria-label="외부 원문 필터"
          value={text}
          onChange={(e) => query(e.target.value)}
        />
        <span>
          {' '}
          {list.length}건
          {list.length > 50 ? ' 중 첫 50건 · 검색어로 좁혀 주세요' : ''} ·
          선·문자는 검토 근거입니다. 시공 부재로 산입하지 않습니다.
        </span>
        <div className="cv-row">
          {list.slice(0, 50).map((x) => (
            <button
              key={x.id}
              aria-pressed={c.hit?.id === x.id}
              onClick={() => c.search(x.id)}
            >
              {x.handle} · {x.layer} · {'text' in x ? x.text : x.kind}
            </button>
          ))}
        </div>
      </details>
    </>
  )
}
export function CampusProof({ c }: { c: Campus }) {
  const { b, study: s, library } = c
  if (!s || !b || !library) return null
  return (
    <section key={b.id} className="cv-proof" data-testid="campus-proof">
      {s.topic === 'passage' && <Passage c={c} b={b} />}
      {s.topic === 'entry' && <EntranceProof c={c} b={b} />}
      <SheetProof c={c} />
    </section>
  )
}
