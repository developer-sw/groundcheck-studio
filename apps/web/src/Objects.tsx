import { useEffect, useMemo, useRef, useState } from 'react'
import {
  kinds,
  vertices,
  useUI,
  objectGroup,
  objectGroups,
  objectName,
  type ObjectGroup,
  type Entity,
} from './model'
import { tiltedCadPlacement } from './cadDisplayPaths'
import { parameterLabels } from './editing'
import { BuildingMetrics } from './BuildingDetails'
import { ZoneInspector } from './ZoneReview'
import { resolveBuilding, metres, stateLabel } from './buildingHeight'

function BuildingSummary({ entity }: { entity: Entity }) {
  if(entity.height_zones) return <>{entity.height_zones.zones.map(z=>z.floors+'층').join(' · ')} 가정</>
  const b = resolveBuilding(entity)
  return <>{b.floors ? b.floors + '층' : '건물'} · {b.heightM === null
    ? (b.conflict ? '높이 충돌' : '높이 미확인')
    : metres(b.heightM) + ' ' + stateLabel[b.heightState]}</>
}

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
        {e && (
          <span>
            {e.locked ? '잠긴 객체' : readOnly ? '읽기 전용' : '편집 가능'}
          </span>
        )}
      </div>
      {e && first ? (
        <>
          <div className="fields">
            <div className="name-field">
              <small>선택 객체</small>
              <strong>{objectName(e)}</strong>
              <span>
                {kinds[e.kind][0]} ·{' '}
                {e.locked ? '잠김' : readOnly ? '읽기 전용' : '편집 가능'}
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
          {e.height_zones ? <ZoneInspector entity={e}/> : e.kind === 'building' && !e.derived_mesh_asset_id && (
            <BuildingMetrics entity={e} />
          )}
          <details className="object-source-detail">
            <summary>객체 식별자와 도면 정보</summary>
            <p>
              객체 ID <code>{e.entity_id}</code>
            </p>
            {e.label !== objectName(e) && <p>CAD 표기 {e.label}</p>}
            {e.cad_instance && (
              <p className="cad-identity">
                <b>CAD 인스턴스</b> {e.cad_instance.block_name} · 원문 handle{' '}
                <code>{e.cad_instance.insert_handle}</code> ·{' '}
                {e.cad_class ?? kinds[e.kind][0]}
                {tiltedCadPlacement(e.cad_instance.transform) && (
                  <>
                    <br />
                    기울어진 블록 · 평면에는 삽입점만 표시
                  </>
                )}
              </p>
            )}
          </details>
          {(e.properties.length > 0 || e.catalog_item_id) && (
            <dl className="props">
              {e.catalog_item_id && (
                <div>
                  <dt>카탈로그 항목</dt>
                  <dd>
                    <code>{e.catalog_item_id}</code>
                  </dd>
                </div>
              )}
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
                          p.key === 'floor_count' ? '층' : p.unit,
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

export function Entities({
  entities,
  group = 'all',
  onGroup,
}: {
  entities: Entity[]
  group?: ObjectGroup | 'all'
  onGroup?: (v: ObjectGroup | 'all') => void
}) {
  const { selected, select } = useUI()
  const [filter, setFilter] = useState('')
  const term = filter.trim().toLowerCase()
  const totals = useMemo(() => {
    const counts = new Map<ObjectGroup, number>()
    for (const item of entities)
      counts.set(objectGroup(item), (counts.get(objectGroup(item)) ?? 0) + 1)
    return counts
  }, [entities])
  const list = useMemo(
    () =>
      entities.filter(
        (e) =>
          (group === 'all' || objectGroup(e) === group) &&
          [
            e.label,
            objectName(e),
            e.entity_id,
            kinds[e.kind][0],
            e.cad_instance?.block_name ?? '',
            e.cad_instance?.insert_handle ?? '',
          ].some((s) => s.toLowerCase().includes(term)),
      ),
    [entities, term, group],
  )
  const container = useRef<HTMLDivElement>(null)
  const [scroll, setScroll] = useState(0)
  const virtual = list.length > 160
  const rowHeight = 52
  const first = virtual
    ? Math.min(
        Math.max(0, Math.floor(scroll / rowHeight) - 5),
        Math.max(0, list.length - 1),
      )
    : 0
  const last = virtual
    ? Math.min(
        list.length,
        first +
          Math.ceil((container.current?.clientHeight ?? 780) / rowHeight) +
          12,
      )
    : list.length
  const selectedIndex = list.findIndex((e) => e.entity_id === selected)
  useEffect(() => {
    if (!virtual || selectedIndex < 0 || !container.current) return
    const el = container.current,
      y = selectedIndex * rowHeight
    if (y < el.scrollTop || y + rowHeight > el.scrollTop + el.clientHeight)
      el.scrollTop = Math.max(0, y - el.clientHeight / 2)
  }, [selectedIndex, virtual])
  return (
    <section>
      <div className="object-heading">
        <h2>장면 객체</h2>
        <span>
          {group === 'all'
            ? entities.length
            : list.length + ' / ' + entities.length}
        </span>
      </div>
      {onGroup && (
        <label className="layer-filter">
          표시 유형
          <select
            value={group}
            aria-label="2D·3D 표시할 객체 유형"
            onChange={(ev) => {
              onGroup(ev.target.value as ObjectGroup | 'all')
              setScroll(0)
              container.current?.scrollTo(0, 0)
            }}
          >
            <option value="all">전체 유형 · {entities.length}</option>
            {objectGroups
              .filter(([key]) => totals.has(key))
              .map(([key, label]) => (
                <option key={key} value={key}>
                  {label} · {totals.get(key)}
                </option>
              ))}
          </select>
        </label>
      )}
      <div className="search">
        <i aria-hidden="true" />
        <input
          aria-label="객체 검색"
          placeholder="이름·도면 번호 검색"
          value={filter}
          onChange={(e) => {
            setFilter(e.target.value)
            setScroll(0)
            container.current?.scrollTo(0, 0)
          }}
        />
      </div>
      <div
        ref={container}
        className="object-scroll"
        aria-label="장면 객체 목록"
        data-object-count={entities.length}
        onScroll={(event) => {
          if (virtual) setScroll(event.currentTarget.scrollTop)
        }}
      >
        {virtual && (
          <div style={{ height: first * rowHeight }} aria-hidden="true" />
        )}
        {list.slice(first, last).map((e) => (
          <button
            key={e.entity_id}
            className="object"
            style={
              virtual ? { height: rowHeight, overflow: 'hidden' } : undefined
            }
            aria-pressed={e.entity_id === selected}
            data-entity-id={e.entity_id}
            onClick={() => select(e.entity_id)}
          >
            <span
              className={'symbol ' + e.kind}
              style={{ backgroundColor: kinds[e.kind][1] }}
            />
            <span className="object-label">
              {objectName(e)}
              <small>
                {e.cad_class === 'building' ? <BuildingSummary entity={e}/> : kinds[e.kind][0]}
                {e.cad_instance
                  ? ' · 도면 번호 ' + e.cad_instance.insert_handle
                  : e.locked
                    ? ' · 잠김'
                    : ''}
              </small>
            </span>
            {e.locked && <span className="lock" aria-label="잠김" />}
          </button>
        ))}
        {virtual && (
          <div
            style={{ height: (list.length - last) * rowHeight }}
            aria-hidden="true"
          />
        )}
        {!list.length && <p className="empty">검색 결과가 없습니다.</p>}
      </div>
    </section>
  )
}
