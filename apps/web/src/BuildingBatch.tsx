import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { ZoneReview } from './ZoneReview'
import type { Candidate } from './sourceApi'
import { buildingReview, candidateReason } from './CadBuildingReview'
import type { XY } from './model'

export type Decision = 'building_close_gap' | 'building_hold_gap' | null

type Closure = {
  state: 'available' | 'requested' | 'blocked' | 'held'
  decision?: Decision
  start: XY
  end: XY
  before: XY[]
  ring: XY[] | null
  gap_native: number
  gap_m: number | null
  tolerance_m: number
  resolution_m?: number
  source_version_id: string
  mapping_profile_id: string
  calibration_version_id?: string | null
  handle: string
  reason: string | null
}

function closureOf(value: unknown) {
  const c = value as Closure | undefined
  return c && Array.isArray(c.before) && c.before.length >= 2 ? c : null
}

function distance(value: number) {
  return Number(value.toPrecision(7)).toString()
}

// Transform in double precision before drawing. Zooming the whole site SVG
// loses the endpoint difference at large site coordinates.
function Overlay({ review, detail }: { review: Closure; detail: boolean }) {
  const { start, end, before, ring } = review
  const range = detail ? [start, end] : before
  let x0 = Infinity,
    x1 = -Infinity,
    y0 = Infinity,
    y1 = -Infinity
  for (const [x, y] of range) {
    x0 = Math.min(x0, x)
    x1 = Math.max(x1, x)
    y0 = Math.min(y0, y)
    y1 = Math.max(y1, y)
  }
  const span = Math.max(x1 - x0, y1 - y0) || 1
  const scale = (detail ? 104 : 144) / span
  const xy = ([x, y]: XY) => [
    160 + (x - x0 - (x1 - x0) / 2) * scale,
    96 - (y - y0 - (y1 - y0) / 2) * scale,
  ]
  const [sx, sy] = xy(start),
    [ex, ey] = xy(end)
  const lines = (a: XY[]) => {
    if (!detail) return [a.map(xy)]
    // Only the two incident segments. Keep coordinates close to the
    // viewport even for gaps smaller than the renderer's float precision.
    return [
      [a[0], a[1]],
      [a.at(-1)!, a.at(-2)!],
    ].map(([p, q]) => {
      const [u, v] = xy(p),
        [x, y] = xy(q)
      const f = Math.min(1, 500 / Math.hypot(x - u, y - v))
      return [
        [u, v],
        [u + (x - u) * f, v + (y - v) * f],
      ]
    })
  }
  return (
    <figure>
      <figcaption>{detail ? '끝점 확대' : '원본과 복구안 중첩'}</figcaption>
      <svg
        viewBox="0 0 320 192"
        role="img"
        aria-label={
          detail ? '시작점과 끝점 간격' : '원본 외곽선과 병합 후 윤곽'
        }
      >
        {ring &&
          lines(ring).map((points, i) => (
            <polyline
              key={i}
              points={points.join(' ')}
              stroke="#087864"
              strokeWidth={3.8}
              fill={detail ? 'none' : '#d8ede3'}
            />
          ))}
        {lines(before).map((points, i) => (
          <polyline
            key={i}
            points={points.join(' ')}
            stroke="#af510a"
            strokeWidth={1.8}
            strokeDasharray="5 4"
            fill="none"
          />
        ))}
        {detail && (
          <line
            x1={ex}
            y1={ey}
            x2={sx}
            y2={sy}
            stroke="#253b4c"
            strokeDasharray="3 3"
          />
        )}
        <circle cx={ex} cy={ey} r={5} fill="#bc560e" stroke="white" />
        <circle cx={sx} cy={sy} r={4} fill="#006458" stroke="white" />
        {detail && (
          <>
            <text x={sx} y={sy - 11} textAnchor="middle">
              시작
            </text>
            <text x={ex} y={ey + 19} textAnchor="middle">
              끝
            </text>
          </>
        )}
      </svg>
    </figure>
  )
}

export function ArchivedClosure({ candidate }: { candidate: Candidate }) {
  const c = closureOf(buildingReview(candidate)?.closure)
  if (!c) return null
  return <GapReview review={c} disabled />
}

