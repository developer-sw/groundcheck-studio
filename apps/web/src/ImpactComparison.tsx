import type { Domain } from '@groundcheck/contracts'
import type { ImpactRun } from './changeImpactApi'
import { ImpactEvidence, ProvenanceEvidence } from './ImpactEvidence'
import { costCategories } from './EconomicInputForm'

const categories: Record<string, string> = costCategories
const classification: Record<string, string> = {
  synthetic: '합성 가정',
  public_rate: '공개 기준 단가',
  project_input: '사용 승인 프로젝트 입력',
  incurred: '실제 발생',
  approved_quote: '승인 견적',
  measured_review: '측정한 검토 인시',
  user_assumption: '사용자 가정',
  unknown: '근거 미확인',
}
function decimal(value: string | null) {
  if (value === null) return '미산정'
  const [whole, fraction] = value.split('.')
  return (
    whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction ? '.' + fraction : '')
  )
}
function money(value: string | null, currency: string | null) {
  return value === null
    ? '미산정'
    : decimal(value) + ' ' + (currency ?? '통화 미확인')
}
function Notes({ items }: { items: string[] }) {
  return items.length ? (
    <ul>
      {items.map((item, i) => (
        <li key={i}>{item}</li>
      ))}
    </ul>
  ) : null
}
function Costs({
  label,
  value,
  currency,
}: {
  label: string
  value: Domain['ImpactSubtotal']
  currency: string | null
}) {
  return (
    <div>
      <h5>{label}</h5>
      <strong>{money(value.total, currency)}</strong>
      {value.total === null && value.known_subtotal !== null && (
        <p>확인 소계 {money(value.known_subtotal, currency)}</p>
      )}
      <Notes items={value.missing} />
    </div>
  )
}
export function ImpactMoney({ run }: { run: Pick<ImpactRun,'project_id'|'economics'> }) {
  const e = run.economics
  const extra = e.lines.filter((line) => line.role === 'early' || line.role === 'late')
  const avoidanceBasis = extra.some((line) => line.amount_basis === 'synthetic')
    ? '합성 시나리오'
    : '시나리오 가정'
  return (
    <section className="impact-money" data-testid="impact-money">
      <h4>정상 설계변경</h4>
      <p>비교 범위 · {e.scope}</p>
      <div className="impact-columns">
        <Costs label="변경 전 계획" value={e.normal_before} currency={e.currency} />
        <Costs label="변경 후 계획" value={e.normal_after} currency={e.currency} />
        <div>
          <h5>정상 변경 차이</h5>
          <strong>{money(e.normal_change, e.currency)}</strong>
          {e.normal_change === null && e.normal_known_delta !== null && (
            <p>확인 항목 차이 {money(e.normal_known_delta, e.currency)}</p>
          )}
        </div>
      </div>
      <h4>발견 시점별 추가 비용</h4>
      <p>
        발주 단계 ·{' '}
        {
          {
            planned: '계획',
            ordered: '발주',
            delivered: '납품',
            installed: '설치',
            unknown: '미확인',
          }[e.procurement_stage ?? 'unknown']
        }
      </p>
      <div className="impact-columns">
        <Costs label="조기 발견" value={e.early} currency={e.currency} />
        <Costs label="늦은 발견" value={e.late} currency={e.currency} />
        <div>
          <h5>{avoidanceBasis}의 잠재 회피비용</h5>
          <strong data-testid="impact-avoidance">
            {money(e.potential_avoidance, e.currency)}
          </strong>
          <p>늦은 발견 추가비 − 조기 발견 추가비</p>
        </div>
      </div>
      <Notes items={e.comparison_reasons} />
      <details>
        <summary>비용별 산식과 출처</summary>
        <p>{e.rounding_rule}</p>
        {e.lines.map((l) => (
          <article key={l.role + '-' + l.line_id} className="impact-line">
            <strong>
              {categories[l.category] ?? l.category} · {l.line_id}
            </strong>
            <p>
              {l.quantity ?? '수량 미확인'} {l.unit} ×{' '}
              {money(l.unit_price, l.currency)} = {money(l.amount, l.currency)}
            </p>
            <p>
              {l.as_of ?? '기준일 미확인'} · {l.included_scope} ·{' '}
              {classification[l.amount_basis] ?? l.amount_basis} · {l.provenance_id}
            </p>
            {l.recovery_state && (
              <p>
                {l.recovery_state === 'received' ? '회수 완료' : '회수 예상'} · 회수
                대상 {l.recovers_line_id}
              </p>
            )}
            {l.components.length > 0 && (
              <p>포함 비용 키 · {l.components.join(', ')}</p>
            )}
            {l.source && (
              <ImpactEvidence
                project={run.project_id}
                id={l.source.evidence_id}
                version={l.source.source_version_id}
              />
            )}
            <Notes items={l.missing} />
          </article>
        ))}
      </details>
      <details>
        <summary>수량·단가 변동 ({e.quantity_changes.length})</summary>
        {e.quantity_changes.map((q, i) => (
          <article className="impact-line" key={i}>
            <strong>
              {q.category} · {q.catalog_item_id}
            </strong>
            <p>
              {decimal(q.before)} → {decimal(q.after)} {q.unit} · 차이{' '}
              {decimal(q.delta)} {q.unit}
            </p>
            <p>{q.formula}</p>
            <p>
              {money(q.unit_price, q.currency)} · {q.as_of ?? '기준일 미확인'} ·{' '}
              {q.price_scope ?? '단가 범위 미확인'} ·{' '}
              {q.price_source ?? '단가 출처 미확인'}
            </p>
            <p>{q.entity_ids.join(', ')}</p>
            {q.evidence_ids.map((id) => (
              <ImpactEvidence key={id} project={run.project_id} id={id} />
            ))}
          </article>
        ))}
      </details>
      <p>
        검토 인시 {decimal(e.review_hours)} h · 검토 비용{' '}
        {money(e.review_cost.total, e.currency)} · 독립 검토비 반영 시{' '}
        {money(e.potential_with_independent_review, e.currency)}
      </p>
      <Notes items={[...e.assumptions, ...e.omissions]} />
    </section>
  )
}
export function ImpactSchedule({ run }: { run: Pick<ImpactRun,'project_id'|'economics'|'schedule'> }) {
  const s = run.schedule
  return (
    <section data-testid="impact-schedule">
      <h4>작업일과 전체 종료일</h4>
      <div className="impact-columns">
        <div>
          추가 작업일 <strong>{decimal(s.added_task_days)}일</strong>
        </div>
        <div>
          전체 종료일{' '}
          <strong>
            {decimal(s.baseline.finish_days)}일 → {decimal(s.candidate.finish_days)}
            일
          </strong>
        </div>
        <div>
          종료일 변화 <strong>{decimal(s.finish_delta_days)}일</strong>
        </div>
      </div>
      <p>검토 작업량 · {decimal(run.economics.review_hours)} 인시</p>
      {(
        [
          ['기준 공정', s.baseline],
          ['후보 공정', s.candidate],
        ] as const
      ).map(([label, timeline]) => (
        <div className="impact-table" key={label}>
          <table>
            <caption>{label}</caption>
            <thead>
              <tr>
                <th>작업·선행</th>
                <th>기간 (일)</th>
                <th>시작 → 종료 (일)</th>
                <th>여유 (일)</th>
              </tr>
            </thead>
            <tbody>
              {timeline.tasks.map((t) => (
                <tr key={t.task_id}>
                  <th>
                    {t.task_id}
                    {t.critical ? ' · 주공정' : ''}
                    <br />
                    <small>선행 {t.predecessor_ids.join(', ') || '없음'}</small>
                    <br />
                    <small>
                      <ProvenanceEvidence
                        project={run.project_id}
                        id={t.provenance_id}
                      />
                    </small>
                  </th>
                  <td>{t.duration_days}</td>
                  <td>
                    {t.start_day} → {t.finish_day}
                  </td>
                  <td>{t.slack_days}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            주공정 연결 ·{' '}
            {timeline.critical_edges
              .map((edge) => edge.from_task + ' → ' + edge.to_task)
              .join(', ') ||
              timeline.critical_task_ids.join(', ') ||
              '미확인'}
          </p>
        </div>
      ))}
      <Notes items={[...s.missing_inputs, ...s.assumptions]} />
    </section>
  )
}
