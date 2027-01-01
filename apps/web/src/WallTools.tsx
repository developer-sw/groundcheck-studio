import { axes, formatXY, metres, mm, names, pathName } from './buildingLines'
import {
  faces,
  ink,
  localPoint,
  seamRefs,
  type Face,
  type Building,
  type Panel,
} from './wallCatalog'
import type { WallStudy } from './wallStudy'
import type { XY } from './model'
import './wallStudy.css'

type Props = { w: WallStudy }
type Link = Extract<Panel, { kind: 'wall' }>
type Gap = Extract<Panel, { kind: 'seam' }>
const places = (p: XY, b: Building) => formatXY(localPoint(p, b))
const xy = (p: XY) => 'ΔX ' + mm(p[0]) + ' · ΔY ' + mm(p[1])
const toward = { plan: '평면에서', model: '입체에서', guide: '목록에서' }
const display = {
  withheld: '표기 규칙으로 생략',
  held: '지지 폭·층고 검토 대기',
  assumed: '가정 외관',
}

function Locations({ w, b }: { w: WallStudy; b: Building }) {
  const issues = b.panels.filter((p) => p.kind === 'seam' || p.corner)
  const drawing = b.drawing.wall_review
  return (
    <>
      <div className="cv-segment wall-sides">
        {(Object.keys(faces) as Face[]).map((side) => (
          <button
            type="button"
            key={side}
            data-face={side}
            aria-pressed={w.study?.view === side}
            onClick={() => w.fit(b, side)}
          >
            {faces[side]}
          </button>
        ))}
      </div>
      {issues.length > 0 && (
        <select
          aria-label="단차와 꺾임 확대"
          data-testid="wall-issues"
          value=""
          onChange={(e) => {
            const p = issues.find((x) => x.id === e.target.value)
            if (p) w.inspect(p)
          }}
        >
          <option value="">단차·꺾임 {issues.length}곳</option>
          {issues.map((p) => (
            <option key={p.id} value={p.id}>
              {p.kind === 'seam'
                ? p.label
                : '꺾임 ' +
                  p.path.handle +
                  ' · ' +
                  p.corner?.indices.join('→') +
                  ' / ' +
                  mm(Math.max(...p.part.offsets_m.map(Math.abs)))}
            </option>
          ))}
        </select>
      )}
      <span className="wall-aux">
        {drawing?.outline
          ? drawing.outline.closed
            ? '원도 폐합'
            : '원도 열린 선 · 승인 외곽 별도'
          : '원본 정점 보류'}
      </span>
    </>
  )
}

function LevelBar({ p, w }: { p: Link; w: WallStudy }) {
  const count = p.part.floors
  return (
    <div className="wall-level">
      <button
        type="button"
        onClick={() => w.jump(1)}
        disabled={w.floor === 1}
        aria-label="최하층"
      >
        1층
      </button>
      <button
        type="button"
        onClick={() => w.jump(w.floor - 1)}
        disabled={w.floor === 1}
        aria-label="한 층 아래"
      >
        −
      </button>
      <input
        aria-label="외벽 층"
        type="range"
        min={1}
        max={count}
        value={w.floor}
        onChange={(e) => w.jump(+e.target.value)}
      />
      <button
        type="button"
        onClick={() => w.jump(w.floor + 1)}
        disabled={w.floor === count}
        aria-label="한 층 위"
      >
        ＋
      </button>
      <button
        type="button"
        onClick={() => w.jump(count)}
        disabled={w.floor === count}
        aria-label="최상층"
      >
        {count}층
      </button>
    </div>
  )
}