function GapReview({
  review: c,
  disabled,
  onChange,
}: {
  review: Closure
  disabled: boolean
  onChange?: (d: Decision) => void
}) {
  const [zoom, setZoom] = useState(false)
  return (
    <section
      className="gap-review"
      data-testid="gap-review"
      data-state={c.state}
    >
      <div className="source-toolbar">
        <h3>열린 외곽선 · 끝점 병합</h3>
        <button
          className="action"
          aria-pressed={zoom}
          onClick={() => setZoom(!zoom)}
        >
          {zoom ? '중첩과 함께 보기' : '문제 구간 확대'}
        </button>
      </div>
      <div className="gap-stats">
        <span>
          원본 간격 <b>{distance(c.gap_native)} 도면 단위</b>
        </span>
        <span>
          환산 간격{' '}
          <b>
            {c.gap_m === null ? '보정 필요' : distance(c.gap_m * 1000) + ' mm'}
          </b>
        </span>
        <span>
          허용 상한 <b>{distance(c.tolerance_m * 1000)} mm</b>
        </span>
      </div>
      <div className="gap-compare">
        {!zoom && <Overlay review={c} detail={false} />}
        <Overlay review={c} detail />
      </div>
      <p>
        <b className="gap-before">┄ 원본</b>　
        {c.ring && <b className="gap-after">━ 복구안</b>}　마지막 점을 시작점에
        맞춥니다. 원본은 보존됩니다.
      </p>
      <p>
        양쪽 인접 변 중 짧은 길이의 1%와 0.1 mm 중 작은 값까지 허용합니다. 좌표
        정밀도와 면 유효성을 서버에서 검사합니다.
      </p>
      {c.reason && <p role="alert">{candidateReason(c.reason)}</p>}
      {c.state === 'held' && (
        <p>검토 보류 · 현재 매핑에서 반입 대상에 포함되지 않습니다.</p>
      )}
      {c.state === 'requested' && (
        <p>
          복구 매핑 저장됨 ·{' '}
          {onChange
            ? '자료 기준을 활성화하고 이 동을 선택한 뒤 미리보기에서 승인하세요.'
            : '원본의 열린 선과 병합 후보를 비교합니다.'}
        </p>
      )}
      <details>
        <summary>검수 기록 · 원본 요소 {c.handle}</summary>
        <dl>
          <dt>원본 판본</dt>
          <dd>{c.source_version_id}</dd>
          <dt>검수 매핑</dt>
          <dd>{c.mapping_profile_id}</dd>
          <dt>보정 판본</dt>
          <dd>{c.calibration_version_id ?? '별도 보정 없음'}</dd>
          <dt>저장한 결정</dt>
          <dd>
            {c.decision === 'building_close_gap'
              ? '끝점 병합 요청'
              : c.decision === 'building_hold_gap'
                ? '보류'
                : '병합 요청 없음'}
          </dd>
          <dt>원본 좌표</dt>
          <dd>
            시작 {c.start.join(', ')} · 끝 {c.end.join(', ')}
          </dd>
          {c.resolution_m !== undefined && (
            <>
              <dt>수치 분해능</dt>
              <dd>
                {distance(c.resolution_m)} m · 도면 좌표의 부동소수점 간격
              </dd>
            </>
          )}
        </dl>
        <p>
          이전 결정은 같은 자료의 반입 작업 선택에서 판본별로 열 수 있습니다.
        </p>
      </details>
      {onChange && (
        <>
          <div className="source-controls">
            {c.state !== 'requested' && (
              <button
                className="action primary"
                disabled={
                  disabled || !c.ring || !!c.reason || c.state === 'blocked'
                }
                onClick={() => onChange('building_close_gap')}
              >
                복구 후보 생성
              </button>
            )}
            {c.state !== 'held' && (
              <button
                className="action"
                disabled={disabled}
                onClick={() => onChange('building_hold_gap')}
              >
                복구 보류
              </button>
            )}
            {c.decision && (
              <button
                className="action"
                disabled={disabled}
                onClick={() => onChange(null)}
              >
                복구 검토 취소
              </button>
            )}
          </div>
          <small>
            선택한 검수 결정을 새 매핑 판본에 저장하고 다시 반입합니다. 이미
            저장한 장면은 스튜디오의 되돌리기로 복원하세요.
          </small>
        </>
      )}
    </section>
  )
}

