import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { evidence } from './api'
import {
  categoryLabels,
  parameterLabels,
  placeable,
  type Item,
} from './editing'

export function SourceEvidence({
  project,
  id,
}: {
  project: string
  id: string
}) {
  const q = useQuery({
    queryKey: ['evidence', project, id],
    queryFn: () => evidence(project, id),
    retry: false,
  })
  return (
    <div className="source-ref">
      {q.isError ? (
        <span role="alert">{q.error.message}</span>
      ) : q.data ? (
        <>
          <strong>{q.data.source.name}</strong>
          <small>
            {q.data.anchor.locator} ·{' '}
            {q.data.anchor.synthetic ? '합성 자료' : '프로젝트 자료'}
          </small>
          {q.data.anchor.quote && <q>{q.data.anchor.quote}</q>}
        </>
      ) : (
        <small>출처 확인 중</small>
      )}
    </div>
  )
}
export function Catalog({
  catalog,
  item,
  choose,
}: {
  catalog: Domain['CatalogVersion']
  item: Item | null
  choose: (v: Item) => void
}) {
  const [term, setTerm] = useState(''),
    [kind, setKind] = useState('')
  const items = catalog.items.filter(
    (i) =>
      (!kind || i.kind === kind) &&
      [i.name, i.catalog_item_id].some((s) =>
        s.toLowerCase().includes(term.trim().toLowerCase()),
      ),
  )
  const evidenceIds = item
    ? [
        ...new Set([
          ...item.evidence_ids,
          ...item.properties.flatMap((p) => p.evidence_ids),
        ]),
      ]
    : []
  return (
    <section className="catalog">
      <div className="catalog-filters">
        <label>
          항목 검색
          <input
            aria-label="카탈로그 검색"
            placeholder="이름 또는 ID"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
          />
        </label>
        <label>
          분류
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">전체</option>
            {Object.entries(categoryLabels).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="catalog-items">
        {items.map((i) => (
          <button
            key={i.catalog_item_id}
            data-catalog-item-id={i.catalog_item_id}
            aria-pressed={item?.catalog_item_id === i.catalog_item_id}
            onClick={() => choose(i)}
          >
            <small>{categoryLabels[i.kind]}</small>
            <strong>{i.name}</strong>
          </button>
        ))}
      </div>
      {!items.length && <p className="empty">해당하는 항목이 없습니다.</p>}
      <small className="catalog-version">
        카탈로그 버전 <code>{catalog.catalog_version_id}</code>
      </small>
      {item && (
        <div className="catalog-detail">
          <h3>항목 제원</h3>
          <dl>
            {item.properties.map((p) => (
              <div key={p.key}>
                <dt>{parameterLabels[p.key] ?? p.key}</dt>
                <dd>
                  {p.value === null ? '미확인' : `${p.value} ${p.unit ?? ''}`}{' '}
                  {p.state === 'assumed'
                    ? '· 가정'
                    : p.state === 'known'
                      ? '· 확인'
                      : ''}
                  {p.evidence_ids.length > 0 && (
                    <small>{p.evidence_ids.join(', ')}</small>
                  )}
                </dd>
              </div>
            ))}
          </dl>
          {!item.mesh_asset_id && <p>3D 표시 · 기본 프록시</p>}
          {!placeable(item) && (
            <p>면 객체를 배치하려면 카탈로그에 폭과 길이가 필요합니다.</p>
          )}
          <details>
            <summary>출처 {evidenceIds.length}건</summary>
            {evidenceIds.map((id) => (
              <SourceEvidence key={id} project={catalog.project_id} id={id} />
            ))}
          </details>
        </div>
      )}
    </section>
  )
}
