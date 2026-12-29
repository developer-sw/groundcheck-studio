import { InspectionDesk } from './InspectionDesk'
import { SiteWorkspace } from './SiteWorkspace'
import { useSiteConnection } from './siteQueries'
import { FacadeWorkspace } from './FacadeWorkspace'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  api,
  prepareEdit,
  loadStudio,
  read,
  StudioError,
  type Edit,
  type Studio,
} from './api'
import {
  useUI,
  objectGroup,
  type ObjectGroup,
  type CameraCommand,
  type XY,
} from './model'
import { Brand, ProjectSettings, roles } from './Projects'
import { Catalog } from './Catalog'
import { placedEntity, placeable, type Item } from './editing'
import { ObjectEdit } from './ObjectEdit'
import { evidenceLabel } from './buildingHeight'
import { Inspector, Entities } from './Objects'
import './studio.css'
import './campus.css'
import { Model } from './ModelView'
import { Plan } from './Plan'
import { sourcesURL } from './SourcesScreen'
import { sceneURL } from './SceneArchive'
import { useSceneManifest } from './useSceneManifest'
import { ProposalPanel } from './ProposalPanel'
import type { CandidateView, Preview } from './proposalApi'
import { AnalysisPanel } from './AnalysisPanel'
import { EnvironmentPanel } from './EnvironmentPanel'
import { environmentHighlight, OverlayLegend } from './EnvironmentOverlay'
import type { Feature } from './environmentApi'
import { focusEntity, type Highlight } from './FindingHighlight'
import { LocalFindings } from './LocalFindings'
import { GenerationPanel, type AlternativeView } from './GenerationPanel'

type CadEditPreview = {
  snapshot: Studio
  edit: Edit
  command: Awaited<ReturnType<typeof prepareEdit>>
  view: CandidateView
}

