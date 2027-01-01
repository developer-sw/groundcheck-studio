import { useState, memo } from 'react'
import type { Domain } from '@groundcheck/contracts'
import type { Item, Landscape } from './siteModel'
import { siteLink } from './siteStreet'
import './street.css'

export function StreetJumps({
  items,
  open,
}: {
  items: Item[]
  open: (i: Item) => void
}) {
  const rows = items.filter((i) => i.street)
  if (!rows.length) return null
  return (
    <select
      aria-label="원선 시설 바로 찾기"
      className="site-layer street-jump"
      value=""
      onChange={(e) => {
        const row = rows.find((i) => i.id === e.target.value)
        if (row) open(row)
      }}
    >
      <option value="" disabled>
        앉음벽 · 파고라
      </option>
      {rows.map((row) => (
        <option key={row.id} value={row.id}>
          {row.label} · {row.path}
        </option>
      ))}
    </select>
  )
}
function Origin({
  state,
  role,
}: {
  state: Landscape
  role: 'base' | 'green' | 'facility'
}) {
  const drawing = state.site.drawings.find((f) => f.role === role)
  if (!drawing) return null
  return (
    <span className="street-origin" title={drawing.sha256}>
      {drawing.name} · {drawing.sha256.slice(0, 12)}
    </span>
  )
}
const angle = (n: number) => ((n * 180) / Math.PI).toFixed(5) + '°'

