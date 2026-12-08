import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { useQuery } from '@tanstack/react-query'
import { evidence } from './api'
import { costCategories } from './EconomicInputForm'
import type { Scenario } from './changeImpactApi'
import { sourcesURL } from './SourcesScreen'

export function ImpactScenarioForm({
  input,
  candidate,
  disabled,
  onRun,
  submitLabel = '영향 분석 실행',
}: {
  input: Domain['EconomicInputVersion']
  candidate: string
  disabled: boolean
  onRun: (scenario: Scenario | null) => void
  submitLabel?: string
}) {
  const [withCosts, setWithCosts] = useState(false)
  const [purchase, setPurchase] = useState('')
  const [role, setRole] = useState<Record<string, string>>({})
  const [delays, setDelays] = useState<Record<string, string>>({})
  const [parts, setParts] = useState<Record<string, string>>({})
  const [amountBases, setAmountBases] = useState<
    NonNullable<Scenario['amount_bases']>
  >({})
  const [rounding, setRounding] = useState(0)
  const procurement = input.procurement.find((p) => p.item_ref.id === purchase)
  const quote = useQuery({
    queryKey: ['impact-source', input.project_id, purchase],
    queryFn: () => evidence(input.project_id, purchase),
    enabled: !!purchase,
    staleTime: Infinity,
  })
  function submit() {
    if (!withCosts) {
      onRun(null)
      return
    }
    const lineIds = (r: string) =>
      input.cost_lines.filter((l) => role[l.line_id] === r).map((l) => l.line_id)
    onRun({
      procurement_ref: procurement?.item_ref ?? null,
      early_goal: candidate,
      late_goal: candidate,
      early_scope: input.scope,
      late_scope: input.scope,
      before_line_ids: lineIds('before'),
      after_line_ids: lineIds('after'),
      extra_line_ids: lineIds('extra'),
      rounding_places: rounding,
      amount_bases: Object.fromEntries(
        Object.entries(amountBases).filter(([id]) => role[id]),
      ),
      cost_components: Object.fromEntries(
        Object.entries(parts)
          .filter(([id, value]) => role[id] && value.trim())
          .map(([id, value]) => [
            id,
            value
              .split(',')
              .map((s) => s.trim())
              .filter(Boolean),
          ]),
      ),
      task_delay_days: Object.fromEntries(
        Object.entries(delays).filter(([, v]) => v.trim() !== ''),
      ),
    })
  }
  return (
    <form
      className="change-impact-form"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      <fieldset disabled={disabled}>
        <legend>분석 범위</legend>
        <label>
          <input
            type="checkbox"
            checked={withCosts}
            onChange={(e) => setWithCosts(e.target.checked)}
          />{' '}
          경제·공정 시나리오 지정
        </label>
        {withCosts && (
          <>
            <p>
              조기·늦은 발견 모두 이 후보 장면을 최종 설계로 사용합니다. 비교 범위는{' '}
              {input.scope}입니다.
            </p>
            <label>
              비교할 발주 행{' '}
              <select value={purchase} onChange={(e) => setPurchase(e.target.value)}>
                <option value="">발주 미지정</option>
                {input.procurement.map((p) => (
                  <option key={p.item_ref.id} value={p.item_ref.id}>
                    {p.provenance_id} · {p.stage}
                  </option>
                ))}
              </select>
            </label>
            {quote.data && (
              <a
                href={sourcesURL(
                  input.project_id,
                  quote.data.source.source_version_id,
                  purchase,
                )}
                target="_blank"
                rel="noreferrer"
              >
                {quote.data.source.name} · {quote.data.anchor.locator} ·{' '}
                {quote.data.anchor.quote}
              </a>
            )}
            <div className="impact-table">
              <table>
                <caption>비교에 포함할 비용</caption>
                <thead>
                  <tr>
                    <th>항목·포함 범위</th>
                    <th>비교 구분</th>
                  </tr>
                </thead>
                <tbody>
                  {input.cost_lines.map((l) => (
                    <tr key={l.line_id}>
                      <td>
                        <strong>{costCategories[l.category]}</strong>
                        <br />
                        {l.included_scope}
                        <br />
                        <small>
                          {l.line_id} · {l.quantity ?? '미확인'} {l.unit} ×{' '}
                          {l.unit_price ?? '미산정'} {l.currency}/{l.price_unit}
                        </small>
                      </td>
                      <td>
                        <select
                          aria-label={l.line_id + ' 비용 구분'}
                          value={role[l.line_id] ?? ''}
                          onChange={(e) =>
                            setRole({ ...role, [l.line_id]: e.target.value })
                          }
                        >
                          <option value="">비교 제외</option>
                          {l.category === 'normal_change' ? (
                            <>
                              <option value="before">변경 전 계획</option>
                              <option value="after">변경 후 계획</option>
                            </>
                          ) : (
                            <option value="extra">추가비·회수에 포함</option>
                          )}
                        </select>
                        {role[l.line_id] && l.state === 'known' && (
                          <label>
                            지출 근거
                            <select
                              value={amountBases[l.line_id] ?? ''}
                              onChange={(event) => {
                                const value = event.target.value
                                const next = { ...amountBases }
                                if (
                                  value === 'incurred' ||
                                  value === 'approved_quote' ||
                                  value === 'measured_review'
                                )
                                  next[l.line_id] = value
                                else delete next[l.line_id]
                                setAmountBases(next)
                              }}
                            >
                              <option value="">입력 출처 기준</option>
                              <option value="incurred">실제 지출 원문 확인</option>
                              <option value="approved_quote">
                                승인 견적 원문 확인
                              </option>
                              {l.category === 'review_hours' && (
                                <option value="measured_review">
                                  독립 검토 인시 실측 원문 확인
                                </option>
                              )}
                            </select>
                          </label>
                        )}
                        {role[l.line_id] &&
                          [
                            'rework',
                            'labor',
                            'equipment',
                            'review_hours',
                            'demolition_disposal',
                          ].includes(l.category) && (
                            <label>
                              포함 비용 키 (쉼표 구분)
                              <input
                                value={parts[l.line_id] ?? ''}
                                onChange={(e) =>
                                  setParts({ ...parts, [l.line_id]: e.target.value })
                                }
                              />
                            </label>
                          )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <label>
              금액 반올림 소수 자릿수{' '}
              <input
                type="number"
                required
                min={0}
                max={6}
                value={rounding}
                onChange={(e) => setRounding(Number(e.target.value))}
              />
            </label>
            <div className="impact-task-inputs">
              {input.schedule.tasks.map((t) => (
                <label key={t.task_id}>
                  {t.task_id} 추가 작업일
                  <input
                    aria-label={t.task_id + ' 추가 작업일'}
                    type="number"
                    min="0"
                    step="0.000001"
                    placeholder="0"
                    value={delays[t.task_id] ?? ''}
                    onChange={(e) =>
                      setDelays({ ...delays, [t.task_id]: e.target.value })
                    }
                  />
                </label>
              ))}
            </div>
          </>
        )}
        <button className="action primary">{submitLabel}</button>
      </fieldset>
    </form>
  )
}