export function BuildingBatch({
  candidates,
  checked,
  selected,
  onSelect,
  onCheck,
  disabled,
  onDecision,
  onZones,
  url,
}: {
  candidates: Candidate[]
  checked: string[]
  selected?: Candidate
  onSelect: (id: string) => void
  onCheck: (ids: string[]) => void
  disabled: boolean
  onDecision: (candidate: Candidate, decision: Decision) => void
  onZones: (d: Domain['HeightZoneDecision']) => void
  url: (id: string) => string
}) {
  const rows = candidates
    .flatMap((c) => {
      const b = buildingReview(c)
      return b ? [{ c, b, gap: closureOf(b.closure) }] : []
    })
    .sort((a, b) =>
      (a.b.numbers[0] ?? '').localeCompare(b.b.numbers[0] ?? '', 'ko', {
        numeric: true,
      }),
    )
  if (!rows.length) return null
  const active = rows.find((r) => r.c.candidate_id === selected?.candidate_id)
  const enabled = rows.filter((r) => r.c.entity).map((r) => r.c.candidate_id)
  const selection = new Set(checked)
  const all = enabled.length > 0 && enabled.every((id) => selection.has(id))
  return (
    <section
      className="source-card building-batch"
      data-testid="building-batch"
    >
      <div className="source-toolbar">
        <h2>건물 일괄 검수</h2>
        <span>
          외곽 {rows.length} · 적용 가능 {enabled.length} · 검토 대기{' '}
          {rows.length - enabled.length}
        </span>
        <button
          className="action"
          disabled={disabled || !enabled.length}
          onClick={() =>
            onCheck(
              all
                ? checked.filter((id) => !enabled.includes(id))
                : [...new Set([...checked, ...enabled])],
            )
          }
        >
          {all ? '건물 선택 해제' : '적용 가능한 건물 선택'}
        </button>
      </div>
      <div className="batch-rows">
        {rows.map(({ c, b, gap }) => {
          const name =
            b.numbers.map((n) => n + '동').join(' / ') || c.feature!.key
          return (
            <div
              key={c.candidate_id}
              data-current={active?.c === c}
              data-eligible={!!c.entity}
            >
              <input
                type="checkbox"
                aria-label={name + ' 반입'}
                disabled={disabled || !c.entity}
                checked={selection.has(c.candidate_id)}
                onChange={() =>
                  onCheck(
                    selection.has(c.candidate_id)
                      ? checked.filter((id) => id !== c.candidate_id)
                      : [...checked, c.candidate_id],
                  )
                }
              />
              <button
                onClick={() => onSelect(c.candidate_id)}
                aria-pressed={active?.c === c}
              >
                <b>{name}</b>
                <span>
                  {b.floors.map((n) => n + '층').join(' · ') || '층수 미확인'}
                </span>
                <span>
                  {gap
                    ? {
                        available: '끝점 검토',
                        held: '복구 보류',
                        requested: '복구 후보',
                        blocked: '복구 불가',
                      }[gap.state]
                    : c.entity?.height_zones ? '구역별 가정' : b.proposal && !b.decision ? '구역 제안 검토' : c.entity
                      ? '검수 가능'
                      : c.warnings.map(candidateReason).join(' · ') ||
                        '검토 대기'}
                  {b.duplicates > 0 && ' · 중복점 ' + b.duplicates + '개'}
                </span>
              </button>
              <a
                target="_blank"
                rel="noreferrer"
                href={url(c.feature!.evidence_id)}
              >
                원문
              </a>
            </div>
          )
        })}
      </div>
      {active?.b.proposal && <ZoneReview key={active.c.candidate_id} proposal={active.b.proposal}
        decision={active.b.decision} url={url} disabled={disabled} save={onZones} />}
      {active?.gap && (
        <GapReview
          key={active.c.candidate_id}
          review={active.gap}
          disabled={disabled}
          onChange={(decision) => onDecision(active.c, decision)}
        />
      )}
      <p>
        동별 원문과 모든 층수 표기를 확인하세요. 여러 층수가 있는 면은 원본에
        남기고 단일 높이 반입을 보류합니다.
      </p>
    </section>
  )
}
