import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { api, evidence, read, type Studio } from './api'
import { useQuery } from '@tanstack/react-query'
import {
  createGraph,
  publishGraph,
  reviewGraph,
  type ImpactWorkspace,
} from './impactApi'
import { sourcesURL } from './SourcesScreen'

export type Action = (work: () => Promise<void>) => void
export type PanelProps = {
  studio: Studio
  data: ImpactWorkspace
  act: Action
  busy: boolean
  write: boolean
  review: boolean
}
export const relations = {
  requires_review: '연관 재검토',
  paired_spec: '대응 규격',
  quantity_link: '수량 근거',
  procurement_link: '발주 연결',
  located_in: '소속 구역',
}
export const statuses = {
  candidate: '미확정',
  verified: '검수 확인',
  rejected: '반려',
}
type Ref = Domain['DependencyRef']
type Edge = Domain['DependencyEdgeInput']
function refKey(r: Ref) {
  return [r.kind, r.version_id, r.id].join('/')
}
export function PinLink({
  project,
  pin,
}: {
  project: string
  pin: Domain['SourcePin']
}) {
  return (
    <a
      href={sourcesURL(project, pin.source_version_id, pin.evidence_id)}
      target="_blank"
      rel="noreferrer"
    >
      {pin.evidence_id}
    </a>
  )
}
function GraphForm({
  studio,
  data,
  busy,
  act,
  choose,
}: PanelProps & { choose: (id: string) => void }) {
  const [edges, setEdges] = useState<Edge[]>([])
  const [from, setFrom] = useState(''),
    [to, setTo] = useState('')
  const [fromAnchor, setFromAnchor] = useState(''),
    [toAnchor, setToAnchor] = useState('')
  const [relation, setRelation] = useState<Edge['relation_type']>('requires_review')
  const [trigger, setTrigger] = useState(''),
    [scope, setScope] = useState(''),
    [anchor, setAnchor] = useState('')
  const [requirement, setRequirement] = useState(''),
    [rule, setRule] = useState('')
  const ctx = studio.context,
    project = ctx.project_id
  const standards = useQuery({
    queryKey: [
      'graph-standards',
      project,
      ctx.requirement_set_version_id,
      ctx.rule_pack_version_id,
    ],
    queryFn: () =>
      Promise.all([
        api
          .GET(
            '/projects/{project_id}/requirement-sets/{requirement_set_version_id}',
            {
              params: {
                path: {
                  project_id: project,
                  requirement_set_version_id: ctx.requirement_set_version_id,
                },
              },
            },
          )
          .then(read),
        api
          .GET('/projects/{project_id}/rule-packs/{rule_pack_version_id}', {
            params: {
              path: {
                project_id: project,
                rule_pack_version_id: ctx.rule_pack_version_id,
              },
            },
          })
          .then(read),
      ]),
    staleTime: Infinity,
  })
  const refs = new Map<string, { ref: Ref; label: string }>()
  function addRef(ref: Ref, label: string) {
    refs.set(refKey(ref), { ref, label })
  }
  for (const e of studio.scene.entities)
    addRef(
      { kind: 'scene_entity', id: e.entity_id, version_id: ctx.scene_revision_id },
      e.label + ' · ' + e.entity_id,
    )
  for (const c of studio.catalog.items)
    addRef(
      {
        kind: 'catalog_item',
        id: c.catalog_item_id,
        version_id: ctx.catalog_version_id,
      },
      '카탈로그 · ' + c.catalog_item_id,
    )
  for (const g of data.graphs.filter(
    (g) => g.review_context_id === ctx.review_context_id,
  ))
    for (const e of g.edges) {
      for (const ref of [e.from_ref, e.to_ref])
        if (!refs.has(refKey(ref))) addRef(ref, ref.kind + ' · ' + ref.id)
    }
  for (const req of standards.data?.[0].requirements ?? [])
    addRef(
      {
        kind: 'requirement',
        id: req.requirement_id,
        version_id: ctx.requirement_set_version_id,
      },
      '요구 · ' + req.requirement_id,
    )
  for (const rule of standards.data?.[1].rules ?? [])
    addRef(
      { kind: 'rule', id: rule.rule_id, version_id: ctx.rule_pack_version_id },
      '규칙 · ' + rule.rule_id,
    )
  async function resolveTarget(choice: string, id: string): Promise<Ref> {
    if (choice === 'document_row' || choice === 'procurement_item') {
      const a = await evidence(project, id.trim())
      if (
        a.source.kind !== 'csv' ||
        !['csv_cell', 'csv_row'].includes(a.anchor.locator_type)
      )
        throw Error('CSV 행 또는 셀의 원문 근거를 선택하세요.')
      return {
        kind: choice,
        id: a.anchor.evidence_id,
        version_id: a.source.source_version_id,
      }
    }
    const entry = refs.get(choice)
    if (!entry) throw Error('관계 대상을 선택하세요.')
    return entry.ref
  }
  const options = [...refs].map(([key, { label }]) => (
    <option key={key} value={key}>
      {label}
    </option>
  ))
  return (
    <details className="impact-editor">
      <summary>관계 후보 입력</summary>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          act(async () => {
            const a = await evidence(project, anchor.trim())
            const [fromRef, toRef] = await Promise.all([
              resolveTarget(from, fromAnchor),
              resolveTarget(to, toAnchor),
            ])
            const split = (v: string) =>
              v
                .split(',')
                .map((s) => s.trim())
                .filter(Boolean)
            setEdges((old) => [
              ...old,
              {
                edge_id: crypto.randomUUID(),
                from_ref: fromRef,
                to_ref: toRef,
                trigger_fields: split(trigger),
                relation_type: relation,
                scope: scope.trim(),
                requirement_ids: split(requirement),
                rule_ids: split(rule),
                evidence: [
                  {
                    evidence_id: a.anchor.evidence_id,
                    source_version_id: a.source.source_version_id,
                    source_sha256: a.source.sha256,
                  },
                ],
              },
            ])
          })
        }}
      >
        <label>
          출발 대상
          <select
            aria-label="출발 대상"
            required
            value={from}
            onChange={(e) => setFrom(e.target.value)}
          >
            <option value="">선택</option>
            {options}
            <option value="document_row">다른 CSV 문서 행·셀</option>
            <option value="procurement_item">다른 발주 내역 행·셀</option>
          </select>
        </label>
        {['document_row', 'procurement_item'].includes(from) && (
          <label>
            출발 원문 근거 ID
            <input
              required
              value={fromAnchor}
              onChange={(e) => setFromAnchor(e.target.value)}
            />
          </label>
        )}
        <label>
          도착 대상
          <select
            aria-label="도착 대상"
            required
            value={to}
            onChange={(e) => setTo(e.target.value)}
          >
            <option value="">선택</option>
            {options}
            <option value="document_row">다른 CSV 문서 행·셀</option>
            <option value="procurement_item">다른 발주 내역 행·셀</option>
          </select>
        </label>
        {['document_row', 'procurement_item'].includes(to) && (
          <label>
            도착 원문 근거 ID
            <input
              required
              value={toAnchor}
              onChange={(e) => setToAnchor(e.target.value)}
            />
          </label>
        )}
        <label>
          관계 유형
          <select
            aria-label="관계 유형"
            value={relation}
            onChange={(e) => setRelation(e.target.value as Edge['relation_type'])}
          >
            {Object.entries(relations).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label>
          변경 속성
          <input
            required
            placeholder="예: root_collar_diameter_cm"
            value={trigger}
            onChange={(e) => setTrigger(e.target.value)}
          />
        </label>
        <label>
          적용 범위
          <input required value={scope} onChange={(e) => setScope(e.target.value)} />
        </label>
        <label>
          원문 근거 ID
          <input
            required
            list="impact-pins"
            value={anchor}
            onChange={(e) => setAnchor(e.target.value)}
          />
        </label>
        <label>
          연결 요구 ID (선택)
          <input
            value={requirement}
            onChange={(e) => setRequirement(e.target.value)}
          />
        </label>
        <label>
          연결 규칙 ID (선택)
          <input value={rule} onChange={(e) => setRule(e.target.value)} />
        </label>
        <button disabled={busy}>입력 목록에 추가</button>
      </form>
      {edges.length > 0 && (
        <>
          <ul>
            {edges.map((e) => (
              <li key={e.edge_id}>
                {e.from_ref.id} → {e.to_ref.id} · {relations[e.relation_type]}{' '}
                <button
                  onClick={() =>
                    setEdges(edges.filter((i) => i.edge_id !== e.edge_id))
                  }
                >
                  제외
                </button>
              </li>
            ))}
          </ul>
          <button
            disabled={busy}
            onClick={() =>
              act(async () => {
                const g = await createGraph(project, {
                  graph_version_id: crypto.randomUUID(),
                  review_context_id: ctx.review_context_id,
                  source_manifest_version_id: ctx.source_manifest_version_id,
                  edges,
                })
                setEdges([])
                choose(g.graph_version_id)
              })
            }
          >
            후보 그래프 저장
          </button>
        </>
      )}
    </details>
  )
}

