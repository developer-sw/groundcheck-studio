import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import {
  objectives,
  metricLabels,
  type Alternative,
  type Comparison,
} from './generationApi'
import { parameterLabels } from './editing'
import { EvidenceLinks } from './AnalysisResults'
import { ImpactMoney, ImpactSchedule } from './ImpactComparison'
import { impactHistoryURL } from './changeImpactApi'
import { environmentHighlight } from './EnvironmentOverlay'
import type { Highlight } from './FindingHighlight'

const numbers = new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 6 })
const fmt = (n: number | null | undefined) =>
  n == null ? '미확인' : numbers.format(n)
export const constraintLabel = {
  satisfied: '필수 조건 충족',
  violated: '필수 조건 위반',
  unknown: '미확인 조건 있음',
}
const findingLabel = {
  pass: '충족',
  fail: '미달',
  unknown: '미확인',
  not_applicable: '해당 없음',
  computed: '계산',
}
export function commandEntity(cmd: Domain['Command']) {
  return 'entity' in cmd ? cmd.entity.entity_id : cmd.entity_id
}
function commandName(cmd: Domain['Command']) {
  switch (cmd.type) {
    case 'translate_entity':
      return '이동 · Δ ' + cmd.delta_m.map(fmt).join(', ') + ' m'
    case 'set_property':
      return (
        (parameterLabels[cmd.property.key] ?? cmd.property.key) +
        ' → ' +
        String(cmd.property.value) +
        ' ' +
        cmd.property.unit
      )
    case 'add_entity':
      return '객체 추가'
    case 'delete_entity':
      return '객체 삭제'
    case 'replace_geometry':
      return '형상 변경'
    case 'set_lock':
      return cmd.locked ? '잠금' : '잠금 해제'
    default:
      return '객체 변경'
  }
}
export function AlternativeCommands({
  alternative,
  disabled,
  revise,
  focus,
}: {
  alternative: Alternative
  disabled: boolean
  revise: (ops: Domain['Command'][]) => void
  focus: (id: string) => void
}) {
  const [draft, setDraft] = useState(() =>
    alternative.commands.map((command) => ({ command, use: true })),
  )
  const [changed, setChanged] = useState(false)
  function edit(i: number, command: Domain['Command'], use = true) {
    setDraft(draft.map((o, j) => (j === i ? { command, use } : o)))
    setChanged(true)
  }
  return (
    <details>
      <summary>변경 객체·명령 {draft.length}개 · 후보 수정</summary>
      {draft.map(({ command: c, use }, i) => (
        <div key={i} className="gen-command">
          <button onClick={() => focus(commandEntity(c))}>
            {commandEntity(c)} 위치
          </button>
          <label>
            <input
              type="checkbox"
              checked={use}
              onChange={(e) => edit(i, c, e.target.checked)}
              disabled={disabled}
            />
            {commandName(c)}
          </label>
          {use &&
            c.type === 'translate_entity' &&
            [0, 1].map((axis) => (
              <label key={axis}>
                Δ {axis === 0 ? 'X' : 'Y'} (m)
                <input
                  type="number"
                  step="any"
                  disabled={disabled}
                  value={c.delta_m[axis]}
                  onChange={(e) => {
                    const n = e.target.valueAsNumber
                    if (Number.isFinite(n)) {
                      const v = [...c.delta_m] as [number, number, number]
                      v[axis] = n
                      edit(i, { ...c, delta_m: v })
                    }
                  }}
                />
              </label>
            ))}
          {use &&
            c.type === 'set_property' &&
            typeof c.property.value === 'number' && (
              <label>
                변경값 ({c.property.unit})
                <input
                  type="number"
                  step="any"
                  disabled={disabled}
                  value={c.property.value}
                  onChange={(e) => {
                    const n = e.target.valueAsNumber
                    if (!Number.isFinite(n)) return
                    const original = alternative.commands[i]
                    if (
                      original.type === 'set_property' &&
                      original.property.value === n
                    )
                      edit(i, original)
                    else
                      edit(i, {
                        ...c,
                        property: {
                          ...c.property,
                          value: n,
                          state: 'assumed',
                          evidence_ids: [],
                        },
                      })
                  }}
                />
              </label>
            )}
        </div>
      ))}
      <button
        disabled={disabled || !changed || !draft.some((o) => o.use)}
        onClick={() => revise(draft.filter((o) => o.use).map((o) => o.command))}
      >
        수정 후보 새 버전 생성
      </button>
    </details>
  )
}

