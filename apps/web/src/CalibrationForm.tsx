import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import type { XY } from './model'
import type { Result } from './sourceApi'
import { GeometryPreview } from './CalibrationPreview'

type Pair = Domain['CalibrationPoint']
function similarity(points: Pair[], sign: number) {
  const [p, q] = points
  const sx = q.source[0] - p.source[0],
    sy = sign * (q.source[1] - p.source[1])
  const tx = q.target[0] - p.target[0],
    ty = q.target[1] - p.target[1]
  const norm = sx * sx + sy * sy
  if (!norm || !(tx * tx + ty * ty)) return null
  const a = (tx * sx + ty * sy) / norm,
    b = (ty * sx - tx * sy) / norm
  const c = p.target[0] - a * p.source[0] + b * sign * p.source[1],
    d = p.target[1] - b * p.source[0] - a * sign * p.source[1]
  const matrix = [a, -b * sign, c, b, a * sign, d, 0, 0, 1]
  const checks = points.slice(2)
  const offAxis = checks.some(({ source: [x, y] }) => {
    const dx = x - p.source[0], dy = sign * (y - p.source[1])
    return Math.abs(sx * dy - sy * dx) > 1e-9 * Math.sqrt(norm) * Math.hypot(dx, dy)
  })
  const checkError = offAxis ? Math.max(...checks.map(({ source: [x, y], target }) =>
    Math.hypot(a * x - b * sign * y + c - target[0], b * x + a * sign * y + d - target[1]),
  )) : null
  const residual = Math.sqrt(
    points.reduce(
      (sum, p) =>
        sum +
        (a * p.source[0] - b * sign * p.source[1] + c - p.target[0]) ** 2 +
        (b * p.source[0] + a * sign * p.source[1] + d - p.target[1]) ** 2,
      0,
    ) / points.length,
  )
  return [residual, ...matrix].every(Number.isFinite)
    ? {
        matrix,
        residual,
        checkError,
        scale: Math.hypot(a, b),
        angle: (Math.atan2(b, a) * 180) / Math.PI,
      }
    : null
}
export function CalibrationForm({
  result,
  frameId,
  onSave,
  busy,
  armPick,
  candidates,
  entities,
  initial,
  pdfPage,
}: {
  result: Result
  frameId: string
  busy: boolean
  onSave: (value: Domain['Calibration']) => void
  candidates: Domain['ImportCandidate'][]
  entities: Domain['SceneEntity'][]
  initial?: Domain['Calibration']
  pdfPage: number | null
  armPick:
    ((handler: ((point: XY, page: number) => void) | null) => void) | null
}) {
  const [rows, setRows] = useState<string[][]>(
    () =>
      initial?.control_points?.map((p) =>
        [...p.source, ...p.target].map(String),
      ) ?? [
        ['', '', '', ''],
        ['', '', '', ''],
      ],
  )
  const [distanceMode, setDistanceMode] = useState(false),
    [distance, setDistance] = useState('')
  const [armed, setArmed] = useState<number | null>(null)
  const [draftPage, setDraftPage] = useState<number | null>(
    initial?.page ?? null,
  )
  const [pickError, setPickError] = useState('')
  const targetPage = pdfPage === null ? null : (draftPage ?? pdfPage)
  const differentPage = pdfPage !== targetPage
  function update(r: number, c: number, v: string) {
    setDraftPage(targetPage)
    setRows((prev) =>
      prev.map((row, idx) =>
        idx === r ? row.map((p, j) => (j === c ? v : p)) : row,
      ),
    )
  }
  const values = rows.map((row, i) =>
    distanceMode ? [row[0], row[1], i === 0 ? '0' : distance, '0'] : row,
  )
  const points: Pair[] = values.map((row) => ({
    source: [Number(row[0]), Number(row[1])],
    target: [Number(row[2]), Number(row[3])],
  }))
  const valid =
    values.every((row) =>
      row.every((v) => v.trim() && Number.isFinite(Number(v))),
    ) &&
    (!distanceMode || Number(distance) > 0)
  const solution = valid
    ? similarity(points, result.axis === 'y_down' ? -1 : 1)
    : null
  function pick(index: number) {
    if (!armPick) return
    setPickError('')
    if (armed === index) {
      setArmed(null)
      armPick(null)
      return
    }
    setDraftPage(targetPage)
    setArmed(index)
    armPick((xy, page) => {
      if (targetPage !== null && page !== targetPage) {
        setPickError(`이 보정의 기준점은 ${targetPage}쪽에서 선택하세요.`)
        return
      }
      setPickError('')
      setRows((prev) =>
        prev.map((row, i) =>
          i === index ? [String(xy[0]), String(xy[1]), row[2], row[3]] : row,
        ),
      )
      setArmed(null)
      armPick(null)
    })
  }
  return (
    <details className="source-options">
      <summary>좌표 보정</summary>
      <p>
        원본 {result.source_unit ?? '단위 미상'} ·{' '}
        {result.axis === 'y_down' ? 'Y 아래 방향' : 'Y 위 방향'} → 프로젝트 m
      </p>
      {targetPage !== null && (
        <p>
          보정 대상 원본 {targetPage}쪽{' '}
          {differentPage && (
            <button
              className="action"
              onClick={() => {
                setDraftPage(pdfPage)
                setRows([
                  ['', '', '', ''],
                  ['', '', '', ''],
                ])
                setDistance('')
                setArmed(null)
                setPickError('')
                armPick?.(null)
              }}
            >
              현재 {pdfPage}쪽에서 새 보정
            </button>
          )}
        </p>
      )}
      {pickError && <p role="alert">{pickError}</p>}
      <label>
        <input
          type="checkbox"
          checked={distanceMode}
          onChange={(e) => {
            setDistanceMode(e.target.checked)
            setRows((r) => r.slice(0, 2))
          }}
        />{' '}
        알려진 거리로 축척 맞추기
      </label>
      {distanceMode && (
        <label>
          두 점 사이 거리 (m)
          <input
            type="number"
            min="0"
            step="any"
            value={distance}
            onChange={(e) => setDistance(e.target.value)}
          />
          <small>
            첫 점을 원점으로, 두 번째 점 방향을 프로젝트 +X로 둡니다.
          </small>
        </label>
      )}
      {rows.map((row, i) => (
        <fieldset className="control-point" key={i}>
          <legend>기준점 {i + 1}</legend>
          <small>{i < 2 ? '축척·회전 보정' : '독립 검산 · 보정 계산에서 제외'}</small>
          {['원본 X', '원본 Y', '프로젝트 X (m)', '프로젝트 Y (m)']
            .slice(0, distanceMode ? 2 : 4)
            .map((name, c) => (
              <label key={name}>
                {name}
                <input
                  aria-label={`기준점 ${i + 1} ${name}`}
                  type="number"
                  step="any"
                  disabled={differentPage}
                  value={row[c]}
                  onChange={(e) => update(i, c, e.target.value)}
                />
              </label>
            ))}
          {armPick && (
            <button
              className="action"
              disabled={differentPage}
              onClick={() => pick(i)}
            >
              {armed === i ? '위치 선택 중' : '원문에서 선택'}
            </button>
          )}
        </fieldset>
      ))}
      {!distanceMode && (
        <button
          className="action"
          onClick={() =>
            setRows((r) =>
              r.length === 2 ? [...r, ['', '', '', '']] : r.slice(0, 2),
            )
          }
        >
          {rows.length === 2 ? '검산점 추가' : '검산점 제거'}
        </button>
      )}
      {solution && (
        <p data-testid="calibration-solution">
          축척 {solution.scale.toPrecision(5)} m/단위 · 회전{' '}
          {solution.angle.toFixed(2)}° · RMS 잔차{' '}
          {solution.residual.toPrecision(4)} m
          <br />
          {solution.checkError === null
            ? '독립 검산 미완료 · 두 보정점을 잇는 직선 밖에 검산점을 지정하세요.'
            : '독립 검산 최대 오차 ' + solution.checkError.toPrecision(4) + ' m (보정점 제외)'}
        </p>
      )}
      {solution && (
        <GeometryPreview
          caption="보정 후 프로젝트 좌표 · m"
          matrix={solution.matrix}
          geometry={candidates.flatMap((c) =>
            c.feature?.geometry &&
            (targetPage === null || c.feature.attributes.page === targetPage)
              ? [c.feature.geometry]
              : [],
          )}
          entities={entities}
          controls={points}
        />
      )}
      <button
        className="action primary"
        disabled={busy || !solution || differentPage}
        onClick={() => {
          if (solution)
            onSave({
              calibration_version_id: crypto.randomUUID(),
              source_version_id: result.source_version_id,
              frame_version_id: frameId,
              page: targetPage,
              model: 'similarity_2d',
              matrix_row_major: solution.matrix,
              source_unit: result.source_unit ?? 'unknown',
              source_axis: result.axis ?? 'y_up',
              control_points: points,
              status: 'confirmed',
              residual_m: solution.residual,
              evidence_ids: [],
            })
        }}
      >
        보정 저장 및 재반입
      </button>
    </details>
  )
}
