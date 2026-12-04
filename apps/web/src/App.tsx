import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { loadStudio, translate, type Studio } from './api'
import { kinds, vertices, useUI, type Entity, type XY } from './model'
import { Plan } from './Plan'
import { Model } from './ModelView'

const fmt = (n: number) => Number(n.toFixed(3)).toString()
const valueState = { assumed: '가정', known: '확인', unknown: '미확인' }
const properties: Record<string, string> = {
  canopy_radius_m: '수관 반경',
  rootball_depth_m: '근분 깊이',
  width_m: '폭',
  diameter_m: '직경',
  depth_m: '깊이',
  soil_depth_m: '토심',
}
function Inspector({ entity: e }: { entity?: Entity }) {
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
                {kinds[e.kind][0]} · {e.locked ? '잠김' : '편집 가능'}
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
          {!!e.properties.length && (
            <dl className="props">
              {e.properties.map((p) => (
                <div key={p.key}>
                  <dt>{properties[p.key] || p.key}</dt>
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

function Entities({ entities }: { entities: Entity[] }) {
  const { selected, select } = useUI()
  const [filter, setFilter] = useState('')
  const term = filter.trim().toLowerCase()
  const list = entities.filter((e) =>
    [e.label, e.entity_id, kinds[e.kind][0]].some((s) =>
      s.toLowerCase().includes(term),
    ),
  )
  return (
    <aside className="objects">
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
    </aside>
  )
}

export default function App() {
  const query = useQuery({
    queryKey: ['studio', 'project_demo', 'branch_main'],
    queryFn: loadStudio,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const { data } = query
  const { selected, select, view, setView } = useUI()
  const started = useRef(false)
  useEffect(() => {
    if (!data || started.current) return
    started.current = true
    select(
      data.scene.entities.find((e) => e.kind === 'tree')?.entity_id ??
        data.scene.entities[0]?.entity_id ??
        null,
    )
  }, [data, select])
  const inflight = useRef(false)
  const save = useMutation({
    mutationFn: ({
      snapshot,
      id,
      delta,
    }: {
      snapshot: Studio
      id: string
      delta: XY
    }) => translate(snapshot, id, delta),
    retry: false,
    onSettled: async () => {
      try {
        await query.refetch()
      } finally {
        inflight.current = false
      }
    },
  })
  const move = (id: string, delta: XY) => {
    if (!data || inflight.current || query.isError || query.isFetching) return
    inflight.current = true
    save.mutate({ snapshot: data, id, delta })
  }
  const e = data?.scene.entities.find((item) => item.entity_id === selected)
  const sync = query.isError
    ? '연결 확인 필요'
    : save.isPending
      ? '저장 중'
      : query.isFetching
        ? '불러오는 중'
        : save.isError
          ? '저장 실패'
          : '저장됨'
  return (
    <>
      <header className="brandbar">
        <div className="brand">
          <span className="logo">
            <i />
            <i />
            <i />
          </span>
          GroundCheck <em>Studio</em>
        </div>
        <div className="service-name">조경 계획 워크스페이스</div>
        <span
          className={`sync ${save.isError || query.isError ? 'failed' : ''}`}
          data-testid="save-state"
          role="status"
        >
          <i />
          {sync}
        </span>
      </header>
      <main>
        <div className="project-heading">
          <div>
            <div className="project-path">
              프로젝트 <span>/</span> {data?.project.name ?? '기준 단지'}
            </div>
            <h1>조경 배치 스튜디오</h1>
          </div>
          {data && (
            <div className="branch">
              <span>{data.branch.name}</span>
              <b
                data-testid="branch-version"
                data-version={data.branch.branch_version}
              >
                v{data.branch.branch_version}
              </b>
            </div>
          )}
        </div>
        {(query.isError || save.isError) && (
          <div role="alert" className="alert">
            <div>
              <strong>
                {query.isError
                  ? '서버 상태를 확인할 수 없습니다.'
                  : '이동을 저장하지 못했습니다.'}
              </strong>
              <p>
                {(query.error ?? save.error)?.message}
                {save.isError &&
                  !query.isError &&
                  ' · 서버의 현재 배치를 불러왔습니다.'}
              </p>
            </div>
            <button
              onClick={() => {
                save.reset()
                void query.refetch()
              }}
            >
              다시 불러오기
            </button>
          </div>
        )}
        {data ? (
          <div className="layout">
            <Entities entities={data.scene.entities} />
            <div className="workspace">
              <div className="workspace-tools">
                <div className="workspace-name">
                  <h2>배치 작업공간</h2>
                  {data.scene.synthetic && (
                    <span className="synthetic">합성 시연 데이터</span>
                  )}
                </div>
                <div className="switch" aria-label="화면 구성">
                  {(
                    [
                      ['split', '나란히'],
                      ['plan', '평면'],
                      ['model', '입체'],
                    ] as const
                  ).map(([key, label]) => (
                    <button
                      key={key}
                      aria-pressed={view === key}
                      onClick={() => setView(key)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
              <div className={'views ' + view}>
                {view !== 'model' && (
                  <Plan
                    entities={data.scene.entities}
                    move={move}
                    disabled={
                      save.isPending || query.isError || query.isFetching
                    }
                  />
                )}
                {view !== 'plan' && <Model entities={data.scene.entities} />}
              </div>
              <Inspector entity={e} />
              <details className="revisions">
                <summary>저장 버전 정보</summary>
                <dl>
                  {Object.entries(data.context)
                    .filter(([k]) => k !== 'project_id')
                    .map(([key, value]) => (
                      <div key={key}>
                        <dt>{key}</dt>
                        <dd>{value}</dd>
                      </div>
                    ))}
                </dl>
              </details>
            </div>
          </div>
        ) : (
          query.isPending && (
            <div className="loading" role="status">
              단지와 저장 버전을 불러오고 있습니다.
            </div>
          )
        )}
      </main>
    </>
  )
}
