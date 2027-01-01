import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, read, type Studio } from './api'
import { workspaceURL } from './WorkspaceShell'
import { useUI } from './model'
import { InspectionOriginal, type Reading } from './InspectionOriginal'
import { FixedDocument } from './FixedDocument'
import {
  record,
  useInspections,
  height,
  signed,
  priority,
  historyKey,
  type Command,
  type Decision,
  type Item,
  type Run,
  type Role,
} from './inspectionApi'
import './inspection.css'

const titles = {
  approval: '승인 기준',
  order: '발주서',
  quantity: '준공 수량표',
  drawing: '준공도',
  relation: '지주 명세',
}
const state = {
  unknown: '자료 부족',
  match: '일치',
  mismatch: '불일치',
  conflict: '자료 충돌',
}
const decisions = { approve: '승인', hold: '보류', reject: '반려' }
const list: Role[] = ['order', 'quantity', 'drawing']
type Link = { label: string; value: Reading }

function issue(item: Item) {
  if (item.ab_state === 'unknown' && item.order_state !== 'mismatch')
    return (
      <strong>
        {item.label} {item.entity_id} ·{' '}
        {item.quantity.reason || item.drawing.reason || '승인 근거 확인 필요'}
      </strong>
    )
  const target =
    item.ab_state === 'conflict' ||
    (item.order_state === 'match' && item.ab_state === 'mismatch')
      ? 'drawing'
      : 'order'
  return (
    <strong>
      {item.label} {item.entity_id} · 승인 {height(item.approval)} /{' '}
      {target === 'order' ? '발주' : '준공도'} {height(item[target])} ·{' '}
      {signed(item[target].delta_mm)}
    </strong>
  )
}
export function InspectionSummary({
  project,
  branch,
  context,
}: {
  project: string
  branch: string
  context: string
}) {
  const { data: h, isError, refetch } = useInspections(project, branch, context)
  if (isError)
    return (
      <button onClick={() => refetch()}>발주·준공 검사 내역 다시 읽기</button>
    )
  if (!h?.enabled) return null
  const last = h.runs.at(-1),
    item = last && priority(last.items)[0]
  const actual = last?.review_context_id === context && h.current
  const resolved = h.decisions.filter(
    (d) => d.run_id === last?.run_id && d.entity_id === item?.entity_id,
  )
  const extra: Record<string, string> = {
    inspection: actual && last ? last.run_id : 'current',
  }
  if (item) extra.entity = item.entity_id
  const pending = h.pending
    ? '정정 자료 재검사'
    : h.design_receipt
      ? '저장 설계 검사'
      : '설계 적용 대기'
  return (
    <section className="ins-summary">
      <div>
        <span className="gc-eyebrow">
          발주 · 준공{' '}
          {actual && item
            ? ' / ' + state[item.order_state] + ' · ' + state[item.ab_state]
            : ''}
        </span>
        {actual && item ? issue(item) : <strong>{pending}</strong>}
        {actual &&
          resolved.map((d) => (
            <span key={d.decision_id}>
              {d.scope === 'order' ? '발주' : '준공'} {decisions[d.action]} ·{' '}
              {d.reason}
            </span>
          ))}
        <span>
          {!actual
            ? h.pending
              ? '이전 결과는 정정 전 판본입니다.'
              : '저장된 설계와 승인 원문을 기준으로 대조합니다.'
            : item?.ab_state === 'conflict'
              ? '준공표와 도면의 높이가 다릅니다. 두 원문을 확인하세요.'
              : item?.order_state === 'mismatch'
                ? '승인 문장과 발주 행을 대조하고 정정 여부를 판단하세요.'
                : '미확인 항목과 처리 이력을 개별 확인하세요.'}
        </span>
      </div>
      <a
        className="gc-primary"
        data-testid="inspection-open"
        href={workspaceURL(project, 'studio', branch, extra)}
      >
        검토 열기 →
      </a>
    </section>
  )
}