export function WallTools({ w, desk }: { w: WallStudy; desk: () => void }) {
  const { study: s, hit: p, building: b } = w
  if (!s) return null
  const tiny = p?.kind === 'seam' && p.span.end_m - p.span.start_m < 0.15
  return (
    <section
      className="cv-tools inspecting wall-tools"
      data-testid="wall-tools"
      {...w.data}
      data-count={w.panels.length}
      data-from={s.from}
      data-index={s.index}
      data-hits={s.hits.length}
      data-picks={s.clicks}
      data-solo={w.solo}
      data-display={w.level?.display}
    >
      <div className="cv-row">
        <strong className="cv-title">외벽 근거</strong>
        <button type="button" className="cv-back" onClick={w.back}>
          원래 시점 복귀
        </button>
        {w.loading ? (
          <span role="status">저장 판본과 도면을 대조하고 있습니다…</span>
        ) : w.error ? (
          <>
            <span role="alert">{w.error.message}</span>
            <button onClick={() => w.retry()}>다시 읽기</button>
          </>
        ) : !w.panels.length ? (
          <span>
            이 판본에는 외벽에 대응하는 원선이 없습니다. 외곽과 층고를 먼저
            확인하세요.
          </span>
        ) : (
          <>
            <select
              aria-label="외벽 검토 동"
              value={b?.entity.entity_id ?? ''}
              onChange={(e) =>
                w.fit(
                  w.buildings.find(
                    (v) => v.entity.entity_id === e.target.value,
                  ),
                )
              }
            >
              <option value="">전체 단지</option>
              {w.buildings.map((v) => (
                <option value={v.entity.entity_id} key={v.entity.entity_id}>
                  {v.entity.label}
                </option>
              ))}
            </select>
            {b && <Locations w={w} b={b} />}
            {b && (
              <button type="button" onClick={() => w.fit()}>
                단지 보기
              </button>
            )}
            <button
              type="button"
              aria-pressed={s.bare}
              onClick={() => w.update({ bare: !s.bare })}
            >
              마감 가림 해제
            </button>
            <button
              type="button"
              aria-pressed={s.returns}
              onClick={() =>
                w.update({
                  returns: !s.returns,
                  hits: [],
                  index: 0,
                  from: undefined,
                })
              }
            >
              내부선 대응
            </button>
          </>
        )}
      </div>
      {!!w.panels.length && (
        <div className="cv-row wall-status">
          {!p && (
            <>
              <span>
                평면의 선이나 입체의 벽을 눌러 보세요. 가려진 면은 동과 시점을
                선택하세요.
              </span>
              {(['front', 'opposite', 'side'] as const).map((n) => (
                <span key={n} className="wall-key" style={{ color: ink[n] }}>
                  {names[n]}
                </span>
              ))}
              <span className="wall-key" style={{ color: ink.gap }}>
                단차 근거 공백
              </span>
            </>
          )}
          {p && (
            <>
              <span
                className="wall-target"
                data-testid="wall-selected"
                aria-live="polite"
              >
                {b?.entity.label} · {p.label}{' '}
                {w.floor ? ' · ' + w.floor + '층' : ''}
              </span>
              <span>{s.from && toward[s.from]} 선택</span>
              {s.hits.length > 1 && (
                <button type="button" data-testid="wall-next" onClick={w.next}>
                  겹친 구간 {s.index + 1}/{s.hits.length} ›
                </button>
              )}
              {p.kind === 'wall' && <LevelBar p={p} w={w} />}
              <button
                type="button"
                onClick={() => w.zoom(p, tiny)}
                data-testid="wall-zoom"
              >
                {p.kind === 'seam' ? '구간 확대' : '층 맞춤'}
              </button>
              {p.kind === 'seam' && (
                <button
                  type="button"
                  data-testid="wall-location-context"
                  onClick={() => w.around(p)}
                >
                  단차 전체 보기
                </button>
              )}
              {p.kind === 'wall' && p.corner && (
                <button type="button" onClick={() => w.zoom(p, true)}>
                  꺾임 확대
                </button>
              )}
              <button type="button" onClick={desk} data-testid="wall-desk">
                한 동 검토 · 단면
              </button>
            </>
          )}
        </div>
      )}
    </section>
  )
}
function ReturnEvidence({ p, b, w }: { p: Link; b: Building; w: WallStudy }) {
  const c = p.corner,
    raw = b.drawing.wall_review?.outline?.points
  if (!c || !raw) return null
  return (
    <div className="wall-return">
      <div>
        <b>
          외곽 {b.drawing.source?.outline_handle} · {c.indices.join(' → ')} ↔{' '}
          {p.path.handle} · {c.edge} →{' '}
          {p.path.closed ? (c.edge + 1) % p.path.edges.length : c.edge + 1}
        </b>
        <span>
          {w.lens?.plan && (
            <>평면은 정점, 입체는 해당 층의 꺾임을 보여 줍니다. </>
          )}
          0부터 센 원시 정점 · 중복점 포함 · 자주색 점선은 원선, 짙은 선은 원래
          외곽
        </span>
      </div>
      {c.indices.map((id, i) => (
        <div key={id}>
          <b>외곽 {id} ↔ 원선 끝점</b>
          <span>{xy(c.delta_m[i])}</span>
          <button
            type="button"
            onClick={() => {
              const [cx, cy] = raw[id],
                size = Math.max(0.006, Math.hypot(...c.delta_m[i]) * 5)
              w.vertex(p, [cx, cy], size)
            }}
          >
            정점 {id} 평면 확대
          </button>
        </div>
      ))}
      {c.fronts.map((f, i) => (
        <div key={i}>
          <b>
            외곽 {c.indices[f.at]} ↔ 앞면 끝 {b.byId.get(f.path_id)?.handle}
          </b>
          <span>{xy(f.delta_m)}</span>
          <span>마감은 투영된 지지면에서 끝납니다.</span>
        </div>
      ))}
    </div>
  )
}
function WallEvidence({ p, b, w }: { p: Link; b: Building; w: WallStudy }) {
  const { stack, part, path } = p
  const edge = path.edges[part.edge]
  const rel = stack?.label_fraction
  const bottom = part.base_m + (w.floor - 1) * part.storey_m
  const omitted = stack?.levels.filter((t) => t.display === 'withheld').length
  const note = b.drawing.floor_labels.find(
    (t) => t.handle === stack?.label_handle,
  )
  return (
    <>
      <div className="wall-cards">
        <div>
          <b>
            원문 · {pathName(path)} / 변 {part.edge}
          </b>
          <span>
            {path.layer} · {path.kind} · {path.closed ? '폐합' : '열림'}
          </span>
          <span>
            ({places(edge.points[0], b)}) → ({places(edge.points.at(-1)!, b)})
          </span>
          <span>
            원선과 벽의 법선 간격 {part.offsets_m.map(mm).join(' / ')}
          </span>
        </div>
        <div>
          <b>
            승인 외벽 {part.wall_index} · {metres(part.length_m)} · 바깥{' '}
            {axes(part.normal)}
          </b>
          <span>
            ({places(part.wall[0], b)}) → ({places(part.wall[1], b)})
          </span>
          <span>
            지지 높이 {metres(p.low)} ~ {metres(p.high)} · {part.floors}층 구역
          </span>
          <span>
            선택 {w.floor}층 · {metres(bottom)} ~{' '}
            {metres(bottom + part.storey_m)}
          </span>
        </div>
        <div>
          <b>
            {note ? (
              <>
                층수 문자 {note.handle} · {note.floors}F
              </>
            ) : (
              '해당 띠의 층수 문자 미배정'
            )}
          </b>
          {note && (
            <span>
              ({places(note.point, b)}) · {stack?.label_axis}축{' '}
              {rel == null
                ? '판독 보류'
                : rel >= 0 && rel <= 1
                  ? '투영 범위 안'
                  : '범위 밖 · 배치 순서로 연결'}
            </span>
          )}
          {w.level ? (
            <span>
              {display[w.level.display]} ·{' '}
              {stack?.hand === 1 ? '정방향' : '좌우 반전'}{' '}
              {omitted ? ' · 하부 ' + omitted + '층 생략' : ''}
            </span>
          ) : (
            <span>이 구간에는 연결된 외관 예시가 없습니다.</span>
          )}
          {w.study?.bare && <span>검토 중 마감 가림 해제</span>}
        </div>
      </div>
      <ReturnEvidence p={p} b={b} w={w} />
      <div className="wall-note">
        XY는 원도 외곽 최소점 기준 m · 기준면 {metres(part.base_m)}와 층고{' '}
        {metres(part.storey_m)}는 검토 판본 값입니다. 평면 원선은 창호 수나 실제
        수직 범위를 입증하지 않습니다.
      </div>
      <details>
        <summary>층 ID · 구역 · 투영 범위와 판독 기록</summary>
        <p>
          경로 {path.id} · 투영{' '}
          {part.source.map((pt) => places(pt, b)).join(' → ')}
        </p>
        <p>
          높이 구역 {part.zone_id ?? '단일 높이'} · {stack?.piece_id} ·{' '}
          {stack?.band_id} · {w.level?.id}
        </p>
        {path.warnings.map((v, i) => (
          <p key={i}>{v}</p>
        ))}
      </details>
    </>
  )
}

