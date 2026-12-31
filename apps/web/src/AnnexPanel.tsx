import { useMemo, useState } from 'react'
import { roleNames, type Item, type Landscape } from './siteModel'
import type { XY } from './model'
import { shade } from './annexDrawing'
import './annex.css'

const xy = ([x, y]: XY) => [x, y].map((n) => n.toFixed(6)).join(' · ') + ' m'
const distance = (n: number) =>
  n < 0.1 ? (n * 1000).toFixed(6) + ' mm' : n.toFixed(6) + ' m'

function Relations({
  state,
  related,
}: {
  state: Landscape
  related: { item: Item; relation: string; distance_m?: number }[]
}) {
  const [filter, setFilter] = useState('')
  const [limit, setLimit] = useState(10)
  if (!related.length) return null
  const matched = filter
    ? related.filter(({ item }) =>
        (item.label + ' ' + item.id)
          .toLowerCase()
          .includes(filter.trim().toLowerCase()),
      )
    : related
  return (
    <div className="annex-links" aria-label="같은 위치의 도면 근거">
      {related.length > 10 && (
        <label className="annex-filter">
          인접 근거 {matched.length}개
          <input
            type="search"
            placeholder="경로 또는 레이어"
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value)
              setLimit(10)
            }}
          />
        </label>
      )}
      {matched.slice(0, limit).map(({ item, relation, distance_m }) => (
        <button
          type="button"
          key={item.id + relation}
          data-related={item.id}
          onClick={() => state.pick(item)}
        >
          <span>
            {item.label} <b>{item.path}</b>
          </span>
          <small>
            {roleNames[item.id.split('/')[0] as keyof typeof roleNames]} ·{' '}
            {relation}
            {distance_m !== undefined ? ' · ' + distance(distance_m) : ''}
          </small>
        </button>
      ))}
      {matched.length > limit && (
        <button type="button" onClick={() => setLimit((n) => n + 20)}>
          인접 근거 더 보기 · {matched.length - limit}개 남음
        </button>
      )}
    </div>
  )
}

function Siblings({ active, state }: { active: Item; state: Landscape }) {
  const record = active.annex!
  const choices = state.items.filter(
    (v) =>
      v.annex?.frame &&
      v.annex.drawing === record.drawing &&
      v.annex.frame === record.frame,
  )
  if (choices.length < 2) return null
  const describe = (i: Item) =>
    i.annex!.source.handle +
    ' · ' +
    i.annex!.source.layer +
    ' · ' +
    distance(i.annex!.length_m ?? 0)
  const tiny = choices.filter((v) => (v.annex?.length_m ?? 1) < 0.001)
  const overlaps = choices.filter((v) =>
    v.annex!.links.some((l) => l.relation.includes('동일 순서')),
  )
  return (
    <div className="annex-siblings">
      <label>
        같은 배치 {choices.length}개
        <select
          aria-label="같은 배치의 원문 선택"
          value={active.id}
          onChange={(e) => {
            const item = choices.find((v) => v.id === e.target.value)
            if (item) state.locate(item)
          }}
        >
          {choices.map((v) => (
            <option key={v.id} value={v.id}>
              {describe(v)}
            </option>
          ))}
        </select>
      </label>
      {tiny.length > 0 && (
        <button
          type="button"
          onClick={() =>
            state.locate(tiny[(tiny.indexOf(active) + 1) % tiny.length])
          }
        >
          1 mm 미만 선 {tiny.length}개
        </button>
      )}
      {overlaps.length > 0 && (
        <button
          type="button"
          onClick={() =>
            state.locate(
              overlaps[(overlaps.indexOf(active) + 1) % overlaps.length],
            )
          }
        >
          포개진 원문 {overlaps.length}개
        </button>
      )}
    </div>
  )
}