function Verdict({
  item,
  scope,
  previous,
  locked,
  submit,
}: {
  item: Item
  scope: Decision['scope']
  previous?: Decision
  locked: boolean
  submit: (c: Command) => void
}) {
  const [reason, set] = useState('')
  const outcome = scope === 'order' ? item.order_state : item.ab_state
  return (
    <div className="ins-verdict" data-state={outcome}>
      <div>
        <b>{scope === 'order' ? '발주' : '준공'} 판단</b>{' '}
        <em>{state[outcome]}</em>
      </div>
      {previous ? (
        <p data-testid={'inspection-decision-' + scope}>
          <b>
            {decisions[previous.action]} · {previous.actor}
          </b>{' '}
          {previous.reason}{' '}
          <small>{new Date(previous.created_at).toLocaleString('ko-KR')}</small>
        </p>
      ) : locked ? (
        <span>미처리 · 읽기 전용</span>
      ) : (
        <>
          <input
            type="text"
            maxLength={2000}
            data-testid={'inspection-reason-' + scope}
            aria-label={(scope === 'order' ? '발주' : '준공') + ' 검토 사유'}
            value={reason}
            onChange={(e) => set(e.target.value)}
            placeholder="보류·반려 사유 필수"
          />
          <div>
            {(['hold', 'reject', 'approve'] as const).map((action) => (
              <button
                key={action}
                disabled={
                  action === 'approve' ? outcome !== 'match' : !reason.trim()
                }
                data-testid={'inspection-' + scope + '-' + action}
                onClick={() =>
                  submit({
                    action: 'decide',
                    entity_id: item.entity_id,
                    scope,
                    decision: action,
                    reason,
                  })
                }
              >
                {decisions[action]}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  )
}

function ItemPanel({
  project,
  run,
  item,
  show,
  focus,
}: {
  project: string
  run: Run
  item: Item
  show: (links: Link[]) => void
  focus: (id: string) => void
}) {
  const { tree_id: tree, entity_id: id } = item
  const pair = (keys: ('approval' | Role)[]) =>
    show(keys.map((k) => ({ label: titles[k], value: item[k] })))
  const mismatch = item.ab_state === 'conflict'
  return (
    <>
      <div className="ins-heading">
        <div>
          <h2>
            {item.label} {id}
          </h2>
          <span>높이 · 대조 자료에서 승인 높이를 뺀 값</span>
        </div>
        <div>
          <button onClick={() => focus(id)}>선택 위치 {id}</button>{' '}
          {tree && (
            <button onClick={() => focus(tree)}>연결 수목 {tree}</button>
          )}
        </div>
      </div>
      <div className="ins-readings">
        {(['approval', ...list] as const).map((key) => {
          const v = item[key]
          return (
            <button
              key={key}
              data-testid={'inspection-' + key}
              disabled={!v.evidence_id}
              data-evidence-id={v.evidence_id}
              data-source-version-id={v.source_version_id}
              data-mm={v.mm}
              data-delta-mm={v.delta_mm}
              data-state={
                v.reason
                  ? 'unknown'
                  : key === 'approval'
                    ? 'base'
                    : v.delta_mm === '0'
                      ? 'match'
                      : 'mismatch'
              }
              onClick={() => pair([key])}
            >
              <span>
                {titles[key]} {v.evidence_id ? '↗' : ''}
              </span>
              <b>{height(v)}</b>
              <em>
                {v.reason ||
                  (key === 'approval' ? v.mm + 'mm 기준' : signed(v.delta_mm))}
              </em>
              <small>
                {v.row_key || v.name} ·{' '}
                {v.page ? v.page + '쪽' : v.locator || '근거 없음'}
              </small>
            </button>
          )
        })}
      </div>
      <div className="ins-actions">
        <button
          data-testid="inspection-pair"
          disabled={!item.approval.evidence_id || !item.order.evidence_id}
          onClick={() => pair(['approval', 'order'])}
        >
          승인·발주 원문 대조
        </button>
        <button
          data-testid="inspection-completion-pair"
          disabled={!item.quantity.evidence_id || !item.drawing.evidence_id}
          onClick={() => pair(['quantity', 'drawing'])}
        >
          준공표·도면 대조
        </button>
        {item.relation && (
          <button
            data-testid="inspection-relation"
            onClick={() =>
              show([{ label: titles.relation, value: item.relation! }])
            }
          >
            지주 명세 ↗
          </button>
        )}
        {item.references.map((v) => (
          <button
            key={v.evidence_id}
            onClick={() => show([{ label: '상세도', value: v }])}
          >
            상세도 #{v.locator}
          </button>
        ))}
      </div>
      {mismatch && (
        <p role="alert" className="ins-warning">
          준공 근거 충돌 · 수량표 {signed(item.quantity.delta_mm)} / 준공도{' '}
          {signed(item.drawing.delta_mm)}. 정정 전에는 승인할 수 없습니다.
        </p>
      )}
      {run.impact_run_id && (
        <details className="ins-impact">
          <summary>설계 적용 당시 변경 영향과 비용 가정</summary>
          <p>
            합성 비교 · 정정 후 지출을 뜻하지 않습니다. 같은 차이를 문서별로
            합산하지 않습니다.
          </p>
          <Impact project={project} id={run.impact_run_id} />
        </details>
      )}
    </>
  )
}

function Impact({ project, id }: { project: string; id: string }) {
  const result = useQuery({
    queryKey: ['inspection-impact', project, id],
    queryFn: () =>
      api
        .GET('/projects/{project_id}/change-impact-runs/{run_id}', {
          params: { path: { project_id: project, run_id: id } },
        })
        .then(read),
  })
  const e = result.data?.economics
  return e ? (
    <p>
      지연 추가 {e.late.total ?? '미산정'} · 조기 추가{' '}
      {e.early.total ?? '미산정'} · 잠재 회피{' '}
      {e.potential_avoidance ?? '미산정'} · 정상 설계 변경{' '}
      {e.normal_change ?? '미산정'} (원)
    </p>
  ) : (
    <p>{result.error?.message || '비교 자료 조회 중'}</p>
  )
}

export function InspectionDesk({
  data,
  blocked,
}: {
  data: Studio
  blocked: boolean
}) {
  const project = data.project.project_id,
    branch = data.branch.branch_id,
    context = data.branch.active_review_context_id
  const { selected, select } = useUI()
  const query = useInspections(project, branch, context),
    cache = useQueryClient()
  const h = query.data,
    latest = h?.runs.at(-1)
  const current = latest?.review_context_id === context && h?.current
  const [version, versionTo] = useState<string | null>(() =>
    new URLSearchParams(location.search).get('inspection'),
  )
  const [active, setActive] = useState<string | null>(() =>
    new URLSearchParams(location.search).get('entity'),
  )
  const [source, show] = useState<Link[]>([])
  const [progress, setProgress] = useState('')
  const [busy, working] = useState(false),
    [error, fail] = useState(''),
    [unsafe, freeze] = useState(false)
  const [synthetic, markSynthetic] = useState(false)
  const ref = useRef<HTMLDialogElement>(null),
    inflight = useRef(false),
    trigger = useRef<HTMLButtonElement>(null)
  const run =
    version === 'current' ? latest : h?.runs.find((r) => r.run_id === version)
  const items = priority(run?.items || [])
  const item =
    items.find(
      (i) => i.entity_id === active || (active && i.tree_id === active),
    ) ?? items[0]
  const canAct =
    !!h?.current &&
    !blocked &&
    !busy &&
    !unsafe &&
    !query.isError &&
    !data.project.archived &&
    !data.branch.is_evaluated
  const canWrite = canAct && ['owner', 'editor'].includes(data.membership.role)
  const viewingPast = !!run && (!current || run !== latest)
  const open = !!h?.enabled && !!version
  const history = h?.decisions.filter((d) => d.run_id === run?.run_id) ?? []
  function navigate(id: string | null, target?: string) {
    const url = new URL(location.href)
    if (id) url.searchParams.set('inspection', id)
    else url.searchParams.delete('inspection')
    if (target) url.searchParams.set('entity', target)
    window.history.replaceState(window.history.state, '', url)
    versionTo(id)
    show([])
    if (target) {
      setActive(target)
      select(target)
    }
  }
  useEffect(() => {
    if (!open) return
    const el = ref.current!
    el.showModal()
    return () => {
      el.close()
      trigger.current?.focus()
    }
  }, [open])
  useEffect(() => {
    const pop = () => {
      show([])
      versionTo(new URLSearchParams(location.search).get('inspection'))
    }
    window.addEventListener('popstate', pop)
    return () => window.removeEventListener('popstate', pop)
  }, [])
  if (!h?.enabled) return null
  async function submit(command: Command) {
    if (!h || !canAct || inflight.current) return
    inflight.current = true
    setProgress('저장된 판본과 원본을 확인하고 있습니다…')
    working(true)
    fail('')
    let saved = false
    try {
      const key = historyKey(project, branch, context)
      await cache.cancelQueries({ queryKey: key })
      const next = await record(project, h, command, setProgress)
      saved = true
      const cid = next.branch.active_review_context_id
      cache.setQueryData(historyKey(project, branch, cid), next)
      if (cid !== context) {
        await Promise.all(
          ['studio', 'workspace-version'].map((name) =>
            cache.invalidateQueries(
              { queryKey: [name, project, branch] },
              { throwOnError: true },
            ),
          ),
        )
      }
      navigate(
        'current',
        item?.entity_id ??
          priority(next.runs.at(-1)?.items ?? [])[0]?.entity_id,
      )
    } catch (ex) {
      freeze(true)
      fail(
        (saved ? '저장 후 다시 읽지 못했습니다. ' : '') + (ex as Error).message,
      )
    } finally {
      working(false)
      inflight.current = false
    }
  }
  function focus(id: string) {
    navigate(null, id)
  }
  return (
    <>
      <button
        className="action"
        data-testid="inspection-launch"
        ref={trigger}
        disabled={blocked}
        onClick={() => {
          setActive(selected)
          navigate('current')
        }}
      >
        발주·준공 검토
      </button>
      {open && (
        <dialog
          aria-label="발주·준공 검토"
          className="ins ins-desk"
          ref={ref}
          onCancel={(e) => {
            e.preventDefault()
            if (e.target === e.currentTarget && !busy) navigate(null)
          }}
        >
          <header>
            <div>
              <h2>발주·준공 검토</h2>
              <span>
                {data.branch.name} · 저장 v{data.branch.branch_version} ·{' '}
                {project.slice(0, 8)}
              </span>
            </div>
            <button
              data-testid="inspection-close"
              disabled={busy}
              onClick={() => navigate(null)}
            >
              장면으로 돌아가기
            </button>
          </header>
          <div className="ins-scroll">
            {busy && <p role="status">{progress}</p>}
            {(error || query.isError || !h.current) && (
              <p className="ins-warning" role="alert">
                {error || query.error?.message || '더 최신인 설계가 있습니다.'}{' '}
                <button onClick={() => location.reload()}>
                  최신 상태 다시 열기
                </button>
              </p>
            )}
            {!current && (
              <section className="ins-pending">
                <div>
                  <b>
                    {h.pending
                      ? '정정 자료 반입 완료 · 아래는 이전 검사'
                      : h.design_receipt
                        ? '승인된 설계 · 검사 대기'
                        : '현재 분기에서 설계 적용이 필요합니다'}
                  </b>
                  <p>
                    {h.pending
                      ? '새 문서를 대조한 후 판단할 수 있습니다.'
                      : h.design_receipt
                        ? '발주서와 준공 두 자료를 승인 근거와 대조합니다.'
                        : '변경 영향에서 후보를 검토하고 설계를 저장하세요.'}
                  </p>
                </div>
                <button
                  className="ins-primary"
                  data-testid="inspection-run"
                  disabled={!h.design_receipt || !canWrite}
                  onClick={() => submit({ action: 'inspect' })}
                >
                  {h.runs.length ? '다시 검사' : '원문 검사 시작'}
                </button>
              </section>
            )}
            {h.runs.length > 0 && (
              <nav aria-label="검사 이력">
                {h.runs.map((v, i) => (
                  <button
                    key={v.run_id}
                    aria-pressed={v === run}
                    disabled={busy}
                    data-testid={'inspection-version-' + v.run_id}
                    onClick={() => navigate(v.run_id)}
                  >
                    검사 {i + 1} · {v.run_id.slice(0, 6)}{' '}
                    {v === latest && current ? '현재' : '과거'}
                  </button>
                ))}
              </nav>
            )}
            {version !== 'current' && !run && (
              <p role="alert">
                이 분기의 검사 이력에서 해당 판본을 선택하세요.
              </p>
            )}
            {run && item && (
              <div
                className="ins-body"
                data-testid="inspection-view"
                data-entity-id={item.entity_id}
                data-run-id={run.run_id}
                data-context-id={run.review_context_id}
                data-receipt-id={run.design_receipt.receipt_id}
                data-scene-id={run.scene_revision_id}
                data-order-state={item.order_state}
                data-ab-state={item.ab_state}
              >
                <aside>
                  <h3>검사 대상 {items.length}</h3>
                  {items.map((i) => (
                    <button
                      key={i.entity_id}
                      data-testid={'inspection-entity-' + i.entity_id}
                      aria-pressed={i === item}
                      disabled={busy}
                      onClick={() => navigate(run.run_id, i.entity_id)}
                    >
                      <b>{i.entity_id}</b> {i.label}
                      <small>
                        발주 {state[i.order_state]} · 준공 {state[i.ab_state]}
                      </small>
                    </button>
                  ))}
                  <small>
                    준공 충돌, 발주 차이, 준공 차이, 자료 부족, 일치 순입니다.
                    같은 순위는 객체 ID로 정렬합니다.
                  </small>
                </aside>
                <div className="ins-detail">
                  {viewingPast && (
                    <strong className="ins-past">과거 검사 · 읽기 전용</strong>
                  )}
                  <ItemPanel
                    item={item}
                    project={project}
                    run={run}
                    show={show}
                    focus={focus}
                  />
                  <div className="ins-decide">
                    {(['order', 'completion'] as const).map((scope) => (
                      <Verdict
                        key={[run.run_id, item.entity_id, scope].join(':')}
                        scope={scope}
                        previous={history.find(
                          (d) =>
                            d.entity_id === item.entity_id && d.scope === scope,
                        )}
                        item={item}
                        submit={submit}
                        locked={
                          viewingPast ||
                          !canAct ||
                          !['owner', 'reviewer'].includes(data.membership.role)
                        }
                      />
                    ))}
                  </div>
                  <div className="ins-tools">
                    <div>
                      <b>
                        검사 {run.run_id.slice(0, 8)} ·{' '}
                        {viewingPast ? '당시' : '현재'} 기록
                      </b>
                      <small>
                        한 항목의 일치는 전체 준공 승인을 뜻하지 않습니다.
                      </small>
                    </div>
                    <FixedDocument
                      project={project}
                      branch={branch}
                      context={run.review_context_id}
                      prefix="inspection"
                      selection={{
                        inspection_report: {
                          run_id: run.run_id,
                          decision_ids: history
                            .map((d) => d.decision_id)
                            .sort(),
                        },
                      }}
                    />
                  </div>
                  {!viewingPast && canWrite && (
                    <div className="ins-replace">
                      <label>
                        <input
                          type="checkbox"
                          checked={synthetic}
                          onChange={(e) => markSynthetic(e.target.checked)}
                        />
                        합성 자료
                      </label>
                      {list.map((role) => (
                        <label key={role}>
                          {titles[role]} 정정
                          <input
                            data-testid={'inspection-file-' + role}
                            type="file"
                            accept={role === 'drawing' ? '.dxf' : '.csv'}
                            onChange={(e) => {
                              const file = e.target.files?.[0]
                              e.target.value = ''
                              if (file)
                                void submit({
                                  action: 'replace',
                                  role,
                                  file,
                                  synthetic,
                                })
                            }}
                          />
                        </label>
                      ))}
                    </div>
                  )}
                  <details>
                    <summary>판본·적용 영수증</summary>
                    <code>
                      장면 {run.scene_revision_id}
                      <br />
                      검토 {run.review_context_id}
                      <br />
                      검사 {run.run_id} · {run.actor} · {run.created_at}
                      <br />
                      설계 적용 {run.design_receipt.receipt_id}
                    </code>
                  </details>
                </div>
              </div>
            )}
          </div>
          {source.length > 0 && (
            <InspectionOriginal
              project={project}
              links={source}
              close={() => show([])}
            />
          )}
        </dialog>
      )}
    </>
  )
}
