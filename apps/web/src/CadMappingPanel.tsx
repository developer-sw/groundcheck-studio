import { useMemo, useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { kinds } from './model'
import type { Candidate, Result, Source } from './sourceApi'

type Profile = Domain['MappingProfile']
type Entry = Profile['entries'][number]
type Schedule = NonNullable<Profile['cad_schedule_rows']>[number]
const targets: Record<string, string> = {
  ...Object.fromEntries(Object.entries(kinds).map(([k, v]) => [k, v[0]])),
  shrub: '관목',
  herbaceous: '초화',
  background: '공통 배경',
  annotation: '주석·치수',
  building_number: '건물 동 번호 문자',
  building_floor: '건물 층수 문자',
  legend: '범례',
  schedule: '수량표',
  unclassified: '미분류',
}
const emptyRow = {
  symbol_key: '',
  actual_key: '',
  recognized_key: '',
  specification_key: '',
}
function entryId(e: Entry) {
  return JSON.stringify([
    e.source_path,
    e.cad_selector?.block_name ?? '',
    e.cad_selector?.entity_type ?? '',
    e.cad_selector?.handle ?? '',
    ['building_close_gap', 'building_hold_gap'].includes(e.target_field) ? 'repair' : '',
  ])
}
export function CadMappingPanel({
  candidates,
  profile,
  source,
  result,
  catalog,
  busy,
  onSave,
  selected,
}: {
  candidates: Candidate[]
  profile?: Profile
  source: Source
  result: Result
  catalog: Domain['CatalogItem'][]
  busy: boolean
  selected?: Candidate
  onSave: (entries: Entry[], rows: Schedule[]) => void
}) {
  const [entries, setEntries] = useState<Entry[]>(() => profile?.entries ?? [])
  const [rows, setRows] = useState<Schedule[]>(
    () => profile?.cad_schedule_rows ?? [],
  )
  const [layer, setLayer] = useState(''),
    [block, setBlock] = useState(''),
    [kind, setKind] = useState('')
  const [target, setTarget] = useState('tree'),
    [catalogId, setCatalog] = useState(''),
    [handle, setHandle] = useState('')
  const [evidenceKeys, setEvidenceKeys] = useState('')
  const [draft, setDraft] = useState(emptyRow)
  const [changed, setChanged] = useState(false)
  const labelRule = target === 'building_number' || target === 'building_floor'
  const features = useMemo(
    () => candidates.flatMap((c) => (c.feature ? [c.feature] : [])),
    [candidates],
  )
  const layers = useMemo(
    () => [...new Set(features.map((f) => f.layer))].sort(),
    [features],
  )
  const options = features.filter((f) => f.layer === layer)
  const blocks = [
    ...new Set(
      options.flatMap((f) =>
        typeof f.attributes.block_name === 'string'
          ? [f.attributes.block_name]
          : [],
      ),
    ),
  ].sort()
  const types = [
    ...new Set(
      options.flatMap((f) =>
        typeof f.attributes.entity_type === 'string'
          ? [f.attributes.entity_type]
          : [],
      ),
    ),
  ].sort()
  const add = () => {
    const selector = {
      ...(block && { block_name: block }),
      ...(kind && { entity_type: kind }),
      ...(handle && { handle }),
    }
    const entry: Entry = {
      source_path: layer,
      source_unit: labelRule ? null : result.source_unit ?? null,
      target_field: target,
      target_unit: labelRule ? null : 'm',
      ...(Object.keys(selector).length ? { cad_selector: selector } : {}),
      ...(handle && evidenceKeys.trim()
        ? { cad_evidence_keys: [...new Set(evidenceKeys.trim().split(/\s+/))] }
        : {}),
      ...(catalogId ? { catalog_item_id: catalogId } : {}),
    }
    setEntries((v) => [
      ...v.filter((old) => entryId(old) !== entryId(entry)),
      entry,
    ])
    setChanged(true)
  }
  return (
    <details className="source-options cad-review">
      <summary>CAD 객체 매핑·수량표 검수</summary>
      <p>
        모델 공간의 적용 레이어와 심벌을 선택하세요. 같은 심벌의 개별
        수종·규격은 원문 근거로 검토합니다.
      </p>
      <div className="cad-filters">
        <label>
          레이어
          <select
            value={layer}
            onChange={(e) => {
              setLayer(e.target.value)
              setBlock('')
              setKind('')
              setHandle('')
            }}
          >
            <option value="">레이어 선택</option>
            {layers.map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
        <label>
          블록명
          <select value={block} onChange={(e) => setBlock(e.target.value)}>
            <option value="">전체 블록</option>
            {blocks.map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
        <label>
          도면 요소
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">전체 유형</option>
            {types.map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
        <label>
          단일 handle
          <input
            value={handle}
            placeholder="선택 사항"
            onChange={(e) => setHandle(e.target.value.trim())}
          />
        </label>
        {handle && (
          <label>
            라벨·인출선 근거 handle
            <input
              placeholder="공백으로 구분"
              value={evidenceKeys}
              onChange={(e) => setEvidenceKeys(e.target.value)}
            />
          </label>
        )}
        <label>
          장면 분류
          <select
            value={target}
            onChange={(e) => {
              setTarget(e.target.value)
              setCatalog('')
            }}
          >
            {Object.entries(targets).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label>
          카탈로그
          <select
            value={catalogId}
            onChange={(e) => setCatalog(e.target.value)}
          >
            <option value="">미지정</option>
            {catalog
              .filter((i) => i.kind === target)
              .map((i) => (
                <option key={i.catalog_item_id} value={i.catalog_item_id}>
                  {i.name}
                </option>
              ))}
          </select>
        </label>
      </div>
      {(target === 'building' || labelRule) && (
        <p className="cad-building-help">
          건물 외곽선 레이어를 지정하면 면 안의 동 번호와 층수를 검토합니다.
          다른 숫자 주석이 섞여 있다면 동 번호·층수 문자 레이어를 따로 지정하세요.
          지정하지 않은 표기는 모델 공간 전체에서 찾습니다. 열린 선과 상충·누락된 표기는 보류합니다.
          {labelRule && (block || kind || handle) && ' 문자 규칙에는 블록·도면 요소·handle 필터를 해제하세요.'}
        </p>
      )}
      <button className="action" disabled={!layer || busy || (labelRule && !!(block || kind || handle))} onClick={add}>
        매핑 규칙 추가
      </button>
      {entries.map((e, i) => (
        <div className="cad-rule" key={entryId(e)}>
          <span>
            {[
              e.source_path,
              e.cad_selector?.block_name,
              e.cad_selector?.entity_type,
              e.cad_selector?.handle,
            ]
              .filter(Boolean)
              .join(' · ')}{' '}
            → {e.target_field === 'building_close_gap' ? '끝점 병합 검수' :
              e.target_field === 'building_hold_gap' ? '끝점 병합 보류' :
              targets[e.target_field] ?? e.target_field}
          </span>
          <button
            onClick={() => {
              setEntries((v) => v.filter((_, j) => j !== i))
              setChanged(true)
            }}
          >
            제거
          </button>
        </div>
      ))}
      <h4>수량표 행 근거</h4>
      <p>도면에서 해당 요소를 선택한 뒤 각 칸에 원문 위치를 연결하세요.</p>
      <div className="cad-filters">
        {(
          [
            ['symbol_key', '심벌'],
            ['actual_key', '실수량'],
            ['recognized_key', '인정수량'],
            ['specification_key', '규격 (선택)'],
          ] as const
        ).map(([k, label]) => (
          <label key={k}>
            {label}
            <input
              value={draft[k]}
              onChange={(e) =>
                setDraft((v) => ({ ...v, [k]: e.target.value.trim() }))
              }
            />
            <button
              disabled={!selected?.feature}
              onClick={() =>
                setDraft((v) => ({ ...v, [k]: selected!.feature!.key }))
              }
            >
              선택 요소 연결
            </button>
          </label>
        ))}
      </div>
      <button
        className="action"
        disabled={
          !draft.symbol_key ||
          !draft.actual_key ||
          !draft.recognized_key ||
          busy
        }
        onClick={() => {
          setRows((v) => [
            ...v,
            {
              symbol_key: draft.symbol_key,
              actual_key: draft.actual_key,
              recognized_key: draft.recognized_key,
              ...(draft.specification_key
                ? { specification_key: draft.specification_key }
                : {}),
            },
          ])
          setDraft(emptyRow)
          setChanged(true)
        }}
      >
        수량표 행 추가
      </button>
      {rows.map((row, i) => (
        <div className="cad-rule" key={i}>
          <code>
            {[
              row.symbol_key,
              row.actual_key,
              row.recognized_key,
              row.specification_key,
            ]
              .filter(Boolean)
              .join(' · ')}
          </code>
          <button
            onClick={() => {
              setRows((v) => v.filter((_, j) => j !== i))
              setChanged(true)
            }}
          >
            제거
          </button>
        </div>
      ))}
      <button
        className="action primary"
        disabled={busy || !changed || source.kind !== 'dxf'}
        onClick={() => onSave(entries, rows)}
      >
        CAD 검수 매핑 저장 및 재반입
      </button>
    </details>
  )
}

export function CadSchedule({
  rows,
  projectId,
}: {
  rows: NonNullable<Result['cad_schedule_rows']>
  projectId: string
}) {
  return (
    <details className="source-options">
      <summary>
        검수한 수량표 {rows.length}행 · 실수량{' '}
        {rows.reduce((n, v) => n + v.actual_count, 0)} · 인정수량{' '}
        {rows.reduce((n, v) => n + v.recognized_count, 0)}
      </summary>
      <table>
        <thead>
          <tr>
            <th>블록</th>
            <th>실수량</th>
            <th>인정수량</th>
            <th>규격 근거</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const url = (id: string) =>
              '?' +
              new URLSearchParams({
                project: projectId,
                view: 'sources',
                evidence: id,
              })
            return (
              <tr key={i}>
                <td>
                  <a href={url(r.symbol_evidence_id)}>{r.block_name}</a>
                </td>
                <td>
                  <a href={url(r.actual_evidence_id)}>{r.actual_count}</a>
                </td>
                <td>
                  <a href={url(r.recognized_evidence_id)}>
                    {r.recognized_count}
                  </a>
                </td>
                <td>
                  {r.specification_evidence_id ? (
                    <a href={url(r.specification_evidence_id)}>원문</a>
                  ) : (
                    '미확인'
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </details>
  )
}
