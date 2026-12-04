import { useState } from 'react'
import { kinds, vertices, useUI, type Entity } from './model'
import { parameterLabels } from './editing'

const fmt = (n: number) => Number(n.toFixed(3)).toString()
const valueState = { assumed: '가정', known: '확인', unknown: '미확인' }
export function Inspector({
  entity: e,
  readOnly,
}: {
  entity?: Entity
  readOnly: boolean
}) {
  const first = e && vertices(e)[0]
  return (
    <section
      className="inspector"
      data-testid="inspector"
      data-entity-id={e?.entity_id}
      data-x={first?.[0]}
      data-y={first?.[1]}
    >
      <div className="inspector-heading">
        <h2>객체 속성</h2>
        {e && <code>{e.entity_id}</code>}
      </div>
      {e && first ? (
        <>
          <div className="fields">
            <div className="name-field">
              <small>선택 객체</small>
              <strong>{e.label}</strong>
              <span>
                {kinds[e.kind][0]} · {e.locked ? '잠김' : readOnly ? '읽기 전용' : '편집 가능'}
              </span>
            </div>
            <div>
              <small>
                {e.geometry.type === 'point' ? '위치' : '첫 꼭짓점'}{' '}
                <em>/ m</em>
              </small>
              <p>
                <b>X</b> {fmt(first[0])} <b>Y</b> {fmt(first[1])}
              </p>
            </div>
            <div>
              <small>
                표고 범위 <em>/ m</em>
              </small>
              <p>
                {e.vertical.z_min_m === null || e.vertical.z_max_m === null
                  ? '미확인'
                  : `${fmt(e.vertical.z_min_m)} – ${fmt(e.vertical.z_max_m)}`}
              </p>
              <span>
                {valueState[e.vertical.status]}
                {e.vertical.note ? ' · ' + e.vertical.note : ''}
              </span>
            </div>
          </div>
          {(e.properties.length > 0 || e.catalog_item_id) && (
            <dl className="props">
              {e.catalog_item_id && <div><dt>카탈로그 항목</dt><dd><code>{e.catalog_item_id}</code></dd></div>}
              {e.properties.map((p) => (
                <div key={p.key}>
                  <dt>{parameterLabels[p.key] || p.key}</dt>
                  <dd>
                    {p.value === null
                      ? '미확인'
                      : [
                          p.value === true
                            ? '예'
                            : p.value === false
                              ? '아니요'
                              : p.value,
                          p.unit,
                        ]
                          .filter((v) => v != null)
                          .join(' ')}
                    {p.value !== null && p.state === 'assumed' && (
                      <small>가정</small>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </>
      ) : (
        <p className="empty">목록이나 뷰에서 객체를 선택하세요.</p>
      )}
    </section>
  )
}

export function Entities({ entities }: { entities: Entity[] }) {
  const { selected, select } = useUI()
  const [filter, setFilter] = useState('')
  const term = filter.trim().toLowerCase()
  const list = entities.filter((e) =>
    [e.label, e.entity_id, kinds[e.kind][0]].some((s) =>
      s.toLowerCase().includes(term),
    ),
  )
  return (
    <section>
      <div className="object-heading">
        <h2>장면 객체</h2>
        <span>{entities.length}</span>
      </div>
      <div className="search">
        <i aria-hidden="true" />
        <input
          aria-label="객체 검색"
          placeholder="이름 또는 ID 검색"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
      </div>
      <div className="object-scroll" aria-label="장면 객체 목록">
        {list.map((e) => (
          <button
            key={e.entity_id}
            className="object"
            aria-pressed={e.entity_id === selected}
            data-entity-id={e.entity_id}
            onClick={() => select(e.entity_id)}
          >
            <span
              className={'symbol ' + e.kind}
              style={{ backgroundColor: kinds[e.kind][1] }}
            />
            <span className="object-label">
              {e.label}
              <small>{e.entity_id}</small>
            </span>
            {e.locked && <span className="lock" aria-label="잠김" />}
          </button>
        ))}
        {!list.length && <p className="empty">검색 결과가 없습니다.</p>}
      </div>
    </section>
  )
}
