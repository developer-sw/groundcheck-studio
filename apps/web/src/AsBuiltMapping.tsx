import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import type { Studio } from './api'
import { api, read } from './api'
import { sources, jobs, candidates, allPages } from './sourceApi'
import { sourcesURL } from './SourcesScreen'
import { ImpactEvidence } from './ImpactEvidence'
import { publishMapping } from './asBuiltApi'

type Entry = Domain['AsBuiltMappingEntry']
type Source = Domain['AsBuiltSourceInput']
type Mapping = Domain['AsBuiltMappingVersion']
const sourceRoles = {
  drawing: '준공도면',
  quantity: '준공 수량표',
  specification: '준공 명세서',
}
const completeness = {
  complete: '범위 전체 확인',
  partial: '일부 제출',
  unknown: '범위 미확인',
}
const matchLabels = {
  reviewed: '사람이 검수한 대응',
  exact_id: '명확한 식별자',
  candidate: '대응 후보·확인 필요',
}
function EntryForm({
  studio,
  docs,
  add,
}: {
  studio: Studio
  docs: Source[]
  add: (row: Entry) => void
}) {
  const [source, setSource] = useState(''),
    [field, setField] = useState('width_m'),
    [ids, setIds] = useState<string[]>([]),
    [ev, setEvidence] = useState<string[]>([])
  const [match, setMatch] = useState<Entry['match']>('reviewed'),
    [column, setColumn] = useState(''),
    [tolerance, setTolerance] = useState('0'),
    [basis, setBasis] = useState(''),
    [note, setNote] = useState(''),
    [question, setQuestion] = useState('')
  const [landscape, setLandscape] = useState('')
  const asset = useQuery({
    queryKey: ['field-landscape-records', studio.project.project_id],
    queryFn: () =>
      allPages<Domain['LandscapeRecord']>((cursor) =>
        api
          .GET('/projects/{project_id}/landscape-records', {
            params: {
              path: { project_id: studio.project.project_id },
              query: { cursor },
            },
          })
          .then(read),
      ),
  })
  const chosen = docs.find((r) => r.source_version_id === source)
  const items = useQuery({
    queryKey: [
      'field-source-items',
      studio.project.project_id,
      chosen?.import_result_id,
    ],
    queryFn: () =>
      candidates(studio.project.project_id, chosen!.import_result_id!),
    enabled: !!chosen?.import_result_id,
  })
  const fields = [
    ...new Set([
      'width_m',
      'presence',
      'quantity',
      'position',
      'species',
      'height_m',
      'depth_m',
      ...studio.scene.entities.flatMap((r) => r.properties.map((p) => p.key)),
    ]),
  ]
  return (
    <fieldset data-testid="mapping-entry">
      <legend>문서 항목과 승인 객체 대응</legend>
      <label>
        대응 자료
        <select
          value={source}
          onChange={(e) => {
            setSource(e.target.value)
            setEvidence([])
          }}
        >
          <option value="">자료 선택</option>
          {docs.map((d) => (
            <option key={d.source_version_id} value={d.source_version_id}>
              {sourceRoles[d.role]} · {d.source_version_id}
            </option>
          ))}
        </select>
      </label>
      <label>
        비교 속성
        <input
          list="asbuilt-fields"
          value={field}
          onChange={(e) => setField(e.target.value)}
        />
      </label>
      <datalist id="asbuilt-fields">
        {fields.map((k) => (
          <option key={k}>{k}</option>
        ))}
      </datalist>
      <label>
        대응할 승인 객체
        <select
          multiple
          value={ids}
          onChange={(e) =>
            setIds(Array.from(e.target.selectedOptions, (o) => o.value))
          }
        >
          {studio.scene.entities.map((o) => (
            <option key={o.entity_id} value={o.entity_id}>
              {o.label} · {o.entity_id}
            </option>
          ))}
        </select>
      </label>
      <label>
        준공 원문 위치
        <select
          multiple
          value={ev}
          onChange={(e) =>
            setEvidence(Array.from(e.target.selectedOptions, (o) => o.value))
          }
        >
          {items.data?.flatMap((o) =>
            o.feature?.evidence_id
              ? [
                  <option
                    key={o.feature.evidence_id}
                    value={o.feature.evidence_id}
                  >
                    {o.feature.key} · {o.feature.label}
                  </option>,
                ]
              : [],
          )}
        </select>
      </label>
      {asset.data?.some((r) => ids.includes(r.target.id)) && (
        <label>
          검수한 조경 제원 판본
          <select
            value={landscape}
            onChange={(e) => setLandscape(e.target.value)}
          >
            <option value="">장면 속성 사용</option>
            {asset.data
              .filter((r) => ids.includes(r.target.id))
              .map((r) => (
                <option key={r.record_id} value={r.record_id}>
                  {r.target.id} · {r.record_id}
                </option>
              ))}
          </select>
        </label>
      )}
      <label>
        대응 판정
        <select
          value={match}
          onChange={(e) => setMatch(e.target.value as Entry['match'])}
        >
          {Object.entries(matchLabels).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </label>
      {match === 'candidate' && (
        <label>
          확인 질문
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
        </label>
      )}
      <label>
        수량표·명세서 열 이름
        <input value={column} onChange={(e) => setColumn(e.target.value)} />
      </label>
      <label>
        허용 오차
        <input
          type="number"
          step="any"
          min="0"
          value={tolerance}
          onChange={(e) => setTolerance(e.target.value)}
        />
      </label>
      <label>
        허용 오차 근거
        <input value={basis} onChange={(e) => setBasis(e.target.value)} />
      </label>
      <label>
        대응 검토 근거
        <input value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      <button
        type="button"
        disabled={
          !chosen ||
          !field.trim() ||
          !ids.length ||
          !tolerance ||
          Number(tolerance) < 0 ||
          !basis.trim() ||
          !note.trim() ||
          (match === 'candidate' && !question.trim())
        }
        onClick={() => {
          add({
            field: field.trim(),
            source_version_id: source,
            entity_ids: ids,
            evidence_ids: ev,
            match,
            ...(column.trim() ? { column: column.trim() } : {}),
            tolerance,
            tolerance_basis: basis.trim(),
            note: note.trim(),
            suggested_by: 'human',
            ...(landscape &&
            asset.data?.some(
              (r) => r.record_id === landscape && ids.includes(r.target.id),
            )
              ? { landscape_record_id: landscape }
              : {}),
            ...(match === 'candidate' ? { question: question.trim() } : {}),
          })
          setEvidence([])
          setIds([])
          setNote('')
          setColumn('')
          setQuestion('')
          setLandscape('')
        }}
      >
        대응 항목 추가
      </button>
    </fieldset>
  )
}
export function AsBuiltMapping({
  studio,
  all,
  approval,
  busy,
  canReview,
  save,
}: {
  studio: Studio
  all: Mapping[]
  approval: Domain['Approval'] | undefined
  busy: boolean
  canReview: boolean
  save: (work: () => Promise<Mapping>) => Promise<void>
}) {
  const project = studio.project.project_id
  const [series, setSeries] = useState(() => crypto.randomUUID() as string),
    [parent, setParent] = useState('')
  const [scope, setScope] = useState(''),
    [review, setReview] = useState(''),
    [docs, setDocs] = useState<Source[]>([]),
    [entries, setEntries] = useState<Entry[]>([])
  const [source, setSource] = useState(''),
    [result, setResult] = useState(''),
    [role, setRole] = useState<Source['role']>('drawing'),
    [coverage, setCoverage] = useState<Source['coverage']>('unknown'),
    [sourceScope, setSourceScope] = useState('')
  const files = useQuery({
      queryKey: ['field-files', project],
      queryFn: () => sources({ project_id: project }),
    }),
    imports = useQuery({
      queryKey: ['field-imports', project],
      queryFn: () => jobs({ project_id: project }),
    })
  const fileName = (id: string) =>
    files.data?.find((f) => f.source_version_id === id)?.name ?? id
  return (
    <details data-testid="mapping-editor">
      <summary>준공 원본과 객체 매핑 검수</summary>
      <div className="field-form">
        <label>
          이전 제출 판본
          <select
            value={parent}
            onChange={(e) => {
              const v = e.target.value
              setParent(v)
              setSeries(
                all.find((m) => m.mapping_id === v)?.series_id ??
                  crypto.randomUUID(),
              )
            }}
          >
            <option value="">신규 제출</option>
            {all.map((m) => (
              <option value={m.mapping_id} key={m.mapping_id}>
                {m.scope} · 판본 {m.sequence} · {m.mapping_id}
              </option>
            ))}
          </select>
        </label>
        <label>
          검토 범위
          <input value={scope} onChange={(e) => setScope(e.target.value)} />
        </label>
        <fieldset>
          <legend>준공 자료 선택</legend>
          <a href={sourcesURL(project)} target="_blank" rel="noreferrer">
            준공 파일 반입·좌표 보정 열기
          </a>
          <label>
            준공 원본 판본
            <select
              value={source}
              onChange={(e) => {
                setSource(e.target.value)
                setResult('')
              }}
            >
              <option value="">파일 선택</option>
              {files.data?.map((f) => (
                <option key={f.source_version_id} value={f.source_version_id}>
                  {f.name} · {f.revision_label} · {f.sha256.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
          <label>
            준공 반입 결과
            <select value={result} onChange={(e) => setResult(e.target.value)}>
              <option value="">반입·파싱 판본 선택</option>
              {imports.data
                ?.filter(
                  (j) =>
                    j.type === 'source_import' &&
                    j.source_version_id === source &&
                    j.result_id,
                )
                .map((j) => (
                  <option key={j.job_id} value={j.result_id!}>
                    {j.status} ·{' '}
                    {j.calibration_version_id
                      ? '보정 ' + j.calibration_version_id
                      : '원 단위'}{' '}
                    · {j.result_id}
                  </option>
                ))}
            </select>
          </label>
          <label>
            업무 자료 유형
            <select
              value={role}
              onChange={(e) => setRole(e.target.value as Source['role'])}
            >
              {Object.entries(sourceRoles).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            제출 범위 완전성
            <select
              value={coverage}
              onChange={(e) =>
                setCoverage(e.target.value as Source['coverage'])
              }
            >
              {Object.entries(completeness).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            이 자료의 적용 범위
            <input
              value={sourceScope}
              placeholder={scope}
              onChange={(e) => setSourceScope(e.target.value)}
            />
          </label>
          <button
            disabled={
              !source ||
              (!result && coverage === 'complete') ||
              !(sourceScope || scope).trim() ||
              docs.some((d) => d.source_version_id === source)
            }
            onClick={() => {
              setDocs([
                ...docs,
                {
                  source_version_id: source,
                  import_result_id: result || null,
                  scope: (sourceScope || scope).trim(),
                  role,
                  coverage,
                },
              ])
              setSource('')
              setResult('')
              setCoverage('unknown')
              setSourceScope('')
            }}
          >
            검토 자료 추가
          </button>
          {docs.map((d) => (
            <div key={d.source_version_id}>
              {sourceRoles[d.role]} · {fileName(d.source_version_id)} ·{' '}
              {completeness[d.coverage]} · {d.scope}{' '}
              <button
                onClick={() => {
                  setDocs(docs.filter((row) => row !== d))
                  setEntries(
                    entries.filter(
                      (r) => r.source_version_id !== d.source_version_id,
                    ),
                  )
                }}
              >
                자료 제외
              </button>
            </div>
          ))}
        </fieldset>
        {docs.length > 0 && (
          <EntryForm
            studio={studio}
            docs={docs}
            add={(e) => setEntries([...entries, e])}
          />
        )}
        {entries.map((e, i) => (
          <article key={i}>
            {e.field} · {e.entity_ids.join(', ')} · {matchLabels[e.match]} ·{' '}
            {e.note}{' '}
            {e.evidence_ids.map((id) => (
              <ImpactEvidence key={id} project={project} id={id} />
            ))}{' '}
            <button
              onClick={() => setEntries(entries.filter((_, n) => n !== i))}
            >
              대응 제외
            </button>
          </article>
        ))}
        <label>
          제출·매핑 검수 사유
          <textarea
            value={review}
            onChange={(e) => setReview(e.target.value)}
          />
        </label>
        <button
          disabled={
            busy ||
            !canReview ||
            !approval ||
            approval.review_context_id !== studio.context.review_context_id ||
            !scope.trim() ||
            !review.trim() ||
            !docs.length
          }
          onClick={() =>
            void save(() =>
              publishMapping(project, studio.etag, {
                branch_id: studio.branch.branch_id,
                review_context_id: approval!.review_context_id,
                series_id: series,
                supersedes_mapping_id: parent || null,
                scope: scope.trim(),
                review_note: review.trim(),
                sources: docs,
                entries,
              }),
            )
          }
        >
          검수한 매핑 판본 등록
        </button>
        {(files.error || imports.error) && (
          <p role="alert">{(files.error || imports.error)?.message}</p>
        )}
      </div>
    </details>
  )
}