function StepEvidence({ p, b, w }: { p: Gap; b: Building; w: WallStudy }) {
  const { seam } = p,
    refs = seamRefs(p)
  const t = b.drawing.wall_review!.thresholds
  return (
    <>
      <div className="cv-row">
        <strong>{p.label}</strong>
        {w.study?.focus === 'micro' && (
          <span>부분 확대 · 선택 구간만 주황색으로 표시</span>
        )}
        <span>
          ({places(p.wall[0], b)}) → ({places(p.wall[1], b)}) m · 외곽 최소점
          기준
        </span>
        <span>
          단차면 {metres(p.low)} ~ {metres(p.high)}
        </span>
      </div>
      <div className="cv-row wall-parts">
        {b.panels.map(
          (v) =>
            v.kind === 'seam' &&
            v.seam === seam && (
              <button
                type="button"
                key={v.id}
                onClick={() => w.inspect(v)}
                style={{ borderBottomColor: v.tone }}
                aria-pressed={p === v}
              >
                {v.label}
              </button>
            ),
        )}
      </div>
      <div>
        {refs.length
          ? refs.map((v, i) => (
              <span key={i} className="wall-ref">
                {pathName(b.byId.get(v.path_id)!)} · 변 {v.edge} ·{' '}
                {mm(v.offset_m)}
              </span>
            ))
          : '같은 배치에서 기준에 드는 유한 원선이 없습니다. 채택한 연장 구간은 그대로 유지합니다.'}
      </div>
      <div className="wall-note">
        원선 양 끝의 수직 이격 {mm(t.direct_m)} 이내 직접 대응 · {mm(t.near_m)}{' '}
        이내 근접 · 방향 차 {t.angle_deg}° 이내 · 평면 투영 길이 기준
      </div>
    </>
  )
}