type Placement = {
  item: Item
  snapshot: Studio
  xy: XY | null
  entityId: string
}
export function StudioScreen({
  projectId,
  branchId,
}: {
  projectId: string
  branchId: string
}) {
  const query = useQuery({
    queryKey: ['studio', projectId, branchId],
    queryFn: () => loadStudio(projectId, branchId),
    refetchOnWindowFocus: false,
    retry: false,
    networkMode: 'always',
  })
  const denied =
    query.error instanceof StudioError &&
    [401, 403, 404].includes(query.error.status)
  const data = denied ? undefined : query.data
  const cadSite =
    data?.scene.entities.some((e) => e.cad_class === 'building') ?? false
  const { binding: landscape } = useSiteConnection(
    projectId,
    data?.scene.scene_revision_id ?? '',
    branchId,
    data?.context.review_context_id,
    cadSite,
  )
  const { selected, select, view, setView } = useUI()
  const [settings, setSettings] = useState(
      () => new URLSearchParams(location.search).get('view') === 'settings',
    ),
    [tab, setTab] = useState<'entities' | 'catalog'>('entities'),
    [placement, setPlacement] = useState<Placement | null>(null)
  const [proposing, setProposing] = useState(() => {
    const url = new URL(location.href)
    return (
      url.searchParams.get('view') === 'assistant' ||
      url.searchParams.has('fieldRequest') ||
      url.searchParams.has('proposalJob') ||
      url.searchParams.has('proposal')
    )
  })
  const [analysisOpen, setAnalysisOpen] = useState(() => {
    const q = new URLSearchParams(location.search)
    return (
      q.get('view') === 'checks' ||
      ['checkJob', 'checkRun', 'quantityJob', 'quantityRun'].some((key) =>
        q.has(key),
      )
    )
  })
  const [highlight, setHighlight] = useState<{
    contextId: string
    finding: Highlight
  } | null>(null)
  const [environmentOpen, setEnvironmentOpen] = useState(() => {
    const q = new URLSearchParams(location.search)
    return (
      q.get('view') === 'environment' ||
      q.has('analysisRun') ||
      q.has('environmentJob')
    )
  })
  const views = useRef<HTMLDivElement>(null)
  const [candidate, setCandidate] = useState<CandidateView | null>(null)
  const [generating, setGenerating] = useState(() => {
    const params = new URLSearchParams(location.search)
    return params.has('generation') || params.get('view') === 'alternatives'
  })
  const [alternative, setAlternative] = useState<AlternativeView | null>(null)
  const [manualPreview, setManualPreview] = useState<Preview | null>(null)
  const [cadEdit, setCadEdit] = useState<CadEditPreview | null>(null)
  const visibleCandidate =
    cadEdit?.view ??
    (generating && alternative ? alternative : proposing ? candidate : null)
  const area = generating && alternative?.area
  const comparisonBounds = area
    ? {
        cx: (area[0] + area[2]) / 2,
        cy: (area[1] + area[3]) / 2,
        width: area[2] - area[0],
        height: area[3] - area[1],
      }
    : undefined
  const [reviewLoading, setReviewLoading] = useState(false)
  const candidateVisible = !!visibleCandidate || (generating && reviewLoading)
  const shown = visibleCandidate?.scene ?? data?.scene
  const candidateManifest = useSceneManifest(
    projectId,
    visibleCandidate?.scene.scene_revision_id,
    visibleCandidate?.contextId,
  )
  const bundleIds = visibleCandidate
    ? candidateManifest.data?.cad_bundle_ids
    : data?.cadBundleIds
  const [group, setGroup] = useState<ObjectGroup | 'all'>('all')
  const [camera, setCamera] = useState<CameraCommand>()
  const [background, setBackground] = useState(true)
  const [caption, setCaption] = useState(true)
  const renderedEntities = useMemo(() => {
    if (!shown || group === 'all') return shown?.entities ?? []
    return shown.entities.filter((e) => objectGroup(e) === group)
  }, [shown, group])
  const selectGroup = (next: ObjectGroup | 'all') => {
    setGroup(next)
    setCamera({ mode: 'work' })
    const options =
      shown?.entities.filter(
        (e) => next === 'all' || objectGroup(e) === next,
      ) ?? []
    if (!options.some((e) => e.entity_id === selected))
      select(options[0]?.entity_id ?? null)
  }
  const activeContext =
    visibleCandidate?.contextId ?? data?.context.review_context_id
  const focus =
    highlight && highlight.contextId === activeContext
      ? highlight.finding
      : undefined
  function showFeature(feature: Feature, id?: string) {
    if (!activeContext || !shown) return
    const finding = environmentHighlight(feature)
    setGroup('all')
    setHighlight({ contextId: activeContext, finding })
    select(
      id ??
        feature.entity_ids.find((id) =>
          shown.entities.some((e) => e.entity_id === id),
        ) ??
        null,
    )
    setView('split')
    views.current?.scrollIntoView({ block: 'center' })
  }
  // Other editors can advance the branch while a proposal is under review.
  const branchWatch = useQuery({
    queryKey: ['proposal-branch-head', projectId, branchId, data?.etag],
    queryFn: () =>
      api
        .GET('/projects/{project_id}/branches/{branch_id}', {
          params: { path: { project_id: projectId, branch_id: branchId } },
        })
        .then(read),
    enabled:
      (proposing ||
        generating ||
        !!cadEdit ||
        analysisOpen ||
        environmentOpen) &&
      !!data,
    retry: false,
    refetchInterval: 2000,
  })
  const refetch = query.refetch
  useEffect(() => {
    if (
      (proposing ||
        generating ||
        !!cadEdit ||
        analysisOpen ||
        environmentOpen) &&
      data &&
      branchWatch.data &&
      branchWatch.data.branch_version > data.branch.branch_version
    )
      void refetch()
  }, [
    proposing,
    generating,
    cadEdit,
    analysisOpen,
    environmentOpen,
    data,
    branchWatch.data,
    refetch,
  ])
  const started = useRef(false),
    inflight = useRef(false)
  useEffect(() => {
    if (!data) return
    if (!started.current) {
      const pinned = new URL(location.href).searchParams.get('entity')
      const first =
        data.scene.entities.find((e) => e.entity_id === pinned) ??
        data.scene.entities.find((e) => e.kind === 'tree') ??
        data.scene.entities[0]
      select(!pinned && cadSite ? null : (first?.entity_id ?? null))
      started.current = true
      return
    }
    if (selected && !shown?.entities.some((e) => e.entity_id === selected)) {
      select(null)
      return
    }
    const url = new URL(location.href)
    if (selected) url.searchParams.set('entity', selected)
    else url.searchParams.delete('entity')
    if (url.href !== location.href) history.replaceState(history.state, '', url)
  }, [data, selected, select, shown, cadSite])
  const save = useMutation({
    mutationFn: async ({
      snapshot,
      edit,
      approval,
    }: {
      snapshot: Studio
      edit: Edit
      approval?: CadEditPreview
    }) => {
      if (approval) return approval.command.apply()
      const command = await prepareEdit(snapshot, edit, setManualPreview)
      const referenceMove =
        'commands' in edit &&
        edit.commands.some(
          (op) =>
            op.type === 'translate_entity' &&
            snapshot.scene.entities.some(
              (e) =>
                e.entity_id === op.entity_id &&
                e.kind === 'reference_proxy' &&
                e.geometry.type === 'point',
            ),
        )
      if (
        referenceMove ||
        snapshot.scene.entities.some((e) => e.cad_instance || e.cad_class)
      ) {
        const scene = read(
          await api.GET('/projects/{project_id}/scenes/{scene_revision_id}', {
            params: {
              path: {
                project_id: projectId,
                scene_revision_id: command.preview.candidate_scene_revision_id,
              },
            },
          }),
        )
        setCadEdit({
          snapshot,
          edit,
          command,
          view: {
            scene,
            contextId: command.preview.candidate_review_context_id,
            baselineId: snapshot.context.review_context_id,
          },
        })
        return null
      }
      return command.apply()
    },
    onMutate: ({ approval }) => {
      if (!approval) setManualPreview(null)
    },
    networkMode: 'always',
    retry: false,
    onSettled: async (receipt, _error, { edit }) => {
      try {
        const current = await query.refetch()
        if (receipt) {
          setCadEdit(null)
          setPlacement(null)
          if (
            'selectId' in edit &&
            edit.selectId &&
            current.data?.scene.entities.some(
              (e) => e.entity_id === edit.selectId,
            )
          ) {
            select(edit.selectId)
            setTab('entities')
          }
        }
      } finally {
        inflight.current = false
      }
    },
  })
  const editable =
    !!data &&
    !data.branch.is_evaluated &&
    !data.project.archived &&
    ['owner', 'editor'].includes(data.membership.role)
  const busy = save.isPending || query.isError || query.isFetching
  function closeGeneration() {
    setGenerating(false)
    setAlternative(null)
    const url = new URL(location.href)
    for (const key of ['generation', 'alternative', 'comparison'])
      url.searchParams.delete(key)
    if (url.searchParams.get('view') === 'alternatives')
      url.searchParams.delete('view')
    history.replaceState(history.state, '', url)
  }
  function commit(edit: Edit, snapshot = data) {
    if (!snapshot || !editable || candidateVisible || inflight.current || busy)
      return
    inflight.current = true
    if (generating) closeGeneration()
    save.mutate({ snapshot, edit })
  }
  const move = (entity_id: string, [x, y]: XY) =>
    commit({
      commands: [
        {
          type: 'translate_entity',
          entity_id,
          delta_m: [x, y, 0],
          requirement_ids: [],
        },
      ],
      reason: '2D 평면도에서 객체 이동',
    })
  const entity = shown?.entities.find((e) => e.entity_id === selected)
  // Follow CAD building selections in both views. A manual fit, comparison or
  // analysis focus remains in control until another building is selected.
  const buildingId =
    !focus &&
    !comparisonBounds &&
    entity?.kind === 'building' &&
    entity.cad_class === 'building'
      ? entity.entity_id
      : undefined
  useEffect(() => {
    if (buildingId) setCamera({ mode: 'selection', entityId: buildingId })
  }, [buildingId])
  const sync = query.isError
    ? '연결 확인 필요'
    : save.isPending
      ? '저장 중'
      : query.isFetching
        ? '불러오는 중'
        : save.isError
          ? '저장 실패'
          : cadEdit
            ? '승인 대기'
            : '저장됨'
  const choose = (item: Item) => {
    if (!data || candidateVisible) return
    setPlacement({
      item,
      snapshot: data,
      xy: null,
      entityId: crypto.randomUUID(),
    })
    if (editable && view === 'model') setView('split')
  }
  const sameVersion = placement?.snapshot.etag === data?.etag
  const canPlace =
    !!placement &&
    placeable(placement.item) &&
    editable &&
    sameVersion &&
    !candidateVisible
  const ghost =
    placement?.xy && canPlace
      ? placedEntity(placement.item, placement.xy, placement.entityId)
      : null
  return (
    <>
      <Brand>
        <a className="back-projects" href={location.pathname}>
          프로젝트 목록
        </a>
        <span
          className={`sync ${query.isError || save.isError ? 'failed' : ''}`}
          data-testid="save-state"
          role="status"
        >
          <i />
          {sync}
        </span>
      </Brand>
      <main
        className={
          'design-studio' +
          (landscape &&
          !focus &&
          !alternative &&
          !canPlace &&
          !candidateVisible &&
          shown?.entities.some((e) => e.cad_class === 'building')
            ? ' campus'
            : '')
        }
      >
        <div className="project-heading">
          <div>
            <div className="project-path">
              프로젝트 <span>/</span> {data?.project.name ?? projectId}
            </div>
            <h1>조경 배치 스튜디오</h1>
          </div>
          {data && (
            <div className="branch">
              <InspectionDesk data={data} blocked={busy || candidateVisible} />
              <span data-testid="active-branch" data-branch={branchId}>
                {data.branch.is_evaluated
                  ? '고정된 평가 후보 · 읽기 전용 · ' + data.branch.name
                  : branchId === 'branch_main'
                    ? data.branch.name
                    : '시험 분기 · ' + data.branch.name}
              </span>
              {branchId !== 'branch_main' && (
                <a
                  className="action"
                  href={
                    '?' +
                    new URLSearchParams({
                      project: projectId,
                      view: 'alternatives',
                    })
                  }
                >
                  기본안 돌아가기
                </a>
              )}
              <b
                data-testid="branch-version"
                data-version={data.branch.branch_version}
              >
                v{data.branch.branch_version}
              </b>
              <button
                className="action"
                aria-expanded={settings}
                onClick={() => setSettings(!settings)}
              >
                프로젝트 설정
              </button>
            </div>
          )}
        </div>
        {data && settings && (
          <ProjectSettings data={data} refresh={query.refetch} />
        )}
        {(query.isError || save.isError) && (
          <div role="alert" className="alert">
            <div>
              <strong>
                {query.isError
                  ? '서버 상태를 확인할 수 없습니다.'
                  : '변경을 저장하지 못했습니다.'}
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
                setPlacement(null)
                void query.refetch()
              }}
            >
              다시 불러오기
            </button>
          </div>
        )}
        {data && shown ? (
          <div className="layout">
            <aside className="objects">
              <div className="library-tabs">
                {(
                  [
                    ['entities', '객체'],
                    ['catalog', '카탈로그'],
                  ] as const
                ).map(([choice, label]) => (
                  <button
                    aria-pressed={tab === choice}
                    key={choice}
                    onClick={() => {
                      setTab(choice)
                      if (choice === 'entities') setPlacement(null)
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
              {tab === 'entities' ? (
                <Entities
                  entities={shown.entities}
                  group={group}
                  onGroup={selectGroup}
                />
              ) : (
                <Catalog
                  catalog={data.catalog}
                  item={placement?.item ?? null}
                  choose={choose}
                />
              )}
            </aside>
            <div className="workspace">
              <div className="workspace-tools">
                <div className="workspace-name">
                  <h2>배치 작업공간</h2>
                  {landscape && (
                    <span className="campus-id" title={shown.scene_revision_id}>
                      {
                        shown.entities.filter((e) => e.kind === 'building')
                          .length
                      }
                      개 동 · 판본 {shown.scene_revision_id.slice(0, 8)}
                    </span>
                  )}
                  {candidateVisible && (
                    <span className="proposal-candidate-tag">
                      {reviewLoading
                        ? '대안 조회 중 · 저장 장면 표시'
                        : alternative?.baseline
                          ? '고정 기준안'
                          : '후보 장면'}{' '}
                      · 읽기 전용
                    </span>
                  )}
                  {data.scene.synthetic ? (
                    <span className="synthetic">합성 시연 데이터</span>
                  ) : (
                    <span className="studio-source-kind">사용자 반입 자료</span>
                  )}
                  <span className="user-role">
                    {roles[data.membership.role]}
                  </span>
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
              <nav className="studio-toolbar" aria-label="설계 도구">
                <button
                  className="action"
                  aria-expanded={analysisOpen}
                  aria-controls="analysis-panel"
                  onClick={() => setAnalysisOpen(!analysisOpen)}
                >
                  검사·수량
                </button>
                <button
                  className="action"
                  aria-expanded={environmentOpen}
                  aria-controls="environment-panel"
                  onClick={() => setEnvironmentOpen(!environmentOpen)}
                >
                  환경 분석
                </button>
                <button
                  className="action"
                  disabled={!!cadEdit}
                  aria-expanded={generating}
                  aria-controls="generation-panel"
                  onClick={() => {
                    setProposing(false)
                    setCandidate(null)
                    setPlacement(null)
                    if (generating) closeGeneration()
                    else setGenerating(true)
                  }}
                >
                  대안 생성·비교
                </button>
                <button
                  className="action"
                  disabled={!!cadEdit || !!data?.branch.is_evaluated}
                  aria-expanded={proposing}
                  aria-controls="proposal-panel"
                  onClick={() => {
                    closeGeneration()
                    setPlacement(null)
                    setCandidate(null)
                    setProposing(!proposing)
                    if (!proposing)
                      requestAnimationFrame(() =>
                        document
                          .getElementById('proposal-panel')
                          ?.scrollIntoView({ block: 'nearest' }),
                      )
                  }}
                >
                  자연어 장면 편집
                </button>
              </nav>
              {cadEdit && (
                <div className="place-bar" data-testid="cad-edit-preview">
                  <div>
                    <strong>승인 전 CAD 변경 후보</strong>
                    <p>
                      {cadEdit.snapshot.etag === data.etag
                        ? '2D·3D 후보와 검사·수량을 확인한 뒤 저장하세요.'
                        : '다른 변경이 먼저 저장됐습니다. 후보를 닫고 최신 장면에서 다시 편집하세요.'}
                    </p>
                  </div>
                  <button
                    className="action primary"
                    disabled={
                      !editable || busy || cadEdit.snapshot.etag !== data.etag
                    }
                    onClick={() => {
                      if (inflight.current) return
                      inflight.current = true
                      save.mutate({
                        snapshot: cadEdit.snapshot,
                        edit: cadEdit.edit,
                        approval: cadEdit,
                      })
                    }}
                  >
                    후보 승인 및 저장
                  </button>
                  <button
                    className="action"
                    disabled={save.isPending}
                    onClick={() => {
                      setCadEdit(null)
                      setManualPreview(null)
                    }}
                  >
                    후보 닫기
                  </button>
                </div>
              )}
              {placement && editable && !candidateVisible && (
                <div className="place-bar">
                  <div>
                    <strong>{placement.item.name}</strong>
                    <p>
                      {!sameVersion
                        ? '저장 버전이 달라졌습니다. 항목을 다시 선택하세요.'
                        : !canPlace
                          ? '필수 배치 제원이 없습니다.'
                          : ghost && placement.xy
                            ? `X ${placement.xy[0].toFixed(2)} · Y ${placement.xy[1].toFixed(2)} m · 임시 배치`
                            : '평면도에서 배치할 위치를 선택하세요.'}
                    </p>
                  </div>
                  <button
                    className="action primary"
                    disabled={!ghost || busy}
                    onClick={() => {
                      if (ghost)
                        commit(
                          {
                            commands: [
                              {
                                type: 'add_entity',
                                entity: ghost,
                                requirement_ids: [],
                              },
                            ],
                            reason: '카탈로그 항목 배치',
                            selectId: ghost.entity_id,
                          },
                          placement.snapshot,
                        )
                    }}
                  >
                    배치 확정
                  </button>
                  <button className="action" onClick={() => setPlacement(null)}>
                    취소
                  </button>
                </div>
              )}
              {focus && (
                <div className="place-bar">
                  {focus.feature_id ? (
                    <OverlayLegend focus={focus} />
                  ) : (
                    <span>검사 위치 · {focus.finding_id}</span>
                  )}
                  <button className="action" onClick={() => setHighlight(null)}>
                    위치 표시 해제
                  </button>
                </div>
              )}
              <div
                className="spatial-navigation"
                aria-label="두 화면의 표시 범위"
              >
                <div role="group" aria-label="공통 카메라">
                  <button
                    onClick={() => {
                      setHighlight(null)
                      setGroup('all')
                      setCamera({ mode: 'scene' })
                    }}
                  >
                    전체 단지 맞춤
                  </button>
                  <button
                    onClick={() => {
                      setHighlight(null)
                      setCamera({ mode: 'work' })
                    }}
                  >
                    작업 구역 맞춤
                  </button>
                  <button
                    disabled={!entity}
                    onClick={() => {
                      setHighlight(null)
                      setCamera({
                        mode: 'selection',
                        entityId: entity?.entity_id,
                      })
                    }}
                  >
                    선택 객체로 이동
                  </button>
                </div>
                {(!!bundleIds?.length ||
                  shown.entities.some((e) => e.cad_class === 'background')) && (
                  <label>
                    <input
                      type="checkbox"
                      checked={background}
                      onChange={(e) => setBackground(e.target.checked)}
                    />
                    CAD 배경
                  </label>
                )}
                <label>
                  <input
                    type="checkbox"
                    checked={caption}
                    onChange={(e) => setCaption(e.target.checked)}
                  />
                  선택 이름표
                </label>
              </div>
              <SiteWorkspace
                project={projectId}
                etag={editable ? data.etag : undefined}
                branchId={branchId}
                camera={camera}
                revision={shown.scene_revision_id}
                entities={renderedEntities}
                disabled={
                  !!focus || !!alternative || canPlace || candidateVisible
                }
                contextId={data.context.review_context_id}
              >
                <FacadeWorkspace
                  preview={candidateVisible}
                  project={projectId}
                  revision={shown.scene_revision_id}
                  entities={renderedEntities}
                  disabled={!!focus || !!alternative || canPlace}
                >
                  <div className={'views ' + view} ref={views}>
                    {view !== 'model' && (
                      <Plan
                        differences={alternative?.differences}
                        comparisonBounds={comparisonBounds}
                        bundleIds={bundleIds}
                        projectId={projectId}
                        focus={focus}
                        revisionId={shown.scene_revision_id}
                        entities={renderedEntities}
                        cameraCommand={camera}
                        backgroundEntities={shown.entities}
                        backgroundVisible={background}
                        onBackground={setBackground}
                        showCaption={caption}
                        move={move}
                        disabled={busy || !editable || candidateVisible}
                        placing={canPlace}
                        ghost={ghost}
                        pick={(xy) =>
                          setPlacement((prev) =>
                            prev ? { ...prev, xy } : null,
                          )
                        }
                      />
                    )}
                    {view !== 'plan' && (
                      <Model
                        differences={alternative?.differences}
                        comparisonBounds={comparisonBounds}
                        bundleIds={bundleIds}
                        focus={focus}
                        revisionId={shown.scene_revision_id}
                        projectId={projectId}
                        entities={renderedEntities}
                        cameraCommand={camera}
                        backgroundEntities={shown.entities}
                        backgroundVisible={background}
                        onBackground={setBackground}
                        showCaption={caption}
                      />
                    )}
                  </div>
                </FacadeWorkspace>
              </SiteWorkspace>
              {!!alternative?.differences.length && (
                <p className="gen-legend">
                  <span>변경 전</span>
                  <span>후보 형상·규격</span>
                  <span>이동 경로</span>
                </p>
              )}
              {candidateManifest.error && (
                <p role="alert">{candidateManifest.error.message}</p>
              )}
              <div className="history-tools">
                {data.scene.parent_revision_id && (
                  <a
                    className="action"
                    href={sceneURL(
                      projectId,
                      data.scene.parent_revision_id,
                      selected,
                      undefined,
                      data.parentContextId,
                    )}
                  >
                    이전 장면
                  </a>
                )}
                <span>
                  {candidateVisible
                    ? reviewLoading
                      ? '대안 불러오는 중'
                      : alternative?.baseline
                        ? '고정된 기준 장면'
                        : '승인 전 후보 장면'
                    : editable
                      ? '서버 버전에 저장'
                      : '읽기 전용 장면'}
                </span>
                {editable && !candidateVisible && (
                  <button
                    className="action"
                    disabled={busy || !data.latest}
                    onClick={() => {
                      if (data.latest) commit({ undo: data.latest.receipt_id })
                    }}
                  >
                    최근 변경 되돌리기
                  </button>
                )}
              </div>
              {cadEdit && (
                <LocalFindings
                  preview={cadEdit.command.preview}
                  saved={false}
                />
              )}
              {!candidateVisible &&
                manualPreview &&
                (save.isPending ||
                  shown.scene_revision_id ===
                    manualPreview.candidate_scene_revision_id) && (
                  <LocalFindings
                    preview={manualPreview}
                    saved={
                      shown.scene_revision_id ===
                      manualPreview.candidate_scene_revision_id
                    }
                  />
                )}
              {proposing && !data.branch.is_evaluated && (
                <ProposalPanel
                  studio={data}
                  selected={selected}
                  busy={busy || branchWatch.isError}
                  refresh={query.refetch}
                  onCandidate={setCandidate}
                  focusEntity={(id) => {
                    setGroup('all')
                    select(id)
                    setHighlight(null)
                    setView('split')
                    views.current?.scrollIntoView({ block: 'center' })
                  }}
                />
              )}
              {generating && (
                <GenerationPanel
                  studio={data}
                  selected={selected}
                  busy={busy || branchWatch.isError}
                  onView={setAlternative}
                  onReviewLoading={setReviewLoading}
                  refresh={query.refetch}
                  onSelect={(id) => {
                    setGroup('all')
                    select(id)
                    setHighlight(null)
                    setView('split')
                    views.current?.scrollIntoView({ block: 'center' })
                  }}
                  onFocus={(finding) => {
                    if (!activeContext || !shown) return
                    setHighlight({ contextId: activeContext, finding })
                    select(
                      focusEntity(finding, shown.entities)?.entity_id ?? null,
                    )
                    setView('split')
                    views.current?.scrollIntoView({ block: 'center' })
                  }}
                />
              )}
              {analysisOpen && activeContext && (
                <AnalysisPanel
                  studio={data}
                  target={{
                    contextId: activeContext,
                    sceneId: shown.scene_revision_id,
                    baselineId: visibleCandidate?.baselineId,
                  }}
                  refresh={refetch}
                  onSelect={(id) => {
                    setGroup('all')
                    select(id)
                    setHighlight(null)
                    views.current?.scrollIntoView({ block: 'center' })
                  }}
                  onFocus={(finding) => {
                    setHighlight({ contextId: activeContext, finding })
                    select(
                      focusEntity(finding, shown.entities)?.entity_id ?? null,
                    )
                    setView('split')
                    views.current?.scrollIntoView({ block: 'center' })
                  }}
                />
              )}
              {environmentOpen && activeContext && (
                <EnvironmentPanel
                  studio={data}
                  target={{
                    contextId: activeContext,
                    sceneId: shown.scene_revision_id,
                  }}
                  entities={shown.entities}
                  onFocus={showFeature}
                  onSelect={showFeature}
                  refresh={refetch}
                />
              )}
              <section
                className="studio-details"
                aria-label="선택한 객체의 정보"
              >
                <Inspector
                  entity={entity}
                  readOnly={!editable || candidateVisible}
                />
                {!!entity?.evidence_ids.length && (
                  <nav
                    className="source-links"
                    aria-label="선택 객체의 원문 근거"
                  >
                    {entity.evidence_ids.map((id, i) => (
                      <a
                        className="action"
                        href={sourcesURL(projectId, null, id)}
                        key={id}
                      >
                        {evidenceLabel(entity, i)}
                      </a>
                    ))}
                  </nav>
                )}
                {editable && entity && !candidateVisible && (
                  <ObjectEdit
                    key={
                      entity.entity_id + ':' + data.context.review_context_id
                    }
                    entity={entity}
                    disabled={busy}
                    commit={commit}
                  />
                )}
              </section>
              <details className="revisions">
                <summary>저장 버전 정보</summary>
                <dl>
                  {Object.entries(data.context)
                    .filter(([key]) => key !== 'project_id')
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
