import { useMemo } from 'react'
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
  if (!related.length) return null
  return (
    <div className="annex-links" aria-label="같은 위치의 도면 근거">
      {related.map(({ item, relation, distance_m }) => (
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
            {distance(label.nominal_m)}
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
