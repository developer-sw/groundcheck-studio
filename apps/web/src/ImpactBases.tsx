import { useState } from 'react'
import { createBasis, activateBasis } from './impactApi'
import { PinLink, type PanelProps } from './ImpactGraphs'
import { EconomicInputForm, costCategories } from './EconomicInputForm'
export function ImpactBases({ studio, data, act, busy, write, review }: PanelProps) {
  const [choice, setChoice] = useState(''),
    [graphId, setGraphId] = useState(''),
    [inputId, setInputId] = useState('')
  const [assumptions, setAssumptions] = useState('')
  const published = data.graphs.filter((g) => g.status === 'published')
  const graph = published.find((g) => g.graph_version_id === graphId) ?? published[0]
  const inputs = data.inputs.filter(
    (i) => i.source_manifest_version_id === graph?.source_manifest_version_id,
  )
  const input = inputs.find((i) => i.input_version_id === inputId) ?? inputs[0]
  const current = data.active.active_impact_basis_version_id
  const item =
    data.bases.find((b) => b.impact_basis_version_id === choice) ??
    data.bases.find((b) => b.impact_basis_version_id === current) ??
    data.bases[0]
  const economic = data.inputs.find(
    (i) => i.input_version_id === item?.input_version_id,
  )
  const project = studio.project.project_id
  function sourceLink(id: string) {
    const p = data.provenances.find((v) => v.provenance_id === id)
    return p ? <PinLink project={project} pin={p.source} /> : id
  }
  function activate(id: string | null) {
    act(async () => {
      if (!data.etag) throw Error('업무 기준 ETag가 없습니다. 새로고침하세요.')
      await activateBasis(project, studio.branch.branch_id, data.etag, id)
    })
  }
  return (
    <section>
      <h2>브랜치 업무 기준</h2>
      {write && (
        <EconomicInputForm {...{ studio, data, busy, act }} onSaved={setInputId} />
      )}
      <p data-testid="active-impact-basis">
        <strong>{current ?? '활성 업무 기준 없음'}</strong> · 브랜치 v
        {data.active.branch_version}
      </p>
      {write && (
        <details className="impact-editor">
          <summary>업무 기준 만들기</summary>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              if (!graph || !input) return
              act(async () => {
                const b = await createBasis(project, {
                  impact_basis_version_id: crypto.randomUUID(),
                  graph_version_id: graph.graph_version_id,
                  input_version_id: input.input_version_id,
                  source_manifest_version_id: graph.source_manifest_version_id,
                  scope: input.scope,
                  assumptions: assumptions
                    .split('\n')
                    .map((s) => s.trim())
                    .filter(Boolean),
                })
                setChoice(b.impact_basis_version_id)
              })
            }}
          >
            <label>
              발행한 그래프
              <select
                required
                value={graph?.graph_version_id ?? ''}
                onChange={(e) => setGraphId(e.target.value)}
              >
                {published.map((g) => (
                  <option key={g.graph_version_id}>{g.graph_version_id}</option>
                ))}
              </select>
            </label>
            <label>
              같은 매니페스트의 경제 입력
              <select
                required
                value={input?.input_version_id ?? ''}
                onChange={(e) => setInputId(e.target.value)}
              >
                {inputs.map((i) => (
                  <option key={i.input_version_id}>{i.input_version_id}</option>
                ))}
              </select>
            </label>
            <label>
              경제 입력의 적용 범위
              <input readOnly value={input?.scope ?? '등록된 입력 없음'} />
            </label>
            <label>
              계산 가정 (한 줄에 한 항목)
              <textarea
                value={assumptions}
                onChange={(e) => setAssumptions(e.target.value)}
              />
            </label>
            <button disabled={busy || !graph || !input}>업무 기준 저장</button>
          </form>
        </details>
      )}
      {item && (
        <>
          <label>
            조회할 업무 기준
            <select
              value={item.impact_basis_version_id}
              onChange={(e) => setChoice(e.target.value)}
            >
              {data.bases.map((b) => (
                <option
                  key={b.impact_basis_version_id}
                  value={b.impact_basis_version_id}
                >
                  {b.scope} · {b.impact_basis_version_id}
                </option>
              ))}
            </select>
          </label>
          <dl>
            <dt>적용 범위</dt>
            <dd>{item.scope}</dd>
            <dt>가정</dt>
            <dd>{item.assumptions.join(' · ') || '등록 없음'}</dd>
            <dt>그래프</dt>
            <dd>{item.graph_version_id}</dd>
            <dt>경제 입력</dt>
            <dd>{item.input_version_id}</dd>
            <dt>업무 원본</dt>
            <dd>{item.source_manifest_version_id}</dd>
          </dl>
          <details>
            <summary>고정한 입력 해시</summary>
            <dl>
              {[
                ['그래프', item.graph_sha256],
                ['경제 입력', item.input_sha256],
                ['원본 매니페스트', item.manifest_sha256],
                ['업무 기준', item.sha256],
              ].map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>
                    <code>{v}</code>
                  </dd>
                </div>
              ))}
            </dl>
          </details>
          {review && (
            <div className="impact-actions">
              <button
                disabled={busy || current === item.impact_basis_version_id}
                onClick={() => activate(item.impact_basis_version_id)}
              >
                선택한 기준 활성화
              </button>
              <button
                disabled={busy || current === null}
                onClick={() => activate(null)}
              >
                활성 기준 해제
              </button>
            </div>
          )}
        </>
      )}
      {economic && (
        <>
          <h3>고정 경제 입력</h3>
          <p>{economic.cost_policy}</p>
          <div className="impact-table">
            <table>
              <thead>
                <tr>
                  <th>항목</th>
                  <th>수량</th>
                  <th>단가</th>
                  <th>기준일 · 근거</th>
                </tr>
              </thead>
              <tbody>
                {economic.cost_lines.map((l) => (
                  <tr key={l.line_id}>
                    <td>
                      {costCategories[l.category]}
                      <small>
                        {l.scope} · {l.inclusion_key}
                      </small>
                      <small>포함 비용 · {l.included_scope}</small>
                    </td>
                    <td>
                      {l.quantity ?? '미확인'} {l.unit}
                    </td>
                    <td>
                      {l.unit_price === null
                        ? '미산정'
                        : l.unit_price + ' ' + l.currency + ' / ' + l.price_unit}
                    </td>
                    <td>
                      {l.as_of ?? '미확인'}
                      <small>{sourceLink(l.provenance_id)}</small>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <h3>발주·납품·시공 상태</h3>
          {economic.procurement.length ? (
            <ul>
              {economic.procurement.map((p) => (
                <li key={p.item_ref.version_id + '/' + p.item_ref.id}>
                  {p.item_ref.id} · {p.stage} · {sourceLink(p.provenance_id)}
                </li>
              ))}
            </ul>
          ) : (
            <p>등록된 상태 기록이 없습니다.</p>
          )}
          <h3>공정 입력</h3>
          {economic.schedule.state === 'unknown' ? (
            <p>미확인 · {economic.schedule.missing_inputs.join(' · ')}</p>
          ) : (
            <ul>
              {economic.schedule.tasks.map((t) => (
                <li key={t.task_id}>
                  {t.task_id} · {t.duration_days}일 · 선행{' '}
                  {t.predecessor_ids.join(', ') || '없음'} ·{' '}
                  {sourceLink(t.provenance_id)}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      <h3>기준 활성화 이력</h3>
      {data.history.length === 0 ? (
        <p>활성화 기록이 없습니다.</p>
      ) : (
        <ol>
          {[...data.history]
            .sort((a, b) => b.branch_version - a.branch_version)
            .map((h) => (
              <li key={h.receipt_id}>
                v{h.branch_version} · {h.previous_basis_version_id ?? '없음'} →{' '}
                {h.active_impact_basis_version_id ?? '없음'}
                <small>
                  {h.actor} · {h.activated_at} · 영수증 {h.receipt_id}
                </small>
              </li>
            ))}
        </ol>
      )}
    </section>
  )
}