// The overview uses the saved polygon, including holes. The ring marks a
// location and stays legible even for sub-pixel spans. It is not a buffer.
function Locator({ b, p }: { b: Building; p: Panel }) {
  const k = Math.min(
    138 / Math.max(b.width, 0.001),
    66 / Math.max(b.depth, 0.001),
  )
  const project = ([x, y]: XY): XY => [
    84 + (x - b.center[0]) * k,
    40 - (y - b.center[1]) * k,
  ]
  const line = (pts: XY[]) => pts.map((pt) => project(pt).join(',')).join(' ')
  const [[x1, y1], [x2, y2]] = p.wall.map(project)
  return (
    <figure
      data-testid="wall-location"
      data-wall-id={p.id}
      className="wall-locator"
    >
      <svg
        viewBox="0 0 168 80"
        role="img"
        aria-label={b.entity.label + ' 승인 외곽에서 본 선택 위치'}
      >
        <path
          d={b.rings.map((r) => 'M' + line(r) + 'Z').join(' ')}
          fill="#d9e9e5"
          stroke="#4c716e"
          strokeWidth="1.3"
          fillRule="evenodd"
        />
        {b.drawing.wall_review?.seams.map((s) => (
          <polyline
            key={s.boundary_id}
            points={line(s.wall)}
            stroke="#45655e"
            strokeDasharray="3 2"
            fill="none"
          />
        ))}
        <path
          d={'M' + line(p.wall)}
          fill="none"
          stroke="#dd5314"
          strokeWidth="3"
        />
        <circle
          cx={(x1 + x2) / 2}
          cy={(y1 + y2) / 2}
          r="5"
          stroke="white"
          fill="none"
          strokeWidth="4"
        />
        <circle
          cx={(x1 + x2) / 2}
          cy={(y1 + y2) / 2}
          r="5"
          stroke="#ab400d"
          fill="none"
          strokeWidth="2"
        />
      </svg>
      <figcaption>{b.entity.label} · 위치 표시 · 위쪽 +Y</figcaption>
    </figure>
  )
}

export function WallProof({ w }: Props) {
  const { hit, building: b } = w
  if (!hit || !b) return null
  const source = b.drawing.source
  return (
    <aside className="cv-proof wall-proof" data-testid="wall-proof" {...w.data}>
      <div className="wall-readout">
        {(hit.kind === 'seam' || hit.corner) && <Locator b={b} p={hit} />}
        <div>
          {hit.kind === 'wall' ? (
            <WallEvidence p={hit} b={b} w={w} />
          ) : (
            <StepEvidence p={hit} b={b} w={w} />
          )}
        </div>
      </div>
      <details>
        <summary>
          원본과 판본 · {source?.insert_path.join(' / ')} →{' '}
          {source?.definition_id} · {b.entity.label}
        </summary>
        <p>
          {b.drawing.wall_review?.edition} · {b.entity.entity_id} ·{' '}
          {b.drawing.version_id}
        </p>
        <p>
          외곽 {source?.outline_handle} · DXF {source?.source_version_id} ·{' '}
          {source?.source_sha256}
        </p>
        {source?.originals.map((o) => (
          <p key={o.source_version_id}>
            변환 전 원본 {o.source_version_id} · {o.sha256}
          </p>
        ))}
        <p>
          보정 {source?.calibration_id ?? '도면 단위'} · {source?.anchor_id}
        </p>
      </details>
    </aside>
  )
}
