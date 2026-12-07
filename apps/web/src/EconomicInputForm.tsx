import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader } from './api'
import type { PanelProps } from './ImpactGraphs'

type Line = Domain['CostInputLine']
export const costCategories: Record<Line['category'], string> = {
  normal_change: '정상 설계변경',
  wrong_order: '잘못된 발주',
  recovery: '회수·환급',
  return_reorder: '반품·재발주',
  demolition_disposal: '철거·폐기',
  rework: '재시공',
  labor: '추가 인력',
  equipment: '장비',
  early_review: '조기 검토·수정',
  review_hours: '검토 인시',
  other_extra: '기타 추가비',
}
export function EconomicInputForm({
  studio,
  data,
  busy,
  act,
  onSaved,
}: Pick<PanelProps, 'studio' | 'data' | 'busy' | 'act'> & {
  onSaved: (id: string) => void
}) {
  const [lines, setLines] = useState<Line[]>([]),
    [scope, setScope] = useState(''),
    [policy, setPolicy] = useState('')
  const [missing, setMissing] = useState(''),
    [pending, setPending] = useState(false)
  const [category, setCategory] = useState<Line['category']>('normal_change')
  const [saved, setSaved] = useState('')
  const [lineError, setLineError] = useState('')
  const verified = data.provenances.filter((p) => p.review_status === 'verified')
  return (
    <details className="impact-editor">
      <summary>경제 입력 등록</summary>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const form = e.currentTarget,
            fields = new FormData(form)
          const get = (name: string) => String(fields.get(name) ?? '').trim()
          const unit = get('unit') as Line['unit']
          const line: Line = {
            line_id: get('lineId') || crypto.randomUUID(),
            category,
            inclusion_key: get('key'),
            scope: scope.trim(),
            included_scope: get('included'),
            quantity: get('qty') || null,
            unit,
            unit_price: get('rate') || null,
            price_unit: unit,
            currency: get('currency'),
            as_of: get('asof') || null,
            state:
              !get('qty') || !get('rate') || !get('asof')
                ? 'unknown'
                : (get('state') as Line['state']),
            provenance_id: get('source'),
            recovers_line_id: category === 'recovery' ? get('recovery') : null,
          }
          if (
            lines.some(
              (old) =>
                old.line_id === line.line_id ||
                old.inclusion_key === line.inclusion_key,
            )
          ) {
            setSaved('')
            setLineError('이미 추가한 행 ID 또는 중복 방지 항목 키입니다.')
            return
          }
          setLineError('')
          setLines((old) => [...old, line])
          setSaved('')
          form.reset()
          setCategory('normal_change')
        }}
      >
        <label>
          비용 구분
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value as Line['category'])}
          >
            {Object.entries(costCategories).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label>
          원장 행 ID
          <input name="lineId" placeholder="원장에 기록된 ID · 새 항목은 비움" />
        </label>
        <label>
          중복 방지 항목 키<input required name="key" />
        </label>
        <label>
          비교할 작업 범위
          <input
            required
            value={scope}
            readOnly={lines.length > 0}
            onChange={(e) => setScope(e.target.value)}
            placeholder="같은 구역·작업·최종 목표"
          />
        </label>
        <label>
          단가 포함 범위
          <input
            name="included"
            required
            placeholder="자재·노무·운반 중 포함하는 항목"
          />
        </label>
        <label>
          수량
          <input
            inputMode="decimal"
            name="qty"
            pattern="(0|[1-9][0-9]{0,17})([.][0-9]{1,6})?"
            placeholder="미확인 시 비움"
          />
        </label>
        <label>
          산출·단가 단위
          <select name="unit">
            {['EA', 'm', 'm2', 'm3', 'h', 'day', 'lot'].map((u) => (
              <option key={u}>{u}</option>
            ))}
          </select>
        </label>
        <label>
          단가
          <input
            inputMode="decimal"
            name="rate"
            pattern="(0|[1-9][0-9]{0,17})([.][0-9]{1,6})?"
            placeholder="미확인 시 비움"
          />
        </label>
        <label>
          통화
          <input name="currency" required pattern="[A-Z]{3}" defaultValue="KRW" />
        </label>
        <label>
          단가 기준일
          <input type="date" name="asof" />
        </label>
        <label>
          값의 출처
          <select name="state">
            <option value="known">확인값</option>
            <option value="assumed">가정값</option>
          </select>
        </label>
        <label>
          검수된 단가 출처
          <select required name="source">
            <option value="">출처 선택</option>
            {verified.map((p) => (
              <option key={p.provenance_id} value={p.provenance_id}>
                {p.edition} · {p.provenance_id}
              </option>
            ))}
          </select>
        </label>
        {category === 'recovery' && (
          <label>
            회수할 발주 항목
            <select name="recovery" required>
              {lines
                .filter((l) => l.category === 'wrong_order')
                .map((l) => (
                  <option key={l.line_id} value={l.line_id}>
                    {l.inclusion_key}
                  </option>
                ))}
            </select>
          </label>
        )}
        <button disabled={busy || !verified.length}>비용 행 추가</button>
      </form>
      {lineError && <p role="alert">{lineError}</p>}
      {lines.length > 0 && (
        <>
          <ul>
            {lines.map((l) => (
              <li key={l.line_id}>
                {l.inclusion_key} · {costCategories[l.category]} ·{' '}
                {l.unit_price ?? '미산정'} {l.currency}/{l.unit}{' '}
                <button
                  disabled={busy}
                  onClick={() =>
                    setLines(lines.filter((n) => n.line_id !== l.line_id))
                  }
                >
                  삭제
                </button>
              </li>
            ))}
          </ul>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              act(async () => {
                setPending(true)
                try {
                  const input = read(
                    await api.POST('/projects/{project_id}/economic-inputs', {
                      params: {
                        path: { project_id: studio.project.project_id },
                        header: uniqueHeader(),
                      },
                      body: {
                        input_version_id: crypto.randomUUID(),
                        source_manifest_version_id:
                          studio.context.source_manifest_version_id,
                        cost_policy: policy.trim(),
                        scope: scope.trim(),
                        assumptions: [],
                        cost_lines: lines,
                        procurement: [],
                        schedule: {
                          state: 'unknown',
                          tasks: [],
                          missing_inputs: [missing.trim()],
                        },
                      },
                    }),
                  )
                  onSaved(input.input_version_id)
                  setSaved(input.input_version_id)
                  setLines([])
                } finally {
                  setPending(false)
                }
              })
            }}
          >
            <label>
              비용 산정 정책
              <input
                required
                value={policy}
                onChange={(e) => setPolicy(e.target.value)}
              />
            </label>
            <label>
              경제 입력 범위
              <input readOnly value={scope} />
            </label>
            <label>
              공정 미확인 사유
              <input
                required
                value={missing}
                onChange={(e) => setMissing(e.target.value)}
              />
            </label>
            <button disabled={busy || pending}>입력 버전 저장</button>
          </form>
        </>
      )}
      {saved && <p role="status">저장한 경제 입력 · {saved}</p>}
    </details>
  )
}
