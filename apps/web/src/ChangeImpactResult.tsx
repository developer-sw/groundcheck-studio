import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { parameterLabels } from './editing'
import { relations } from './ImpactGraphs'
import {
  impactHistory,
  impactHistoryURL,
  impactRun,
  type ImpactRun,
} from './changeImpactApi'
import { ImpactEvidence } from './ImpactEvidence'
import { fieldURL } from './fieldApi'
import { ImpactMoney, ImpactSchedule } from './ImpactComparison'
import { sceneURL } from './SceneArchive'
import { runFreshness } from './AnalysisResults'
import './change-impact.css'
import { ImpactSummary } from './ImpactSummary'

const statuses = {
  review: '재검토 대상',
  mismatch: '불일치',
  missing: '관련 부재 누락',
  unverified: '미확인',
  match: '일치',
}
const tabs = { relations: '관계와 근거', costs: '비용 비교', schedule: '공정 분석' }
type Tab = keyof typeof tabs
type Focus = (id: string) => void
const operators: Record<string, string> = {
  eq: '=',
  gte: '≥',
  lte: '≤',
  gt: '>',
  lt: '<',
}
function Graph({ run, focus }: { run: ImpactRun; focus?: Focus }) {
  const { graph, project_id: project, pins } = run
  function navigate(id: string) {
    const change = graph.changes.find(
      (c) => c.entity_id === id && c.field === 'existence',
    )
    return (
      <div key={id} className="impact-links">
        <strong>{id}</strong>
        {focus && (!change || change.after !== null) && (
          <button className="action" onClick={() => focus(id)}>
            {id} 후보 2D·3D 선택
          </button>
        )}
        {(!change || change.before !== null) && (
          <a
            href={sceneURL(project, pins.base_scene_revision_id, id)}
            target="_blank"
            rel="noreferrer"
          >
            기준 장면
          </a>
        )}
        {(!change || change.after !== null) && (
          <a
            href={sceneURL(project, pins.candidate_scene_revision_id, id)}
            target="_blank"
            rel="noreferrer"
          >
            후보 장면
          </a>
        )}
      </div>
    )
  }
  return (
    <section data-testid="impact-graph">
      <h4>장면 변경</h4>
      {graph.changes.map((c) => (
        <article className="impact-line" key={c.entity_id + '/' + c.field}>
          <strong>
            {c.label} · {parameterLabels[c.field] ?? c.field}
          </strong>{' '}
          <span>
            {c.before ?? '없음'} → {c.after ?? '없음'} {c.unit}
          </span>
          {navigate(c.entity_id)}
          {(
            [
              ['변경 전 원문', c.before_evidence_ids],
              ['변경 후 원문', c.after_evidence_ids],
            ] as const
          ).map(
            ([label, ids]) =>
              ids.length > 0 && (
                <div key={label} className="impact-links">
                  <small>{label}</small>
                  {ids.map((id) => (
                    <ImpactEvidence key={id} project={project} id={id} />
                  ))}
                </div>
              ),
          )}
        </article>
      ))}
      <h4>연관 대상 ({graph.findings.length})</h4>
      <p>
        {graph.coverage.examined_edges}개 관계 확인 ·{' '}
        {graph.coverage.complete ? '검토 범위 전체 확인' : '미검토 범위 있음'}
      </p>
      {graph.coverage.unreviewed.length > 0 && (
        <p>미검토 대상 · {graph.coverage.unreviewed.join(', ')}</p>
      )}
      {graph.findings.map((f, i) => (
        <details
          key={i}
          className="impact-finding"
          open={f.status === 'mismatch'}
          data-impact-status={f.status}
          data-target-label={f.target_label}
        >
          <summary>
            <strong>{statuses[f.status]}</strong> · {f.target_label} · {f.scope}
          </summary>
          <p>{f.reason}</p>
          {(f.expected !== null || f.observed !== null) && (
            <dl className="impact-values">
              <div>
                <dt>
                  승인 기준{' '}
                  {operators[f.criterion_operator ?? ''] ?? f.criterion_operator}
                </dt>
                <dd>
                  {f.expected ?? '미확인'} {f.unit}
                </dd>
              </div>
              <div>
                <dt>대조값</dt>
                <dd>
                  {f.observed ?? '미확인'} {f.unit}
                </dd>
              </div>
              <div>
                <dt>차이</dt>
                <dd>
                  {f.difference ?? '미확인'} {f.unit}
                </dd>
              </div>
            </dl>
          )}
          {f.quantity !== null && (
            <p>
              수량 · {f.quantity} {f.quantity_unit}
            </p>
          )}
          {f.paths.map((p, j) => (
            <p key={j} className="impact-path">
              {p.source_entity_id} ·{' '}
              {parameterLabels[p.source_field] ?? p.source_field}
              {p.steps.map((s) => (
                <span key={s.edge_id} title={s.edge_id}>
                  {' '}
                  → {relations[s.relation_type]} ·{' '}
                  {s.to_ref.id === f.target.id &&
                  s.to_ref.version_id === f.target.version_id &&
                  s.to_ref.kind === f.target.kind
                    ? f.target_label
                    : s.to_ref.id}
                </span>
              ))}
            </p>
          ))}
          {f.entity_ids.map(navigate)}
          <div className="impact-links">
            {f.evidence.map((pin) => (
              <ImpactEvidence
                key={pin.evidence_id}
                project={project}
                id={pin.evidence_id}
                version={pin.source_version_id}
              />
            ))}
          </div>
          <p>{f.next_action}</p>
        </details>
      ))}
    </section>
  )
}
export function ChangeImpactResult({
  run,
  focus,
}: {
  run: ImpactRun
  focus?: Focus
}) {
  const [tab, setTab] = useState<Tab>('relations')
  const fieldRequest = new URLSearchParams(location.search).get('fieldRequest')
  return (
    <div
      className="change-impact-result"
      data-testid="change-impact-result"
      data-run-id={run.run_id}
      data-freshness={run.freshness}
    >
      <header>
        <strong>{runFreshness[run.freshness]}</strong> ·{' '}
        {new Date(run.created_at).toLocaleString('ko-KR')} · {run.fingerprint.engine}{' '}
        {run.fingerprint.engine_version}
      </header>
      <ImpactSummary run={run}/>
      <nav className="impact-tabs" aria-label="분석 결과">
        {(Object.entries(tabs) as [Tab, string][]).map(([k, v]) => (
          <button
            type="button"
            key={k}
            onClick={() => setTab(k)}
            aria-pressed={tab === k}
          >
            {v}
          </button>
        ))}
      </nav>
      {tab === 'relations' ? (
        <Graph run={run} focus={focus} />
      ) : tab === 'costs' ? (
        <ImpactMoney run={run} />
      ) : (
        <ImpactSchedule run={run} />
      )}
      <details>
        <summary>계산에 고정한 버전</summary>
        <dl className="impact-pins">
          {Object.entries(run.pins).map(([key, value]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{typeof value === 'object' ? JSON.stringify(value) : value}</dd>
            </div>
          ))}
        </dl>
        <p>입력 해시 · {run.fingerprint.input_sha256}</p>
      </details>
      {focus && fieldRequest && <p><a href={fieldURL(run.project_id, fieldRequest)+'&impactRun='+encodeURIComponent(run.run_id)}>현장 요청에 이 영향 분석 연결</a></p>}
      {focus && (
        <a
          href={impactHistoryURL(run.project_id, run.run_id)}
          target="_blank"
          rel="noreferrer"
        >
          이 분석 이력 열기
        </a>
      )}
    </div>
  )
}
export function ChangeImpactHistory({
  project,
  branchVersion,
}: {
  project: string
  branchVersion: number
}) {
  const [selection, select] = useState(
    () => new URLSearchParams(location.search).get('impactRun') ?? '',
  )
  const list = useQuery({
    queryKey: ['change-impact-history', project, branchVersion],
    queryFn: () => impactHistory(project),
    retry: false,
  })
  const id = selection || list.data?.[0]?.run_id
  const selected = useQuery({
    queryKey: ['change-impact-history-detail', project, id, branchVersion],
    queryFn: () => impactRun(project, id!),
    enabled: !!id,
    retry: false,
  })
  const failure = list.error ?? selected.error
  return (
    <section>
      <h2>변경 영향 이력</h2>
      {list.data?.length === 0 && !selection && (
        <p>
          저장된 분석이 없습니다. 배치 스튜디오에서 변경 제안을 미리보고 영향을
          분석하세요.
        </p>
      )}
      {list.data && list.data.length > 0 && (
        <label>
          조회할 영향 분석
          <select
            value={id}
            onChange={(e) => {
              select(e.target.value)
              history.replaceState(
                null,
                '',
                impactHistoryURL(project, e.target.value),
              )
            }}
          >
            {list.data.map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {new Date(r.created_at).toLocaleString('ko-KR')} ·{' '}
                {runFreshness[r.freshness]} · {r.run_id}
              </option>
            ))}
          </select>
        </label>
      )}
      {(list.isPending || (id && selected.isPending)) && (
        <p role="status">분석 이력 조회 중…</p>
      )}
      {failure && <p role="alert">{failure.message}</p>}
      {selected.data && (
        <ChangeImpactResult key={selected.data.run_id} run={selected.data} />
      )}
    </section>
  )
}
