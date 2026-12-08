import type { ImpactRun } from './changeImpactApi'
import { parameterLabels } from './editing'

function dimension(value: unknown, unit: string | null, field: string) {
  if (value === null || value === undefined) return '미확인'
  if (
    unit === 'm' &&
    ['root_collar_diameter_m', 'trunk_diameter_m'].includes(field) &&
    Number.isFinite(Number(value))
  )
    return (
      new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 3 }).format(
        Number(value) * 100,
      ) + ' cm'
    )
  return String(value) + (unit ? ' ' + unit : '')
}
function price(v: string | null, currency: string | null) {
  if (v == null || !currency) return '미산정'
  return (
    new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 3 }).format(
      Number(v),
    ) +
    ' ' +
    (currency === 'KRW' ? '원' : currency)
  )
}
export function ImpactSummary({ run }: { run: ImpactRun }) {
  const { economics: e, graph, schedule } = run
  const change =
    graph.changes.find((c) => c.field === 'root_collar_diameter_m') ||
    graph.changes[0]
  const mismatch = graph.findings.find((f) => f.status === 'mismatch')
  const assumed = e.lines.some((l) => l.amount_basis === 'synthetic')
  const early = e.early.total,
    late = e.late.total
  const maximum = Math.max(Number(early), Number(late))
  return (
    <section className="economic-brief" aria-label="영향 검토 요약">
      <div className="panel-title">
        <h3>변경 영향 요약</h3>
        <span>
          {assumed ? '합성 가정 기반 비교' : '선택한 업무 기준과 시나리오'}
        </span>
      </div>
      <div className="economic-flow">
        <div>
          <small>설계 변경</small>
          {change ? (
            <>
              <strong>
                {change.label} · {parameterLabels[change.field] || change.field}
              </strong>
              <span>
                {dimension(change.before, change.unit, change.field)} →{' '}
                {dimension(change.after, change.unit, change.field)}
              </span>
            </>
          ) : (
            <strong>확인된 변경 없음</strong>
          )}
        </div>
        <div>
          <small>연관 부재·발주 대조</small>
          {mismatch ? (
            <>
              <strong>{mismatch.target_label}</strong>
              <span>
                승인 {dimension(mismatch.expected, mismatch.unit, '')} / 대조{' '}
                {dimension(mismatch.observed, mismatch.unit, '')} · 차이{' '}
                {dimension(mismatch.difference, mismatch.unit, '')}
              </span>
            </>
          ) : (
            <strong>확인된 불일치 없음</strong>
          )}
        </div>
      </div>
      <div className="economic-ledger">
        <h4>발견 시점별 추가비용</h4>
        {(
          [
            ['조기 발견', early],
            ['늦은 발견', late],
          ] as const
        ).map(([label, v]) => (
          <div className="econ-bar" key={label}>
            <span>{label}</span>
            <div>
              {v !== null && Number(v) >= 0 && maximum > 0 && (
                <i style={{ width: (100 * Number(v)) / maximum + '%' }} />
              )}
            </div>
            <strong>{price(v, e.currency)}</strong>
          </div>
        ))}
      </div>
      <div className="workflow-kpi">
        {[
          ['정상 설계변경비', price(e.normal_change, e.currency)],
          [
            '가정 기반 잠재 예방 가능액',
            price(e.potential_avoidance, e.currency),
          ],
          [
            '추가 작업',
            schedule.added_task_days == null
              ? '미산정'
              : schedule.added_task_days + '일',
          ],
          [
            '전체 일정 변화',
            schedule.finish_delta_days == null
              ? '미산정'
              : schedule.finish_delta_days + '일',
          ],
        ].map(([t, v]) => (
          <div key={t}>
            <small>{t}</small>
            <strong>{v}</strong>
          </div>
        ))}
      </div>
    </section>
  )
}