export function GraphPanel(props: PanelProps) {
  const { data, studio, act, busy, review } = props,
    project = studio.project.project_id
  const [chosen, setChosen] = useState('')
  const graph =
    data.graphs.find((g) => g.graph_version_id === chosen) ??
    data.graphs.find((g) => g.status === 'draft') ??
    data.graphs[0]
  return (
    <section>
      <h2>관계 그래프</h2>
      {props.write && <GraphForm {...props} choose={setChosen} />}
      {graph ? (
        <>
          <label>
            그래프 버전
            <select
              value={graph.graph_version_id}
              onChange={(e) => setChosen(e.target.value)}
            >
              {data.graphs.map((g) => (
                <option key={g.graph_version_id} value={g.graph_version_id}>
                  {g.status === 'published' ? '발행' : '검수본'} ·{' '}
                  {g.graph_version_id}
                </option>
              ))}
            </select>
          </label>
          <p>
            검토 맥락 <code>{graph.review_context_id}</code> · 원본 매니페스트{' '}
            <code>{graph.source_manifest_version_id}</code>
          </p>
          <div className="impact-table">
            <table>
              <thead>
                <tr>
                  <th>출발 → 도착</th>
                  <th>관계와 적용 범위</th>
                  <th>원문</th>
                  <th>검수</th>
                </tr>
              </thead>
              <tbody>
                {graph.edges.map((e) => (
                  <tr key={e.edge_id}>
                    <td>
                      <strong>{e.from_ref.id}</strong> → {e.to_ref.id}
                      <small>
                        {e.from_ref.kind} → {e.to_ref.kind}
                      </small>
                    </td>
                    <td>
                      {relations[e.relation_type]} · {e.scope}
                      <small>변경 속성 {e.trigger_fields.join(', ')}</small>
                    </td>
                    <td>
                      {e.evidence.map((pin, i) => (
                        <div key={i}>
                          <PinLink project={project} pin={pin} />
                        </div>
                      ))}
                    </td>
                    <td>
                      {statuses[e.review_status]}
                      <small>
                        {e.reviewer} {e.reviewed_at}
                      </small>
                      {review &&
                        graph.status === 'draft' &&
                        e.review_status === 'candidate' &&
                        (['verified', 'rejected'] as const).map((status) => (
                          <button
                            key={status}
                            disabled={busy}
                            onClick={() =>
                              act(async () => {
                                const g = await reviewGraph(
                                  project,
                                  graph.graph_version_id,
                                  {
                                    graph_version_id: crypto.randomUUID(),
                                    decisions: [
                                      { edge_id: e.edge_id, review_status: status },
                                    ],
                                  },
                                )
                                setChosen(g.graph_version_id)
                              })
                            }
                          >
                            {status === 'verified' ? '관계 확인' : '관계 반려'}
                          </button>
                        ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {review && graph.status === 'draft' && (
            <button
              className="action primary"
              disabled={
                busy || !graph.edges.some((e) => e.review_status === 'verified')
              }
              onClick={() =>
                act(async () => {
                  const g = await publishGraph(project, graph.graph_version_id)
                  setChosen(g.graph_version_id)
                })
              }
            >
              확인된 관계만 발행
            </button>
          )}
        </>
      ) : (
        <p>등록한 그래프가 없습니다.</p>
      )}
    </section>
  )
}
