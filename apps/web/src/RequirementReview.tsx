import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import * as req from './requirementsApi'
import { anchor, type Source } from './sourceApi'
import { sourcesURL } from './SourcesScreen'
import { CandidateComparison, operators } from './ReviewedConflicts'

const strengths = { hard: '필수', advisory: '참고', preference: '선호' }
export const actions = { approve: '승인', reject: '거절', defer: '보류' }
const valueStates = { known: '확인', assumed: '가정', unknown: '미확인' }
const units = [
  'm',
  'm2',
  'm3',
  'mm',
  'count',
  'ratio',
  'deg',
  'kg',
  'kg_m2',
  'KRW',
  'KRW_per_item',
  'hour',
] as const
type Value = Domain['TypedValue']
type Action = req.Decision['action']
type SourceProps = { project: string; sources: Source[] }

function Citation({
  project,
  sources,
  id,
  index,
}: SourceProps & { id: string; index: number }) {
  const query = useQuery({
    queryKey: ['evidence-anchor', project, id],
    queryFn: () => anchor(project, id),
    retry: false,
    staleTime: Infinity,
  })
  const e = query.data
  const source = sources.find(
    (s) => s.source_version_id === e?.source_version_id,
  )
  return (
    <div className="req-citation">
      <div>
        <a
          href={sourcesURL(project, e?.source_version_id, id)}
          target="_blank"
          rel="noreferrer"
        >
          원문 근거 {index + 1}
        </a>
        {source && (
          <span>
            {' '}
            {source.name} · {source.revision_label}
          </span>
        )}
      </div>
      {e && (
        <>
          <small>
            {e.page != null && e.page + '쪽 · '}
            {e.locator}
          </small>
          {e.quote && <blockquote>{e.quote}</blockquote>}
        </>
      )}
      {query.error && (
        <small role="alert">
          {query.error.message}{' '}
          <button onClick={() => void query.refetch()}>근거 다시 조회</button>
        </small>
      )}
    </div>
  )
}
export function Citations({ ids, ...props }: SourceProps & { ids: string[] }) {
  return (
    <div>
      {[...new Set(ids)].map((id, index) => (
        <Citation key={id} id={id} index={index} {...props} />
      ))}
    </div>
  )
}
export function ReadRequirement({
  item,
  ...props
}: SourceProps & { item: req.Requirement }) {
  return (
    <div className="req-read">
      <strong>{item.text}</strong>
      <p>
        {[item.target, item.topic, strengths[item.strength]]
          .filter(Boolean)
          .join(' · ')}
      </p>
      {item.values.map((v, i) => (
        <div key={i}>
          {v.key} · {v.value === null ? '미확인' : String(v.value)}{' '}
          {v.unit ?? ''} {v.operator ? operators[v.operator] : ''} ·{' '}
          {valueStates[v.state]}
        </div>
      ))}
      {item.supersedes_requirement_id && (
        <small>
          대체한 요구 <code>{item.supersedes_requirement_id}</code>
        </small>
      )}
      {!!item.scope_entity_ids.length && (
        <small>적용 객체 {item.scope_entity_ids.join(', ')}</small>
      )}
      {item.review_note && <p>검토 사유 · {item.review_note}</p>}
      <Citations
        {...props}
        ids={[
          ...item.evidence_ids,
          ...item.values.flatMap((v) => v.evidence_ids),
        ]}
      />
    </div>
  )
}
type Row = {
  value: Value
  type: 'number' | 'string' | 'boolean'
  input: string
}
function valueRow(value: Value): Row {
  return {
    value,
    type:
      typeof value.value === 'string'
        ? 'string'
        : typeof value.value === 'boolean'
          ? 'boolean'
          : 'number',
    input: value.value == null ? '' : String(value.value),
  }
}
function typed(row: Row): Value {
  const value =
    row.value.state === 'unknown'
      ? null
      : row.type === 'number'
        ? Number(row.input)
        : row.type === 'boolean'
          ? row.input === 'true'
          : row.input
  return {
    ...row.value,
    value,
    operator: row.type === 'number' ? row.value.operator : undefined,
  }
}
function Values({
  rows,
  onChange,
  disabled,
  ids,
}: {
  rows: Row[]
  onChange: (v: Row[]) => void
  disabled: boolean
  ids: string[]
}) {
  function edit(i: number, patch: Partial<Row>, attrs: Partial<Value> = {}) {
    onChange(
      rows.map((r, n) =>
        n !== i ? r : { ...r, ...patch, value: { ...r.value, ...attrs } },
      ),
    )
  }
  return (
    <fieldset className="req-values" disabled={disabled}>
      <legend>구조화한 값</legend>
      {rows.map((r, i) => (
        <div className="req-value" key={i}>
          <label>
            항목
            <input
              aria-label={`값 ${i + 1} 항목`}
              value={r.value.key}
              onChange={(e) => edit(i, {}, { key: e.target.value })}
            />
          </label>
          <label>
            상태
            <select
              aria-label={`값 ${i + 1} 상태`}
              value={r.value.state}
              onChange={(e) =>
                edit(i, {}, { state: e.target.value as Value['state'] })
              }
            >
              {Object.entries(valueStates).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            형식
            <select
              aria-label={`값 ${i + 1} 형식`}
              value={r.type}
              onChange={(e) =>
                edit(i, {
                  type: e.target.value as Row['type'],
                  input: e.target.value === 'boolean' ? 'true' : '',
                })
              }
            >
              <option value="number">숫자</option>
              <option value="string">문자</option>
              <option value="boolean">예·아니오</option>
            </select>
          </label>
          <label>
            값
            {r.type === 'boolean' ? (
              <select
                aria-label={`값 ${i + 1} 입력`}
                disabled={r.value.state === 'unknown'}
                value={r.input}
                onChange={(e) => edit(i, { input: e.target.value })}
              >
                <option value="true">예</option>
                <option value="false">아니오</option>
              </select>
            ) : (
              <input
                aria-label={`값 ${i + 1} 입력`}
                type={r.type === 'number' ? 'number' : 'text'}
                step="any"
                disabled={r.value.state === 'unknown'}
                placeholder="미확인"
                value={r.value.state === 'unknown' ? '' : r.input}
                onChange={(e) => edit(i, { input: e.target.value })}
              />
            )}
          </label>
          {r.type === 'number' && (
            <label>
              경계
              <select
                aria-label={`값 ${i + 1} 경계`}
                value={r.value.operator ?? ''}
                onChange={(e) =>
                  edit(
                    i,
                    {},
                    {
                      operator:
                        (e.target.value as Value['operator']) || undefined,
                    },
                  )
                }
              >
                <option value="">항목 기준</option>
                {Object.entries(operators).map(([k, name]) => (
                  <option value={k} key={k}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            단위
            <select
              aria-label={`값 ${i + 1} 단위`}
              value={r.value.unit ?? ''}
              onChange={(e) =>
                edit(i, {}, { unit: (e.target.value || null) as Value['unit'] })
              }
            >
              <option value="">미지정</option>
              {units.map((u) => (
                <option key={u}>{u}</option>
              ))}
            </select>
          </label>
          {!disabled && (
            <button
              type="button"
              onClick={() => onChange(rows.filter((_, n) => n !== i))}
            >
              값 삭제
            </button>
          )}
        </div>
      ))}
      {!disabled && (
        <button
          className="action"
          onClick={() =>
            onChange([
              ...rows,
              valueRow({
                key: '',
                state: 'unknown',
                value: null,
                unit: null,
                evidence_ids: ids,
              }),
            ])
          }
        >
          값 추가
        </button>
      )}
      {disabled && !rows.length && <span>값 없음</span>}
    </fieldset>
  )
}

export function CandidateCard({
  candidate,
  entities,
  peers,
  current,
  comparisonBase,
  canReview,
  busy,
  submit,
  decisionSelected,
  choose,
  ...sourceProps
}: SourceProps & {
  candidate: req.Candidate
  entities: Domain['SceneEntity'][]
  peers: req.Candidate[]
  current: req.Requirement[]
  comparisonBase: string | null
  canReview: boolean
  busy: boolean
  submit: (action: Action, item: req.Requirement, note: string) => void
  decisionSelected: boolean
  choose: (d: req.Decision, selected: boolean) => void
}) {
  const decision = candidate.review,
    proposal = candidate.requirement
  const original = decision?.requirement ?? proposal
  const baseline = {
    ...original,
    target: original.target ?? candidate.target ?? '',
    topic: original.topic ?? candidate.topic ?? '',
  }
  const [item, setItem] = useState(baseline)
  const [rows, setRows] = useState(() => original.values.map(valueRow))
  const [note, setNote] = useState(decision?.note ?? '')
  const gate = candidate.grounding
  const disabled = !canReview || busy
  const rebound =
    !!gate?.rebind_entity_id &&
    item.target === gate.rebind_label &&
    item.scope_entity_ids.length === 1 &&
    item.scope_entity_ids[0] === gate.rebind_entity_id
  const held = !!gate && gate.state !== 'ready' && !rebound
  const measure = proposal.values[0]
  const dirty =
    note !== (decision?.note ?? '') ||
    JSON.stringify({ ...item, values: rows.map(typed) }) !==
      JSON.stringify(baseline)
  useEffect(() => {
    if (decisionSelected && dirty && decision) choose(decision, false)
  }, [decisionSelected, dirty, decision, choose])
  const valid =
    !!item.text.trim() &&
    rows.every(
      (r) =>
        r.value.key.trim() &&
        (r.value.state === 'unknown' ||
          (r.input.trim() &&
            (r.type !== 'number' || Number.isFinite(Number(r.input))))),
    )
  const matched = current.filter(
    (v) =>
      v.target && v.topic && v.target === item.target && v.topic === item.topic,
  )
  const options = [
    ...matched,
    ...current.filter((v) => !matched.includes(v)),
  ].filter((v) => v.status === 'accepted')
  const conflictIds = candidate.conflict_candidate_ids ?? []
  const evidence = [
    ...new Set([
      ...candidate.evidence_ids,
      ...proposal.evidence_ids,
      ...proposal.values.flatMap((v) => v.evidence_ids),
    ]),
  ]
  const { target, topic, ...rest } = item
  const draft = {
    ...rest,
    ...(target.trim() ? { target: target.trim() } : {}),
    ...(topic.trim() ? { topic: topic.trim() } : {}),
    text: item.text.trim(),
    values: rows.map(typed),
  }
  return (
    <article
      className="req-card"
      id={'candidate-' + candidate.requirement_candidate_id}
      data-candidate-id={candidate.requirement_candidate_id}
    >
      <header>
        <h3>{proposal.text}</h3>
        <span className="req-status">
          {decision
            ? actions[decision.action]
            : held
              ? '승인 보류'
              : '검토 대기'}
        </span>
      </header>
      <Citations {...sourceProps} ids={evidence} />
      {gate && (
        <div
          className="req-grounding"
          data-state={held ? gate.state : 'ready'}
          data-testid="grounding"
        >
          <strong>
            {rebound
              ? '검토자 재연결'
              : held
                ? '근거 확인 필요'
                : measure?.key === 'ordered_height_m'
                  ? '발주 관측값'
                  : '근거 대조 완료'}
          </strong>
          <span>
            최초 제안 · {proposal.target} · {proposal.topic} ·{' '}
            {measure?.state === 'known'
              ? String(measure.value) + ' ' + measure.unit
              : '수치 미확인'}
          </span>
          <span>
            {rebound
              ? '선택한 대상 · ' +
                item.target +
                ' (' +
                gate.rebind_entity_id +
                ')'
              : gate.message}
          </span>
          {held && gate.rebind_entity_id && gate.rebind_label && canReview && (
            <button
              type="button"
              className="action"
              disabled={busy}
              onClick={() =>
                setItem({
                  ...item,
                  target: gate.rebind_label!,
                  scope_entity_ids: [gate.rebind_entity_id!],
                })
              }
            >
              {gate.rebind_label} ({gate.rebind_entity_id})에 재연결
            </button>
          )}
          {rebound && !decision && (
            <span>원문과 대조한 검토 사유를 작성한 후 승인하세요.</span>
          )}
          {held && !gate.rebind_entity_id && (
            <span>보류하거나 거절한 뒤 수정된 원문으로 다시 검토하세요.</span>
          )}
        </div>
      )}
      {!!candidate.clarification_questions.length && (
        <div className="req-notice">
          <strong>확인 질문</strong>
          <ul>
            {candidate.clarification_questions.map((q, i) => (
              <li key={i}>{q}</li>
            ))}
          </ul>
        </div>
      )}
      {!!conflictIds.length && (
        <div className="req-notice">
          <strong>추출 당시 충돌 후보</strong>
          <ul>
            {conflictIds.map((id) => (
              <li key={id}>
                <a href={'#candidate-' + id}>
                  {peers.find((c) => c.requirement_candidate_id === id)
                    ?.requirement.text ?? id}
                </a>
              </li>
            ))}
          </ul>
        </div>
      )}
      <fieldset className="req-fields" disabled={disabled || !!gate}>
        <label>
          요구 문장
          <textarea
            aria-label="요구 문장"
            value={item.text}
            onChange={(e) => setItem({ ...item, text: e.target.value })}
          />
        </label>
        <div className="req-inline">
          <label>
            대상
            <input
              aria-label="대상"
              value={item.target}
              onChange={(e) => setItem({ ...item, target: e.target.value })}
            />
          </label>
          <label>
            주제
            <input
              aria-label="주제"
              value={item.topic}
              onChange={(e) => setItem({ ...item, topic: e.target.value })}
            />
          </label>
          <label>
            강도
            <select
              aria-label="강도"
              value={item.strength}
              onChange={(e) =>
                setItem({
                  ...item,
                  strength: e.target.value as req.Requirement['strength'],
                })
              }
            >
              {Object.entries(strengths).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
        </div>
        {entities.length > 0 && (
          <details>
            <summary>적용 범위 · 객체 {item.scope_entity_ids.length}개</summary>
            {entities.map((e) => (
              <label className="req-check" key={e.entity_id}>
                <input
                  type="checkbox"
                  checked={item.scope_entity_ids.includes(e.entity_id)}
                  onChange={(ev) =>
                    setItem({
                      ...item,
                      scope_entity_ids: ev.target.checked
                        ? [...item.scope_entity_ids, e.entity_id]
                        : item.scope_entity_ids.filter(
                            (id) => id !== e.entity_id,
                          ),
                    })
                  }
                />
                {e.label} <code>{e.entity_id}</code>
              </label>
            ))}
          </details>
        )}
        <Values
          rows={rows}
          onChange={setRows}
          disabled={disabled}
          ids={proposal.evidence_ids}
        />
      </fieldset>
      <fieldset className="req-fields" disabled={disabled}>
        {options.length > 0 && (
          <label>
            대체할 기존 요구
            <select
              aria-label="대체할 기존 요구"
              value={item.supersedes_requirement_id ?? ''}
              onChange={(e) =>
                setItem({
                  ...item,
                  supersedes_requirement_id: e.target.value || null,
                })
              }
            >
              <option value="">기존 요구 유지</option>
              {options.map((v) => (
                <option key={v.requirement_id} value={v.requirement_id}>
                  {matched.includes(v) ? '동일 대상·주제 · ' : ''}
                  {v.text}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          검토 사유
          <textarea
            aria-label="검토 사유"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="수정 근거나 보류·거절 사유"
          />
        </label>
      </fieldset>
      {comparisonBase && !held && (
        <CandidateComparison
          project={sourceProps.project}
          base={comparisonBase}
          candidate={candidate}
          draft={draft}
          valid={valid}
          peers={peers}
          current={current}
        />
      )}
      {decision && (
        <p data-testid="candidate-decision">
          {actions[decision.action]} · {decision.reviewer_id} ·{' '}
          {new Date(decision.reviewed_at).toLocaleString('ko-KR')}{' '}
          {decision.note && '· ' + decision.note}
        </p>
      )}
      {canReview && (
        <div className="req-actions">
          {(['approve', 'defer', 'reject'] as const).map((a) => (
            <button
              className={'action ' + (a === 'approve' ? 'primary' : '')}
              key={a}
              disabled={
                busy ||
                !valid ||
                (a === 'approve' && (held || (rebound && !note.trim())))
              }
              onClick={() => submit(a, draft, note.trim())}
            >
              {actions[a]}
            </button>
          ))}
        </div>
      )}
      {canReview && decision?.action === 'approve' && (
        <label className="req-check">
          <input
            type="checkbox"
            data-review-id={decision.review_id}
            checked={decisionSelected}
            disabled={dirty || busy}
            onChange={(e) => choose(decision, e.target.checked)}
          />
          {dirty
            ? '수정 내용을 승인한 뒤 발행할 수 있습니다.'
            : '발행할 승인 요구에 포함'}
        </label>
      )}
      {!!candidate.review_history?.length && (
        <details className="req-review-history">
          <summary>후보 결정 이력 ({candidate.review_history.length})</summary>
          {candidate.review_history.map((d) => (
            <div
              className="req-archive-item"
              key={d.review_id}
              data-decision-id={d.review_id}
            >
              <strong>
                {actions[d.action]} · {d.reviewer_id}
              </strong>{' '}
              <small>{new Date(d.reviewed_at).toLocaleString('ko-KR')}</small>
              <p>{d.note}</p>
              <ReadRequirement {...sourceProps} item={d.requirement} />
            </div>
          ))}
        </details>
      )}
    </article>
  )
}