export function StreetPanel({ state }: { state: Landscape }) {
  const x = state.active?.street
  if (!x) return null
  const { feature: f, sources, runs } = x
  const lead = f.annotation
  const selected = state.streetTrace
  const part = x.part !== undefined ? f.parts[x.part] : undefined
  const others = state.items.filter((i) => i.street?.feature === f)
  const area = (part ?? f).area_m2
  const b = f.green.filter((t) => x.part === undefined || t.part === x.part)
  return (
    <section
      className="street-panel"
      data-testid="street-info"
      data-site-id={state.active?.id}
    >
      <div className="street-key">
        <div>
          <strong>{area.toFixed(6)} ㎡</strong>　{part ? '선택 칸' : '전체'}{' '}
          평면
        </div>
        <span>도면 폭 {f.width_m.toFixed(4)} m</span>
        <span>높이 미확인</span>
      </div>
      <p>
        시설 인출선 {lead.leader} → {lead.text} {lead.label}
        {lead.note && (
          <>
            {' '}
            · {lead.note_text} {lead.note}
          </>
        )}
        . 기준도와 대조한 평면입니다.{' '}
        {f.kind === 'seat_wall'
          ? '시공 연장은 미확인입니다.'
          : '기둥과 지붕 높이, 좌석 수는 미확인입니다.'}{' '}
        입체 보기의 지면 분리는 표시용입니다.
      </p>
      {f.center && (
        <>
          <div className="site-actions">
            {others.map((i) => (
              <button
                type="button"
                key={i.id}
                data-bay={i.path}
                aria-pressed={state.active === i}
                onClick={() => state.pick(i)}
              >
                {i.street?.part === undefined
                  ? '연속 전체'
                  : i.street.part +
                    1 +
                    '칸' +
                    (i.street.part === f.tip_part ? ' · 인출점' : '')}
              </button>
            ))}
          </div>
          <p>
            공통 중심 {f.center.map((c) => c.toFixed(6)).join(' / ')} m · 반경{' '}
            {f.inner_radius_m?.toFixed(6)} → {f.outer_radius_m?.toFixed(6)} m
          </p>
          <p>
            +X에서 반시계 방향　
            {f.parts.map((q, i) => (
              <span
                className="street-turn"
                data-selected={x.part === i}
                key={i}
              >
                {i + 1}칸 {q.angles_rad?.map(angle).join(' → ')} ·{' '}
                {q.area_m2.toFixed(6)} ㎡
              </span>
            ))}
          </p>
        </>
      )}
      <div className="site-actions">
        <button
          type="button"
          onClick={() => state.inspectStreet?.(undefined, 'used')}
        >
          사용 구간 모두
        </button>
        <button
          type="button"
          onClick={() => state.inspectStreet?.(selected, 'source')}
        >
          원선 전체 맞춤
        </button>
        <button
          type="button"
          aria-pressed={state.overlay}
          onClick={state.toggleOverlay}
        >
          원선 겹치기
        </button>
        {selected && (
          <button
            type="button"
            onClick={() => state.inspectStreet?.(selected, 'used')}
          >
            이 구간 확대
          </button>
        )}
      </div>
      <p className="street-caption">
        <b>주황 실선</b> 사용 구간　<em>파랑 점선</em> 배경 원선 ·{' '}
        <Origin state={state} role="base" />
      </p>
      <div className="street-list">
        {sources.map((source) => {
          const h = source.source.handle
          const list = runs.filter((r) => r.handle === h)
          const alias = !list.length
          const spans = alias
            ? f.coincident.filter((r) => r.handle === h)
            : list
          const end = source.unused_end_bulge
          return (
            <button
              type="button"
              key={h}
              data-source={h}
              aria-pressed={selected === source}
              onClick={() =>
                state.inspectStreet?.(selected === source ? undefined : source)
              }
            >
              <strong>{h}</strong>{' '}
              {alias
                ? '겹친 원호 · 별도 합산 안 함'
                : source.remainder.length
                  ? '일부 사용'
                  : '전체 사용'}
              <span>
                {source.source.layer} · {source.source.closed ? '닫힘' : '열림'}
              </span>
              {selected === source && (
                <>
                  {spans.map((r, k) => {
                    const edge = source.source.edges[r.edge]
                    const length =
                      edge.center && edge.sweep_rad !== undefined
                        ? Math.hypot(
                            edge.start[0] - edge.center[0],
                            edge.start[1] - edge.center[1],
                          ) * Math.abs(edge.sweep_rad)
                        : Math.hypot(
                            edge.end[0] - edge.start[0],
                            edge.end[1] - edge.start[1],
                          )
                    return (
                      <span key={k}>
                        {r.edge + 1}번 {edge.center ? '원호' : '선'} · t{' '}
                        {r.t0.toFixed(6)} → {r.t1.toFixed(6)} ·{' '}
                        {(length * Math.abs(r.t1 - r.t0)).toFixed(6)} m
                      </span>
                    )
                  })}
                  {!!end && (
                    <span>
                      마지막 bulge {end.toFixed(6)} · 열린 끝이므로 제외
                    </span>
                  )}
                </>
              )}
            </button>
          )
        })}
      </div>
      {b.length > 0 && (
        <p>
          <Origin state={state} role="green" /> · 일치 꼭짓점 {b.length}개. 관련
          해치는 독립 근거로 세지 않습니다.
          {[...new Set(b.map((g) => g.path))].map((path) => {
            const item = state.items.find((i) => i.id === 'green/' + path)
            const shared = b.filter((g) => g.path === path)
            return (
              <span className="street-turn" key={path}>
                {item ? (
                  <button type="button" onClick={() => state.pick(item)}>
                    {path}
                  </button>
                ) : (
                  path
                )}{' '}
                정점 {shared.map((g) => g.vertex + 1).join(', ')} · 해치{' '}
                {[...new Set(shared.flatMap((g) => g.hatches))].join(', ') ||
                  '없음'}
              </span>
            )
          })}
        </p>
      )}
    </section>
  )
}
import { PaperLegend } from './SurfaceEvidence'
type Row = Domain['StreetRow']
type Ref = Domain['StreetLink']
function SymbolPreview({ symbol }: { symbol: Domain['StreetLegend'] }) {
  const pts = symbol.strokes.flatMap((s) => s.path)
  if (!pts.length) return <span>{symbol.placement.handle}</span>
  const xs = pts.map((p) => p[0]),
    ys = pts.map((p) => -p[1])
  const w = Math.max(...xs) - Math.min(...xs),
    h = Math.max(...ys) - Math.min(...ys),
    pad = Math.max(w, h, 0.1) / 16
  return (
    <span className="street-legend">
      <svg
        role="img"
        aria-label={symbol.name}
        viewBox={[
          Math.min(...xs) - pad,
          Math.min(...ys) - pad,
          w + 2 * pad,
          h + 2 * pad,
        ].join(' ')}
      >
        <path
          fill="none"
          stroke="currentColor"
          strokeWidth={pad * 0.23}
          d={symbol.strokes
            .map((s) =>
              s.path
                .map(([x, y], i) => (i ? 'L' : 'M') + x + ' ' + -y)
                .join(' '),
            )
            .join(' ')}
        />
      </svg>
      <span>{symbol.placement.handle}</span>
    </span>
  )
}
const Preview = memo(SymbolPreview)
const relation: Record<Ref['method'], string> = {
  caption: '유형 표기',
  pointer: '인출점',
  family: '같은 계열',
  legend_name: '기호명 대응',
  adjacent_note: '하부 주석',
}
function Link({ reference: r, state }: { reference: Ref; state: Landscape }) {
  const item = state.items.find((x) => x.id === siteLink(r))
  const caption = r.local
  return (
    <button
      type="button"
      data-reference={siteLink(r)}
      disabled={!item}
      onClick={() => item && state.locate(item)}
    >
      {r.path} · {relation[r.method]}
      {r.inside_detail ? ' · 상세 안' : ''}
      {caption && (
        <span>
          {caption.text} {caption.handle} · 삽입점에서{' '}
          {caption.distance_m.toFixed(3)} m
        </span>
      )}
      {r.arrow && (
        <span>
          {r.arrow.leader} → {r.arrow.label} {r.arrow.note_text} {r.arrow.note}
        </span>
      )}
    </button>
  )
}
function LineItem({ state, row }: { state: Landscape; row: Row }) {
  const matches = [...row.facilities, ...row.contexts]
  const key = state.active?.street?.feature.path
  const relevant = matches.some(
    (r) => siteLink(r) === (key ? 'facility/' + key : state.active?.id),
  )
  return (
    <div
      className="street-order"
      data-row={row.name.handle}
      data-related={relevant}
    >
      <div>
        <span>{row.order}</span>
        {row.symbol && <span>{row.symbol.text}</span>}
        <PaperLegend state={state} cell={row.name.handle} />
        {row.legends.map((s) => (
          <Preview symbol={s} key={s.placement.handle} />
        ))}
        <strong>{row.name.text}</strong>{' '}
        <b>
          {row.quantity ?? '미확인 ·'} {row.unit?.text}
        </b>
        <span>{row.note?.text}</span>
      </div>
      <p>{row.reason}</p>
      <details>
        <summary>
          표 원문 · 대응 {row.facilities.length}곳{' '}
          {row.contexts.length > 0 &&
            ' · 관련 주석 ' + row.contexts.length + '건'}
        </summary>
        <p>
          {[row.symbol, row.name, row.spec, row.unit, row.count, row.note].map(
            (c, i) =>
              c && (
                <span key={i}>
                  {['기호', '시설명', '규격', '단위', '수량', '비고'][i]}{' '}
                  {c.text} ({c.handle}){'　'}
                </span>
              ),
          )}
        </p>
        {row.legends.map((c) => (
          <p key={c.placement.handle}>
            기호 {c.name} ({c.placement.handle}) · 종이 공간
          </p>
        ))}
        {row.references.length > 0 && (
          <p>같은 이름의 모형 문자　{row.references.join(' · ')}</p>
        )}
        <div className="street-list">
          {matches.map((r, index) => (
            <Link key={index} reference={r} state={state} />
          ))}
        </div>
      </details>
    </div>
  )
}