export function ComparisonTable({
  alternatives,
  comparison,
  select,
}: {
  alternatives: Alternative[]
  comparison: Comparison | null
  select: (a: Alternative) => void
}) {
  const keys = [
    ...new Set(alternatives.flatMap((a) => a.metrics.map((m) => m.key))),
  ]
  const money = (n: string | null | undefined, c: string | null | undefined) =>
    n == null ? '미산정' : n + ' ' + (c ?? '통화 미확인')
  const financialMetrics = [
    'normal_change_cost',
    'early_extra_cost',
    'late_extra_cost',
    'potential_avoidance',
  ]
  const uncertainEconomics = financialMetrics.some(
    (key) =>
      !comparison?.scales[key] ||
      comparison.scales[key].unit === '통화 미확인' ||
      alternatives.some(
        (a) => a.metrics.find((m) => m.key === key)?.value == null,
      ),
  )
  return (
    <div className="gen-scroll">
      {uncertainEconomics && (
        <p>
          경제 지표의 금액, 기준일 또는 포함 범위를 함께 확인하세요. 산정 조건이
          다르거나 빠진 안의 비용 순위는 미확정입니다.
        </p>
      )}
      <table data-testid="alternative-comparison">
        <caption>동일 기준 대안 비교</caption>
        <thead>
          <tr>
            <th>검토 항목</th>
            {alternatives.map((a, i) => (
              <th key={a.alternative_id}>
                <button onClick={() => select(a)}>
                  안 {i + 1} ·{' '}
                  {objectives[a.objective_profile_id] ?? a.objective_profile_id}
                </button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <th>배치 변경</th>
            {alternatives.map(a=><td key={a.alternative_id}>
              {new Set(a.commands.map(commandEntity)).size}개 객체
              <details><summary>변경 내용</summary>
                {a.commands.map((c,i)=><p key={i}>{commandEntity(c)} · {commandName(c)}</p>)}
              </details>
            </td>)}
          </tr>
          <tr>
            <th>필수 조건</th>
            {alternatives.map((a) => (
              <td key={a.alternative_id}>
                {constraintLabel[a.constraint_status]}
              </td>
            ))}
          </tr>
          {keys.map((k) => (
            <tr key={k} data-metric={k}>
              <th>{metricLabels[k] ?? k}</th>
              {alternatives.map((a) => {
                const m = a.metrics.find((v) => v.key === k)
                return (
                  <td key={a.alternative_id} title={m?.definition}>
                    {m?.value == null
                      ? financialMetrics.includes(k)
                        ? '미산정'
                        : '미확인'
                      : fmt(m.value) + ' ' + m.unit}
                    {m?.state === 'assumed' ? ' (가정)' : ''}
                  </td>
                )
              })}
            </tr>
          ))}
          {[
            '정상 변경비',
            '조기 발견 추가비',
            '늦은 발견 추가비',
            '가정상 잠재 회피액',
            '추가 작업일',
            '종료일 변화',
          ].map(
            (label, i) =>
              !keys.includes(
                [...financialMetrics, 'added_task_days', 'finish_delta_days'][
                  i
                ],
              ) && (
                <tr key={label}>
                  <th>{label}</th>
                  {alternatives.map((a) => {
                    const e = a.impact?.economics,
                      s = a.impact?.schedule
                    return (
                      <td key={a.alternative_id}>
                        {i < 4
                          ? money(
                              [
                                e?.normal_change,
                                e?.early.total,
                                e?.late.total,
                                e?.potential_avoidance,
                              ][i],
                              e?.currency,
                            )
                          : ([s?.added_task_days, s?.finish_delta_days][
                              i - 4
                            ] ?? '미산정') +
                            ([s?.added_task_days, s?.finish_delta_days][
                              i - 4
                            ] != null
                              ? ' 일'
                              : '')}
                      </td>
                    )
                  })}
                </tr>
              ),
          )}
          {comparison && (
            <tr>
              <th>목적 점수 · 비지배 여부</th>
              {alternatives.map((a) => {
                const s = comparison.scores.find(
                  (row) => row.alternative_id === a.alternative_id,
                )
                return (
                  <td key={a.alternative_id}>
                    {s?.score == null ? '평가 보류' : fmt(s.score)}
                    {s?.pareto === true
                      ? ' · 비지배'
                      : s?.pareto === false
                        ? ' · 지배됨'
                        : ''}
                  </td>
                )
              })}
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

export function AlternativeResults({
  alternative: a,
  project,
  onFocus,
}: {
  alternative: Alternative
  project: string
  onFocus: (focus: Highlight) => void
}) {
  const [tab, setTab] = useState('metrics'),
    [page, setPage] = useState(0)
  const size = 20,
    start = page * size,
    end = start + size
  const tabs = [
    ['metrics', '지표·산식', a.metrics.length],
    ['findings', '공간 검사', a.findings.length],
    ['environment', '환경 분석', a.analyses.length],
    ['counts', '수량', a.quantity_rows.length],
    ['impact', '연관·비용·공정', 1],
  ] as const
  const max = tabs.find(([id]) => id === tab)![2]
  return (
    <section className="gen-results">
      <div className="gen-inline">
        {tabs.map(([id, name, count]) => (
          <button
            key={id}
            aria-pressed={tab === id}
            onClick={() => {
              setTab(id)
              setPage(0)
            }}
          >
            {name}
            {id !== 'impact' ? ' ' + count : ''}
          </button>
        ))}
      </div>
      {tab === 'metrics' &&
        a.metrics.slice(start, end).map((m, i) => (
          <article key={i}>
            <strong>
              {metricLabels[m.key] ?? m.key} · {fmt(m.value)} {m.unit}
            </strong>
            <p>{m.definition}</p>
            {m.missing_inputs.length > 0 && (
              <p>필요 자료 · {m.missing_inputs.join(', ')}</p>
            )}
          </article>
        ))}
      {tab === 'findings' &&
        a.findings.slice(start, end).map((f) => (
          <article key={f.finding_id}>
            <strong>
              {findingLabel[f.outcome]} · {f.message}
            </strong>
            <p>
              계산 {fmt(f.measured_value)} / 기준 {fmt(f.threshold_value)}{' '}
              {f.unit}
            </p>
            {f.missing_inputs.length > 0 && (
              <p>필요 자료 · {f.missing_inputs.join(', ')}</p>
            )}
            <button
              disabled={!f.geometry && !f.entity_ids.length}
              onClick={() => onFocus(f)}
            >
              검사 위치
            </button>
            <EvidenceLinks project={project} ids={f.evidence_ids} />
          </article>
        ))}
      {tab === 'environment' &&
        a.analyses.slice(start, end).map((f) => (
          <article key={f.feature_id}>
            <strong>
              {findingLabel[f.outcome]} · {f.label}
            </strong>
            <p>
              {fmt(f.metric.value)} {f.metric.unit} · {f.metric.definition}
            </p>
            <p>{[...f.metric.missing_inputs, ...f.assumptions].join(' · ')}</p>
            <button
              disabled={!f.geometry && !f.entity_ids.length}
              onClick={() => onFocus(environmentHighlight(f))}
            >
              분석 위치
            </button>
            <EvidenceLinks project={project} ids={f.evidence_ids} />
          </article>
        ))}
      {tab === 'counts' &&
        a.quantity_rows.slice(start, end).map((q, i) => (
          <article key={i}>
            <strong>
              {q.category} · {q.catalog_item_id} · {fmt(q.quantity)} {q.unit}
            </strong>
            <p>
              기준 {fmt(q.baseline_quantity)} · 차이 {fmt(q.delta)} · 이동{' '}
              {q.moved_entity_ids?.length ?? '미확인'}개
            </p>
            <p>
              {q.formula} ·{' '}
              {q.subtotal == null
                ? '비용 미산정'
                : fmt(q.subtotal) + ' ' + q.currency}{' '}
              · {q.price_source} {q.price_date} {q.price_scope}
            </p>
            <EvidenceLinks project={project} ids={q.evidence_ids} />
          </article>
        ))}
      {tab === 'impact' &&
        (a.impact ? (
          <>
            <ImpactMoney run={{ ...a.impact, project_id: project }} />
            <ImpactSchedule run={{ ...a.impact, project_id: project }} />
            {a.impact_run_id && (
              <a
                href={impactHistoryURL(project, a.impact_run_id)}
                target="_blank"
                rel="noreferrer"
              >
                연관 부재·문서 및 근거 열기
              </a>
            )}
          </>
        ) : (
          <p>
            미산정 · 이 변경에 맞는 업무 관계, 발주, 단가 및 공정 입력을
            확인하세요.
          </p>
        ))}
      {max > size && (
        <div className="gen-inline">
          <button disabled={!page} onClick={() => setPage(page - 1)}>
            이전 결과
          </button>
          {start + 1}–{Math.min(end, max)} / {max}
          <button disabled={end >= max} onClick={() => setPage(page + 1)}>
            다음 결과
          </button>
        </div>
      )}
    </section>
  )
}