export function AnnexPanel({ state }: { state: Landscape }) {
  const { active, site, items } = state
  const record = active?.annex
  const plan = site.layers.annex
  const index = useMemo(
    () => new Map(items.map((row) => [row.id, row])),
    [items],
  )
  if (!plan || !active) return null
  if (!record) {
    if (!active.area) return null
    const related = items.filter((i) =>
      i.annex?.links.some((e) => e.target === active.id),
    )
    return related.length ? (
      <section className="annex-proof">
        <strong>맞닿거나 가까운 원선</strong>
        <Relations
          state={state}
          related={related.map((item) => ({ item, relation: '경계 대조' }))}
        />
      </section>
    ) : null
  }
  const { source: s, category, label, area_m2, length_m, band, hatch } = record
  const frame = plan.frames.find(
    (f) => f.drawing === record.drawing && f.path === record.frame,
  )
  const origins = plan.origins?.find(
    (v) => v.drawing === record.drawing,
  )?.originals
  const links = record.links
    .flatMap((l) => {
      const item = index.get(l.target)
      return item ? [{ item, ...l }] : []
    })
    .sort(
      (a, b) =>
        Number(!!a.item.annex && !a.item.annex.label) -
        Number(!!b.item.annex && !b.item.annex.label),
    )
  return (
    <section className="annex-proof" key={active.id} data-annex={active.id}>
      <div className="annex-stripe" style={{ borderColor: shade[category] }}>
        <b>
          {roleNames[record.drawing]} · {s.layer}
        </b>
        <span>
          {s.kind}{' '}
          {s.kind === 'LWPOLYLINE' && (s.closed ? ' · 폐합' : ' · 열림')}
        </span>
        <span>평면 근거 · 높이 미확인 · 집계 제외</span>
      </div>
      {(length_m != null || label) && (
        <div className="annex-stats">
          {length_m != null && (
            <div>
              {s.closed ? '둘레' : '경로 길이'} <b>{distance(length_m)}</b>
            </div>
          )}
          {area_m2 != null && (
            <div>
              {s.closed ? '원선 면적' : '첫점 재도달 면적'}{' '}
              <b>{area_m2.toFixed(6)} ㎡</b>
            </div>
          )}
          {!!s.stroke_m && (
            <div>
              원문 폭 <b>{distance(s.stroke_m)}</b>
            </div>
          )}
          {!!record.ribbon && !s.stroke_m && (
            <div>
              원문 시작·끝 폭{' '}
              <b>{record.ribbon.ends_m.map(distance).join(' → ')}</b>
            </div>
          )}
          {label && (
            <>
              <div>
                정렬점 · {label.alignment} <b>{xy(label.point)}</b>
              </div>
              <div>
                기록 삽입점 <b>{xy(label.insert)}</b>
              </div>
            </>
          )}
        </div>
      )}
      {band && !!length_m && (
        <section className="annex-band">
          <b>녹지 경계까지 {band.threshold_m * 1000} mm 이내인 구간</b>
          <div>
            <strong>
              {band.length_m.toFixed(6)} m ·{' '}
              {((band.length_m / length_m) * 100).toFixed(2)}%
            </strong>
            <button
              type="button"
              aria-pressed={state.overlay}
              onClick={state.toggleOverlay}
            >
              {state.overlay ? '파란 점선 숨김' : '파란 점선으로 표시'}
            </button>
          </div>
          <small>
            각 거리 구간을 합친 길이입니다. 정확한 공유선과 구분합니다.
          </small>
        </section>
      )}
      {hatch && (
        <p>
          {hatch.pattern} ·{' '}
          {hatch.boundary === 'polyline' ? '폴리라인' : '독립 변'} 경계 ·
          {hatch.references.join(' / ') || '참조 없음'}{' '}
          {hatch.reciprocal ? '양방향 참조 확인' : '상호 참조 미확인'}. 대응
          외곽 면적에 더하지 않습니다.
        </p>
      )}
      {category === 'axis' && (
        <p>중심선 레이어 · 벽체의 두께와 용도는 미확인입니다.</p>
      )}
      {record.notes.map((t) => (
        <p key={t}>{t}</p>
      ))}
      {record.runs?.map((run) => (
        <div key={run.paths[0]} className="annex-run">
          <b>반복선 {run.paths.length}개</b> · 대표 길이{' '}
          {distance(run.length_m)} · 간격 중앙값 {distance(run.pitch_m)}
          <button
            type="button"
            onClick={() => {
              const item = index.get(record.drawing + '/' + run.paths[0])
              if (item) state.locate(item)
            }}
          >
            첫 선으로 이동
          </button>
        </div>
      ))}
      {record.frame && <Siblings active={active} state={state} />}
      <Relations state={state} related={links} />
      <details>
        <summary>판본 · 블록 배치 · 원문 정밀도</summary>
        <div>
          모형 공간 · {active.id} · {plan.edition}
        </div>
        {!origins?.length && (
          <div>
            이 판본에 원본 DWG 변환 이력이 연결되지 않았습니다. DXF 근거만
            표시합니다.
          </div>
        )}
        {origins?.map((o) => (
          <div key={o.conversion_id}>
            원본 {o.source_version_id} · SHA-256 {o.sha256}
            <br />
            변환 {o.conversion_id}
          </div>
        ))}
        {site.drawings
          .filter((d) => d.role === record.drawing)
          .map((d) => (
            <div key={d.source_version_id}>
              DXF {d.source_version_id} · {d.sha256}
            </div>
          ))}
        {frame?.chain.map((p, j) => (
          <div key={j}>
            {frame.names[j]} · {p.handle} → 정의 {p.definition_id}
            <br />
            기준점 {p.base.join(', ')} · 삽입 {p.insert.join(', ')}
            <br />
            회전 {p.rotation_deg}° · 축척 {p.scale.join(' / ')} · 법선{' '}
            {p.extrusion.join(' / ')}
          </div>
        ))}
        {label && (
          <div>
            표기 “{label.text}” · {label.style} · 문자 높이{' '}
            {distance(label.nominal_m)} · 표시 글꼴 근사, 범위{' '}
            {label.extent.length ? '정렬 기준' : '대체 글꼴 기준'}
          </div>
        )}
        {record.ribbon && (
          <div>
            원문 획의 폭 · 경로 길이는 중심선 기준입니다. 통행 폭이나 시설
            면적으로 집계하지 않습니다.
          </div>
        )}
        {s.issues.map((v) => (
          <div key={v}>{v}</div>
        ))}
        <div>
          장면 {site.scene_revision_id} · 검토 {site.review_context_id}
        </div>
        <div>
          원선 {s.edges.length}변 · 법선 {s.normal.join(' / ')} · 렌더링 보정은
          표시 전용
        </div>
        {s.edges.map((e, j) => (
          <div key={j}>
            {j + 1}. {xy(e.start)} → {xy(e.end)}
            {e.radius_m !== undefined
              ? ' · 반지름 ' + distance(e.radius_m)
              : ''}
          </div>
        ))}
      </details>
    </section>
  )
}

export function AnnexShortcuts({
  items,
  open,
}: {
  items: Item[]
  open: (v: Item) => void
}) {
  const entries = useMemo(() => {
    const first = new Map<string, Item>()
    for (const row of items) {
      const a = row.annex
      if (!a) continue
      if (
        a.category === 'detail' &&
        (!first.has('독립 블록') ||
          (a.length_m ?? 0) > (first.get('독립 블록')?.annex?.length_m ?? 0))
      )
        first.set('독립 블록', row)
      if (a.category === 'placed' && !first.has('진입부'))
        first.set('진입부', row)
      if (
        a.category === 'outline' ||
        a.category === 'hatch' ||
        a.category === 'label'
      ) {
        const title = a.title.split(' · ')[0].replace(/ 후보$/, '')
        if (!first.has(title) || a.category === 'outline') first.set(title, row)
      }
    }
    return [...first.entries()]
  }, [items])
  return !entries.length ? null : (
    <div className="annex-jump" aria-label="부대시설 바로 찾기">
      {entries.map(([title, item]) => (
        <button
          key={item.id}
          onClick={() => open(item)}
          type="button"
          data-annex-place={item.id}
        >
          {title}
        </button>
      ))}
    </div>
  )
}