export function StreetLedger({ state }: { state: Landscape }) {
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set())
  const plan = state.site.layers.annex?.street
  if (!plan) return null
  return (
    <>
      {plan.books.map((book) => (
        <details
          className="street-ledger"
          key={book.headers[0].handle}
          data-testid="street-book"
          onToggle={(e) => {
            const el = e.currentTarget
            if (el !== e.target) return
            const next = new Set(expanded)
            if (el.open) next.add(book.headers[0].handle)
            else next.delete(book.headers[0].handle)
            setExpanded(next)
          }}
        >
          <summary>
            {book.title?.text ?? '시설 수량표'} · 모형 대조 {book.rows.length}행
          </summary>
          <p>
            <Origin state={state} role="facility" /> · {book.layout}{' '}
            {book.title?.handle} ·{' '}
            {book.headers
              .map((h) => h.text.trim() + ' ' + h.handle)
              .join(' / ')}
          </p>
          <p>
            표의 위치 수·세트 수와 모형의 배치를 구분합니다. 상세 안팎은 기호
            중심 기준입니다. 대응 버튼으로 해당 배치를 두 보기에서 찾을 수
            있습니다.
          </p>
          <div className="street-rows">
            {expanded.has(book.headers[0].handle) &&
              book.rows.map((row) => (
                <LineItem key={row.name.handle} state={state} row={row} />
              ))}
          </div>
        </details>
      ))}
      {plan.warnings.length > 0 && (
        <details>
          <summary>시설 판독 검토 대기 {plan.warnings.length}건</summary>
          {plan.warnings.map((q, i) => (
            <p key={i}>{q}</p>
          ))}
        </details>
      )}
    </>
  )
}
