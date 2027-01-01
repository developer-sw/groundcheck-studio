import { useMemo } from 'react'
import './sunTimeline.css'

type Row = { key: string; label: string; states: string[] }
const start = 8 * 60
const duration = 10 * 60
const labels = {
  clear: '직사 가능',
  blocked: '건물 차폐',
  night: '고도 ≤ 0°',
  unknown: '자료 부족',
}
type State = keyof typeof labels
const kinds = Object.keys(labels) as State[]
const clock = (minute: number) =>
  [Math.floor(minute / 60), minute % 60]
    .map((n) => String(n).padStart(2, '0'))
    .join(':')

function state(value: string | undefined): State {
  if (!value || value === 'unknown') return 'unknown'
  if (value === 'clear' || value === 'night') return value
  return 'blocked'
}

function spans<T>(values: T[]) {
  const runs: { value: T; first: number; length: number }[] = []
  values.forEach((value, i) => {
    const prev = runs.at(-1)
    if (prev && prev.value === value) prev.length++
    else runs.push({ value, first: start + i, length: 1 })
  })
  return runs
}

function summarize(rows: Row[]) {
  const series = rows.map((row) => {
    const values = Array.from({ length: duration }, (_, i) =>
      state(row.states[i]),
    )
    const runs = spans(values)
    const totals = { clear: 0, blocked: 0, night: 0, unknown: 0 }
    for (const run of runs) totals[run.value] += run.length
    return { ...row, runs, totals, values }
  })
  // Preserve the direction of the contrast. Changing only the first blocker
  // never counts as a difference in direct access to the solar centre.
  const differences =
    series.length < 2
      ? []
      : spans(
          series[0].values.map((a, i) => {
            const b = series[1].values[i]
            if (a === 'clear' && b === 'blocked') return 0
            if (a === 'blocked' && b === 'clear') return 1
            return null
          }),
        ).filter((s) => s.value !== null)
  return { series, differences }
}

export function SunTimeline({
  rows,
  minute,
  onMinute,
}: {
  rows: Row[]
  minute: number
  onMinute: (m: number) => void
}) {
  const { series, differences } = useMemo(() => summarize(rows), [rows])
  if (!series.length) return null
  const total = differences.reduce((sum, s) => sum + s.length, 0)
  return (
    <section
      className="solar-time"
      aria-label="지점별 직사광 시간표"
      data-testid="sun-timeline"
      data-different-minutes={total}
    >
      <div className="solar-time-grid solar-time-head">
        <strong>직사광 · {clock(minute)}:30</strong>
        <div className="solar-time-scale">
          {[8, 10, 12, 14, 16, 18].map((h) => (
            <span key={h}>{clock(h * 60)}</span>
          ))}
        </div>
        {kinds.map((k) => (
          <span key={k} className="solar-time-column">
            <i data-sun-state={k} />
            {labels[k]}
          </span>
        ))}
      </div>
      {series.map(({ key, label, runs, totals, values }) => {
        const now = labels[values[minute - start]]
        return (
          <div key={key} className="solar-time-grid solar-time-series">
            <strong title={label}>{label}</strong>
            <div className="solar-time-track">
              {runs.map((r) => (
                <i
                  key={r.first}
                  data-sun-state={r.value}
                  style={{ flex: r.length }}
                />
              ))}
              <span
                className="solar-time-cursor"
                style={{
                  left: ((minute - start + 0.5) / duration) * 100 + '%',
                }}
              />
              <input
                aria-label={label + ' 시각 이동'}
                type="range"
                min={start}
                max={start + duration - 1}
                step={1}
                value={minute}
                aria-valuetext={clock(minute) + ':30 ' + now}
                onChange={(e) => onMinute(e.currentTarget.valueAsNumber)}
              />
            </div>
            {kinds.map((k) => (
              <span
                key={k}
                className="solar-time-count"
                data-current={now === labels[k]}
              >
                <span>{labels[k]} </span>
                {totals[k]}분
              </span>
            ))}
          </div>
        )
      })}
      {series.length > 1 && (
        <div className="solar-time-differences">
          <strong>판정 차이 {total}분</strong>
          {differences.map(({ first, length, value }) => {
            const name = series[value!].label
            return (
              <button
                key={first}
                type="button"
                data-minute={first}
                onClick={() => onMinute(first)}
                aria-pressed={minute >= first && minute < first + length}
                title={name + '에서만 직사 가능 · 첫 분으로 이동'}
              >
                {clock(first)}–{clock(first + length)} · {length}분
              </button>
            )
          })}
          <span>
            {series.length > 2 ? '첫 두 지점 · ' : ''}직사 가능과 차폐만 비교 ·
            1분 중점
          </span>
        </div>
      )}
    </section>
  )
}
