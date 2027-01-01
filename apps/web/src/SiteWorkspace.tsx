import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  useRef,
  type ReactNode,
} from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'

import { issues, createIssue } from './analysisApi'
import { SiteConnectionPanel, reopenSaved } from './SiteConnectionPanel'
import { useUI, type Entity, type CameraCommand } from './model'
import {
  LandscapeContext,
  SiteSettling,
  siteItems,
  limits,
  reviewFrame,
  roleNames,
  layerLabels,
  layerOf,
  type SiteLayer,
  rawXY,
  type Site,
  type Item,
  type Display,
  type Focus,
  type Landscape,
  type ViewLenses,
} from './siteModel'
import { useSiteHits, SiteCandidates } from './SiteCandidates'
import { edgeOnly, selectedInk } from './siteInk'
import { AnnexPanel, AnnexShortcuts } from './AnnexPanel'
import { EquipmentJumps, EquipmentPanel, SafetyToggle } from './EquipmentPanel'
import { streetInk, type StreetTrace } from './siteStreet'
import { StreetJumps, StreetPanel, StreetLedger } from './StreetPanel'
import {
  machineBounds,
  reviewSource,
  bodyBounds,
  tracePoints,
  enabled as inkEnabled,
  type Trace,
  type InkMask,
} from './siteEquipment'
import { annexBasis, annexSearch } from './annexDrawing'
import { SurfacePanel } from './SurfaceEvidence'
import { SiteInkPanel } from './SiteInkPanel'
import { CanopyEvidence } from './CanopyEvidence'
import { GroundJumps, RoutePanel } from './RoutePanel'
import { surfaceView } from './siteSurface'
import { surroundings } from './siteSight'
import './site.css'
import { SunWorkspace } from './SunWorkspace'
import { TreeDesk } from './TreeReview'
import { TreeHistory } from './TreeComparison'

import {
  facadeQuery,
  siteQuery,
  sourceField,
  useSiteConnection,
  type Connection,
} from './siteQueries'
const defaults: Display = {
  raw: false,
  compare: false,
  solo: false,
  hide: false,
  elevation: false,
}
type Props = {
  project: string
  revision: string
  entities: Entity[]
  archiveFallback?: string
  etag?: string
  disabled?: boolean
  contextId?: string
  branchId?: string
  camera?: CameraCommand
  children: ReactNode
}
export function SiteWorkspace(props: Props) {
  if (props.disabled || !props.entities.some((e) => e.cad_class === 'building'))
    return props.children
  return (
    <SiteSession
      {...props}
      key={JSON.stringify([props.project, props.branchId])}
    />
  )
}
function SiteSession({
  entities,
  project,
  revision,
  archiveFallback,
  etag,
  children,
  contextId,
  branchId,
  camera,
}: Props) {
  const resolved = useSiteConnection(project, revision, branchId, contextId)
  const { connection, conflict } = resolved
  const branch = connection?.branch_id
  const context = connection?.review_context_id
  const scope = JSON.stringify([
    project,
    revision,
    branch,
    context,
    connection?.status,
    connection?.proof_sha256,
  ])
  const [dialog, setDialog] = useState<{
    scope: string
    open: boolean
    dirty?: boolean
    comparison?: Connection
  }>()
  const local = dialog?.scope === scope ? dialog : undefined
  const config = local?.open ?? (conflict || connection?.status === 'conflict')
  const comparison = local?.comparison
  const reading =
    comparison ?? (!conflict && !local?.dirty ? connection : undefined)
  const binding =
    comparison?.binding ?? (!local?.dirty ? resolved.binding : undefined)
  const canEdit =
    !comparison && !local?.dirty && !!etag && !!contextId && !!branchId
  const [on, toggle] = useState(true)
  const [opts, show] = useState<Display>(defaults)
  const [rayView, setRayView] = useState(false)
  const [searchHide, autoHide] = useState(false)
  const [focus, zoom] = useState<Focus>()
  const [search, find] = useState('')
  const [chosen, choose] = useState('')
  const [annexScope, setAnnexScope] = useState('')
  const [leaf, setLeaf] = useState<Trace>()
  const [groundSelection, setGroundSelection] = useState<{
    item: Item
    part: number
  }>()
  const [streetSource, setStreetSource] = useState<StreetTrace>()
  const [savedAnnex] = useState(() =>
    new URL(location.href).searchParams.get('siteBasis'),
  )
  const [editing, edit] = useState(false)
  const [pending, restore] = useState(() =>
    new URL(location.href).searchParams.get('sitePick'),
  )
  const { selected, select } = useUI()
  const [home, fitHome] = useState(0)
  const lenses = useRef<ViewLenses>({}).current
  const [previous, bookmark] = useState<{
    selection: Pick<
      ReturnType<typeof useUI.getState>,
      'selected' | 'zone' | 'boundary' | 'facade'
    >
    scope: string
    chosen: string
    focus?: Focus
    opts: Display
    searchHide: boolean
    on: boolean
    plan?: ReturnType<NonNullable<ViewLenses['plan']>['read']>
    orbit?: ReturnType<NonNullable<ViewLenses['orbit']>['read']>
  }>()
  const returning = useRef(0)
  function remember(ui = useUI.getState()) {
    if (returning.current || !site || rayView) return
    const { selected, zone, boundary, facade } = ui
    bookmark({
      selection: { selected, zone, boundary, facade },
      scope,
      chosen,
      focus,
      opts,
      searchHide,
      on,
      plan: lenses.plan?.read(),
      orbit: lenses.orbit?.read(),
    })
  }
  function back() {
    if (!previous || previous.scope !== scope) return
    suspended.current = undefined
    hits.clear()
    // Let the two canvas roots finish fitting the restored selection before
    // reapplying manual pan, zoom and orbit. A newer navigation supersedes it.
    const pose = previous
    returning.current = requestAnimationFrame(() => {
      returning.current = requestAnimationFrame(() => {
        if (pose.plan) lenses.plan?.write(pose.plan)
        if (pose.orbit) lenses.orbit?.write(pose.orbit)
        returning.current = 0
      })
    })
    edit(false)
    bookmark(undefined)
    toggle(pose.on)
    show(pose.opts)
    autoHide(pose.searchHide)
    setAnnexScope(
      reviewSource(items.find((i) => i.id === pose.chosen)) ? currentAnnex : '',
    )
    choose(pose.chosen)
    find('')
    zoom(pose.focus)
    useUI.setState(pose.selection)
  }
  useEffect(
    () => () => {
      cancelAnimationFrame(returning.current)
      returning.current = 0
    },
    [scope, binding],
  )
  useEffect(() =>
    useUI.subscribe((next, was) => {
      if (next.selected && next.selected !== was.selected) remember(was)
    }),
  )
  const query = useQuery(
    siteQuery(
      project,
      revision,
      binding,
      branch,
      context,
      reading?.proof_sha256,
      !!comparison,
    ),
  )
  const cache = useQueryClient()
  // Facades use the approved scene, not the landscape response. Start both
  // reads together but leave display and omissions to FacadeWorkspace.
  const primeFacades =
    !!binding &&
    on &&
    query.isPending &&
    entities.some((e) => e.cad_class === 'building' && !e.derived_mesh_asset_id)
  useEffect(() => {
    if (primeFacades) void cache.prefetchQuery(facadeQuery(project, revision))
  }, [cache, project, revision, primeFacades])
  const data = query.data
  const site =
    binding && !query.isError && data?.scene_revision_id === revision
      ? data
      : undefined
  const items = useMemo(() => (site ? siteItems(site) : []), [site?.layers])
  const currentAnnex = site
    ? [project, branchId, annexBasis(site)].join(':')
    : ''
  // Archive links can request a landscape pick before we know its source.
  // An invalid link never starts the layer query. In that case waiting for
  // a layer error would leave both views without their building selection.
  const pickUnavailable =
    resolved.query.isError || (!!connection && !binding) || query.isError
  useEffect(() => {
    if (!site && !(archiveFallback && pickUnavailable && pending)) return
    if (pending) {
      const item = items.find((i) => i.id === pending)
      // While the drawing was loading, the user may already have selected a
      // building. Never replace it with the URL's older landscape selection.
      if (!selected) {
        if (item && (!reviewSource(item) || savedAnnex === currentAnnex))
          locate(item)
        else if (archiveFallback) select(archiveFallback)
      }
      restore(null)
      return
    }
    const url = new URL(location.href)
    url.searchParams.delete('siteBasis')
    if (chosen) {
      if (annexScope) url.searchParams.set('siteBasis', annexScope)
      url.searchParams.set('sitePick', chosen)
      if (archiveFallback) url.searchParams.delete('entity')
    } else url.searchParams.delete('sitePick')
    history.replaceState(history.state, '', url)
  }, [site, chosen, pending, archiveFallback, pickUnavailable, annexScope])
  useEffect(() => {
    if (site && chosen && annexScope && currentAnnex !== annexScope) {
      choose('')
      setAnnexScope('')
      zoom(undefined)
    }
  }, [site, chosen, currentAnnex, annexScope])
  const filename = site?.drawings.find((d) => d.role === 'primary')?.name
  const sourceIdentity =
    binding &&
    JSON.stringify([
      sourceField(binding),
      reading?.calibration_id,
      !!comparison,
    ])
  const previousSource = useRef<string | undefined>(undefined)
  // Handles are only unique on one sheet. Never paint a selected item or an
  // editable overlay at an old handle while adopting the next source set.
  const active =
    sourceIdentity === previousSource.current &&
    (!annexScope || annexScope === currentAnnex)
      ? items.find((x) => x.id === chosen)
      : undefined
  // Hiding a layer removes its hit stack, highlights and URL immediately.
  // Restore only the exact placement that is still in this reading. A new
  // selection, review, or source list supersedes the suspended placement.
  const suspended = useRef<Item | undefined>(undefined)
  useLayoutEffect(() => {
    suspended.current = undefined
  }, [scope, items, selected, sourceIdentity])
  const [showPair, comparePair] = useState<Item>()
  const [proposal, compareRoad] = useState<Item>()
  const overlay = !!active && active === showPair
  useLayoutEffect(() => {
    comparePair(undefined)
    setGroundSelection(undefined)
    compareRoad(undefined)
    setLeaf(undefined)
    setStreetSource(undefined)
  }, [active])
  const groundPart =
    groundSelection && groundSelection.item === active
      ? groundSelection.part
      : undefined
  const streetTrace =
    streetSource && active?.street?.sources.includes(streetSource)
      ? streetSource
      : undefined
  const ink = useMemo(
    () =>
      active?.street
        ? streetInk(active.street, overlay, streetTrace)
        : selectedInk(active, overlay, groundPart),
    [active, overlay, streetTrace, groundPart],
  )
  const near = useMemo(
    () =>
      active?.tree ? surroundings(active.xy, entities).nearest : undefined,
    [active, entities],
  )
  useLayoutEffect(() => {
    if (!sourceIdentity) return
    if (previousSource.current && previousSource.current !== sourceIdentity) {
      edit(false)
      choose('')
      find('')
      zoom(undefined)
      bookmark(undefined)
      show(defaults)
      restore(null)
      const url = new URL(location.href)
      url.searchParams.delete('sitePick')
      url.searchParams.delete('siteBasis')
      setAnnexScope('')
      history.replaceState(history.state, '', url)
    }
    previousSource.current = sourceIdentity
  }, [sourceIdentity])
  function inspect(open: boolean) {
    if (local?.dirty || comparison) reset()
    setDialog({ scope, open, dirty: !!comparison })
  }
  useEffect(() => {
    if (selected) {
      choose('')
      zoom(undefined)
      show((x) => ({ ...x, hide: false }))
    }
  }, [selected])
  useEffect(() => {
    zoom(undefined)
  }, [camera])
  function reset() {
    suspended.current = undefined
    cancelAnimationFrame(returning.current)
    returning.current = 0
    bookmark(undefined)
    fitHome((n) => n + 1)
    edit(false)
    choose('')
    find('')
    zoom(undefined)
    show(defaults)
    select(null)
  }
  function pick(x: Item) {
    hits.clear()
    activate(x)
  }
  function activate(x: Item) {
    if (returning.current) {
      cancelAnimationFrame(returning.current)
      returning.current = 0
    }
    setAnnexScope(reviewSource(x) ? currentAnnex : '')
    setLeaf(undefined)
    choose(x.id)
    select(null)
    if (x.diff || opts.layer)
      show((s) => ({
        ...s,
        layer: s.layer === layerOf(x) ? s.layer : undefined,
        compare: s.compare || !!x.diff,
      }))
  }
  function locate(x: Item) {
    remember()
    const hide = x.diff != null || surroundings(x.xy, entities).obscured
    autoHide(hide)
    pick(x)
    const pts = x.diff
      ? items.filter((t) => t.diff === x.diff).map((t) => t.xy)
      : x.equipment?.unit.bounds
        ? machineBounds(x.equipment)
        : x.street
          ? x.street.rings.flat()
          : x.route
            ? x.route.runs.flatMap((r) => r.points)
            : x.annex
              ? x.annex.points
              : x.area
                ? (x.surface?.polygons ?? x.area.polygons).flat(2)
                : [x.xy]
    const b = limits(pts),
      span = Math.max(
        x.equipment || x.street || x.route
          ? 3
          : x.annex && !x.annex.label
            ? 5
            : 13,
        b.width * 1.55,
        b.height * 1.55,
      )
    zoom({
      ...b,
      width: span,
      height: span,
      drawing: !!(x.equipment || x.street || x.route),
    })
    show((s) => ({
      ...s,
      hide: hide || (s.hide && !searchHide),
      solo: !!x.diff && s.solo,
    }))
  }
  const trace =
    leaf && active?.equipment?.runs.includes(leaf.run) ? leaf : undefined
  function setEquipment(mask: InkMask) {
    if (
      trace &&
      (!inkEnabled(mask, trace.run.batch.role) ||
        (trace.run.batch.role === 'safety' && mask.merged))
    )
      setLeaf(undefined)
    show((s) => ({ ...s, equipment: mask }))
  }
  function examine(source?: Trace, close = false) {
    if (!source) {
      setLeaf(undefined)
      return
    }
    if (!active?.equipment?.runs.includes(source.run)) return
    const role = source.run.batch.role
    if (
      !inkEnabled(opts.equipment, role) ||
      (role === 'safety' && opts.equipment?.merged)
    )
      setEquipment({ ...opts.equipment, [role]: true, merged: false })
    setLeaf(source)
    if (close) {
      remember()
      const b = limits(tracePoints(source))
      const span = Math.max(0.3, b.width * 1.75, b.height * 1.75)
      zoom({ ...b, width: span, height: span, drawing: true })
    }
  }
  const layers = site?.layers
  const emptyResults = useMemo(() => {
    if (!layers) return []
    const roles = new Set(layers.areas.map((a) => a.drawing))
    return [
      !layers.trees.length && '교목 배치',
      !layers.schedule.length && '교목 수량표 행',
      !roles.has('green') && '구적 면',
      !roles.has('planting') && '식재 면',
      !roles.has('facility') && '시설 면',
      !layers.fixtures.length && '시설 기호',
    ].filter(Boolean)
  }, [layers])
  const results = useMemo(() => annexSearch(items, search), [items, search])
  const campus = useMemo(() => {
    if (!site) return
    const pts = site.layers.areas
      .filter((a) => a.kind === 'site')
      .flatMap((a) => a.polygons.flat(2))
    if (pts.length) return limits(pts)
  }, [layers?.areas, home])
  const display = rayView && searchHide ? { ...opts, hide: false } : opts
  const hits = useSiteHits(
    site,
    items,
    display,
    on && !editing,
    lenses,
    active,
    activate,
  )
  // The calibrated drawing set pins all static geometry. A newly
  // committed tree does not invalidate paving, beds, symbols or fixtures.
  const sourceKey = useMemo(
    () =>
      site &&
      JSON.stringify([
        project,
        site.calibration_id,
        site.drawings,
        site.matrix,
        site.layers.areas,
        site.layers.lines,
        site.layers.fixtures,
        site.layers.annex?.street?.content_sha256,
        site.layers.annex?.surfaces?.content_sha256,
        site.layers.annex?.routes?.content_sha256,
      ]),
    [project, site],
  )
  const bases = useMemo(() => ({ whole: {}, close: {} }), [sourceKey])
  const ground = useMemo(
    () => site && surfaceView(site, undefined, bases.whole, display.layer),
    [layers, bases, display.layer],
  )
  const tile = useMemo(
    () => site && focus && surfaceView(site, focus, bases.close, display.layer),
    [layers, focus, bases, display.layer],
  )
  const state =
    site && ground
      ? {
          lenses,
          remember,
          ground,
          tile,
          site,
          items,
          display,
          active,
          moving: canEdit && editing && !!active?.tree,
          focus: focus ?? (!selected ? campus : undefined),
          near: !!focus,
          on,
          pick,
          locate,
          pointAt: hits.pointAt,
          groundPart,
          proposalVisible: !!active?.proposal && proposal === active,
          toggleProposal: () =>
            compareRoad(proposal === active ? undefined : active),
          inspectGround: (part?: number, fit?: boolean) => {
            if (!active?.surface && !active?.route) return
            const points =
              part !== undefined
                ? (active.surface?.outlines[part] ?? active.route?.runs[part])
                    ?.points
                : undefined
            if (part === undefined || !points) {
              setGroundSelection(undefined)
              return
            }
            setGroundSelection({ item: active, part })
            if (!fit) return
            remember()
            const b = limits(points)
            const size = Math.max(0.5, b.width * 1.4, b.height * 1.4)
            zoom({ ...b, width: size, height: size, drawing: true })
          },
          streetTrace,
          inspectStreet: (source?: StreetTrace, extent?: 'source' | 'used') => {
            if (
              !active?.street ||
              (source && !active.street.sources.includes(source))
            )
              return
            setStreetSource(source)
            comparePair(source || extent === 'source' ? active : undefined)
            if (!extent) return
            const pts = streetInk(active.street, true, source)
              .filter((s) => s.paired === (extent === 'source'))
              .flatMap((v) => v.points)
            if (!pts.length) return
            remember()
            const b = limits(pts)
            const size = Math.max(0.5, b.width * 1.4, b.height * 1.4)
            zoom({ ...b, width: size, height: size, drawing: true })
          },
          setEquipment,
          focusBody: () => {
            if (!active?.equipment) return
            remember()
            const b = limits(bodyBounds(active.equipment))
            const span = Math.max(0.3, b.width * 1.25, b.height * 1.25)
            setEquipment({ ...opts.equipment, body: true, hatch: true })
            zoom({ ...b, width: span, height: span, drawing: true })
          },
          examine,
          trace,
          ink,
          overlay,
          toggleOverlay: () => comparePair(overlay ? undefined : active),
        }
      : null
  return (
    <LandscapeContext.Provider value={state}>
      <section
        className="site-box"
        data-testid="site-tools"
        data-site-id={active?.id || ''}
        data-connection={conflict ? 'link-conflict' : connection?.status}
        data-context={context}
        data-proof={reading?.proof_sha256}
        data-status={
          site
            ? comparison
              ? 'comparison'
              : 'ready'
            : resolved.query.isError || query.isError
              ? 'error'
              : resolved.query.isLoading || query.isLoading
                ? 'reading'
                : conflict
                  ? 'link-conflict'
                  : local?.dirty
                    ? 'checking'
                    : (connection?.status ?? 'empty')
        }
      >
        <div className="site-actions">
          {binding && (
            <button
              type="button"
              aria-pressed={!!site && on}
              onClick={() => {
                if (on) {
                  suspended.current = active
                  choose('')
                  edit(false)
                } else {
                  const last = suspended.current
                  suspended.current = undefined
                  if (!selected && last && items.includes(last)) activate(last)
                }
                toggle(!on)
              }}
            >
              조경
            </button>
          )}
          {resolved.query.isLoading && (
            <span role="status">저장된 조경 판본 확인 중…</span>
          )}
          {resolved.query.error && (
            <span role="alert">
              {resolved.query.error.message}{' '}
              <button onClick={() => resolved.query.refetch()}>
                연결 다시 조회
              </button>
            </span>
          )}
          {comparison ? (
            <strong className="site-readonly">
              별도 도면 비교 · 읽기 전용 · 저장 위치 변경 미포함
            </strong>
          ) : conflict ? (
            <span role="alert">
              링크의 도면 순서 또는 판본이 저장 근거와 다릅니다. 역할 확인
              전에는 검토할 수 없습니다.{' '}
              <button type="button" onClick={reopenSaved}>
                저장된 판본으로 열기
              </button>
            </span>
          ) : local?.dirty ? (
            <span role="status">연결 검토 중 · 저장된 장면은 유지됩니다.</span>
          ) : (
            connection &&
            connection.status !== 'linked' && (
              <span
                role={
                  ['none', 'detached'].includes(connection.status)
                    ? 'status'
                    : 'alert'
                }
              >
                {connection.message}
              </span>
            )
          )}
          {site?.excluded_tree_moves?.length ? (
            <span role="alert">
              도면 역할 또는 직전 위치가 불명확한 이동{' '}
              {site.excluded_tree_moves.length}건을 제외했습니다. 연결 검토에서
              기록을 확인하세요.
            </span>
          ) : null}
          {connection?.choices?.map((choice) => {
            const params = new URLSearchParams(location.search)
            params.set('branch', choice.branch_id)
            params.set('reviewContext', choice.review_context_id)
            return (
              <a key={JSON.stringify(choice)} href={'?' + params}>
                {choice.name} · {choice.review_context_id.slice(0, 8)}
              </a>
            )
          })}
          {site && !on && (
            <span role="status">
              조경 숨김 · 조경을 누르면 다시 표시됩니다.
            </span>
          )}
          {query.isFetching && (
            <span role="status">외부참조와 식재 원문을 대조하고 있습니다…</span>
          )}
          {query.error && (
            <span role="alert">
              {query.error.message}{' '}
              <button onClick={() => query.refetch()}>재시도</button>
            </span>
          )}
          {site && layers && (
            <>
              <b title={filename}>
                교목 {layers.trees.length.toLocaleString()}주
              </b>
              <button
                onClick={() => {
                  reset()
                  toggle(true)
                }}
              >
                단지 복귀
              </button>
              <button
                disabled={!previous || previous.scope !== scope || rayView}
                onClick={back}
                title="이전 선택과 평면 확대, 입체 회전 복원"
              >
                직전 구도
              </button>
              {(['raw', 'compare', 'solo', 'hide', 'elevation'] as const).map(
                (k, i) => (
                  <button
                    disabled={!on}
                    key={k}
                    aria-pressed={display[k]}
                    onClick={() => {
                      if (k === 'hide') autoHide(false)
                      if (
                        (k === 'solo' && !opts.solo && !active?.diff) ||
                        (k === 'compare' &&
                          opts.compare &&
                          active?.side === 'right')
                      )
                        choose('')
                      // Multiple controls may change before the next frame.
                      // Compose their updates without restoring older flags.
                      show((prev) => ({
                        ...prev,
                        [k]:
                          k === 'hide' && rayView && searchHide
                            ? true
                            : !prev[k],
                        ...(k === 'solo' && !prev.solo
                          ? { compare: true, layer: undefined }
                          : k === 'compare' && prev.compare
                            ? { solo: false }
                            : {}),
                      }))
                    }}
                  >
                    {
                      [
                        '원기호',
                        '도면 비교',
                        '차이만',
                        '건물 숨김',
                        '표고 주석',
                      ][i]
                    }
                  </button>
                ),
              )}
              <select
                className="site-layer"
                aria-label="조경 레이어 보기"
                title="선택한 레이어만 표시합니다"
                disabled={!on || editing}
                value={opts.layer ?? ''}
                onChange={(e) => {
                  const layer = (e.target.value || undefined) as
                    | SiteLayer
                    | undefined
                  if (active && layer && layerOf(active) !== layer) choose('')
                  show((prev) => ({ ...prev, solo: false, layer }))
                }}
              >
                <option value="">조경 전체</option>
                {Object.entries(layerLabels).map(([key, title]) => (
                  <option value={key} key={key}>
                    {title}만
                  </option>
                ))}
              </select>
              <input
                aria-label="조경 검색"
                type="search"
                placeholder="동 · 수종 · 시설 · 원문 검색"
                onKeyDown={(ev) => {
                  if (ev.nativeEvent.isComposing) return
                  if (ev.key === 'Escape') find('')
                  if (ev.key === 'Enter' && results.length) {
                    ev.preventDefault()
                    toggle(true)
                    find('')
                    locate(results[0])
                  }
                }}
                value={search}
                onChange={(ev) => find(ev.target.value)}
              />
            </>
          )}
          {connection && branch && context && (
            <button
              type="button"
              data-testid="connection-toggle"
              aria-expanded={config}
              onClick={() => inspect(!config)}
            >
              {comparison
                ? '비교 종료 · 연결 검토로 복귀'
                : config
                  ? '검토 닫기'
                  : resolved.saved
                    ? connection.available_reader
                      ? '연결 판본 · 새 판독 가능'
                      : '연결 판본'
                    : '조경 도면 연결'}
            </button>
          )}
        </div>
        {(config || comparison) && connection && branch && context && (
          <div hidden={!!comparison}>
            <SiteConnectionPanel
              key={scope}
              current={connection}
              suggested={conflict ? resolved.link : undefined}
              etag={etag}
              editing={(dirty) => setDialog({ scope, open: true, dirty })}
              compare={(candidate) => {
                if (
                  candidate.status !== 'candidate' ||
                  candidate.project_id !== project ||
                  candidate.scene_revision_id !== revision ||
                  candidate.branch_id !== branch ||
                  candidate.review_context_id !== context
                )
                  return
                reset()
                toggle(true)
                setDialog({
                  scope,
                  open: false,
                  dirty: true,
                  comparison: candidate,
                })
              }}
            />
          </div>
        )}
        {site && search && (
          <div className="site-actions">
            {results.map((x) => (
              <button
                key={x.id}
                data-item={x.id}
                onClick={() => {
                  toggle(true)
                  find('')
                  locate(x)
                }}
              >
                {x.annex &&
                  (x.annex.drawing === 'primary'
                    ? '교목도 · '
                    : x.annex.drawing === 'planting'
                      ? '식재도 · '
                      : '')}
                {x.label} · {x.path}
              </button>
            ))}
            {!results.length && '해당 원문이 없습니다.'}
          </div>
        )}
        {site && on && layers && (
          <div className="site-actions site-diff">
            {emptyResults.length > 0 && (
              <strong role="status">
                도면 판독 결과 0건 · {emptyResults.join(' · ')}. 실제 수량은
                원문에서 확인하세요.
              </strong>
            )}
            <span>위치 차이</span>
            {layers.differences.map((d) => (
              <button
                key={d.key}
                aria-pressed={active?.diff === d}
                onClick={() => locate(items.find((v) => v.diff === d)!)}
              >
                {d.species} {d.left.length} ↔ {d.right.length} ·{' '}
                {d.distance_m?.toFixed(3) ?? '—'} m
              </button>
            ))}
            {opts.compare && (
              <span>
                <em>● 교목도</em>　<i>◇ 비교도</i>　그룹 중심 간 거리 · 선후
                미확정
              </span>
            )}
            <div className="site-review-row">
              <AnnexShortcuts items={items} open={locate} />
              <EquipmentJumps items={items} open={locate} />
              <StreetJumps items={items} open={locate} />
              <GroundJumps items={items} open={locate} />
              <div className="site-review-actions">
                {!active ? (
                  <span className="site-review-hint">
                    같은 곳을 다시 누르면 겹친 원문을 차례로 볼 수 있습니다.
                  </span>
                ) : (
                  <>
                    <strong
                      className="site-selection"
                      title={active.label + ' · ' + active.id}
                    >
                      {active.label} · {active.path}
                    </strong>
                    {near && (
                      <span title="선택한 교목의 저장 위치에서 가장 가까운 건물 외곽까지의 평면 거리">
                        저장 위치 ↔ {near.label} 외곽{' '}
                        {near.distance.toFixed(2)} m
                      </span>
                    )}
                    {active.tree && canEdit && (
                      <button
                        data-testid="tree-move"
                        aria-pressed={editing}
                        onClick={() => {
                          edit(!editing)
                          if (!editing) {
                            remember()
                            show((v) => ({ ...v, solo: false, hide: false }))
                            autoHide(false)
                            zoom({
                              ...limits([active.xy]),
                              width: 8,
                              height: 8,
                            })
                          }
                        }}
                      >
                        {editing ? '이동 취소' : '교목 이동 검토'}
                      </button>
                    )}
                    {active.annex?.band && (
                      <button
                        title="녹지 경계와 가까운 원선 구간을 양쪽 보기에 겹칩니다"
                        type="button"
                        aria-pressed={overlay}
                        onClick={() =>
                          comparePair(overlay ? undefined : active)
                        }
                      >
                        근접 구간 겹치기
                      </button>
                    )}
                    {state && active.equipment?.unit.safety && (
                      <SafetyToggle state={state} />
                    )}
                    {active.street && (
                      <button
                        type="button"
                        aria-pressed={overlay}
                        onClick={() =>
                          comparePair(overlay ? undefined : active)
                        }
                      >
                        원선 겹치기
                      </button>
                    )}
                    <button onClick={() => locate(active)}>선택 확대</button>
                    {display.hide && (
                      <button
                        onClick={() => {
                          autoHide(false)
                          show((v) => ({ ...v, hide: false }))
                        }}
                      >
                        건물 복원
                      </button>
                    )}
                    <button onClick={() => choose('')}>조경 선택 해제</button>
                  </>
                )}
              </div>
            </div>
          </div>
        )}
      </section>
      <SunWorkspace
        landscape={comparison ? null : state}
        onFit={setRayView}
        {...{ project, contextId, branchId, entities }}
      >
        <TreeDesk
          {...{ state, project, entities, contextId, branchId, etag }}
          open={canEdit && editing}
          close={() => edit(false)}
          zoom={(points) => {
            if (active) zoom(reviewFrame(points ?? [active.xy]))
          }}
        >
          <SiteSettling.Provider
            value={resolved.query.isPending || (!!binding && query.isPending)}
          >
            {children}
          </SiteSettling.Provider>
        </TreeDesk>
      </SunWorkspace>
      {active && hits.stack && (
        <SiteCandidates
          stack={hits.stack}
          active={active}
          select={hits.fromList}
          close={hits.clear}
        />
      )}
      {state && on && (
        <Panel
          state={state}
          entities={entities}
          project={project}
          branchId={branchId}
          contextId={canEdit ? contextId : undefined}
        />
      )}
    </LandscapeContext.Provider>
  )
}

const m = (n: number | null | undefined) =>
  n == null ? '미확인' : Number(n.toFixed(4)) + ' m'
function Panel({
  state,
  entities,
  project,
  branchId,
  contextId,
}: {
  state: Landscape
  entities: Entity[]
  project: string
  branchId?: string
  contextId?: string
}) {
  const { site, active: x, pick } = state,
    { layers: l } = site,
    t = x?.tree,
    a = x?.area,
    f = x?.fixture,
    d = x?.diff
  const schedule =
    t?.schedule ?? (d && l.trees.find((q) => d.left.includes(q.path))?.schedule)
  const row = schedule ? l.schedule.find((r) => r.path === schedule) : undefined
  const source = site.drawings.find((s) => s.role === x?.id.split('/')[0])
  return (
    <aside
      className="site-box site-proof"
      data-testid="site-info"
      data-site-id={x?.id || ''}
    >
      {x ? (
        <>
          <div className="site-key">
            <strong>{x.label}</strong>
            <b>{x.path}</b> · {source?.name} · {source?.sha256.slice(0, 12)}
          </div>
          {t?.source_xy && (
            <div>
              승인 위치 · 최초 도면 {t.source_xy.join(' / ')} m · 대응은 원문
              기준
            </div>
          )}
          {t && (
            <TreeHistory
              receipts={site.tree_receipts}
              decisions={(site.tree_moves ?? []).filter(
                (d) => d.review.move.path === t.path,
              )}
              entities={entities}
            />
          )}
          <span>
            {x.route
              ? '경로 표시점'
              : x.annex
                ? x.annex.label
                  ? '문자 기준점'
                  : '선택 표시점'
                : a
                  ? edgeOnly(x)
                    ? '원선 표시점'
                    : '구역 내 표시점'
                  : x.street
                    ? x.street.part === undefined
                      ? '인출점'
                      : '칸 내부 표시점'
                    : f
                      ? '표시 중심'
                      : '배치점'}
            　XY {x.xy.map((v) => v.toFixed(4)).join(' / ')} m · CAD{' '}
            {rawXY(site.matrix, x.xy)
              .map((v) => v.toFixed(4))
              .join(' / ')}
          </span>
          {t && (
            <div className="site-facts">
              <div>
                <b>{t.spec}</b>　
                {t.habit === 'evergreen'
                  ? '상록'
                  : t.habit === 'deciduous'
                    ? '낙엽'
                    : '형태 미확인'}
                <br />
                {t.block} · 연결 {t.group}
                {t.raw_name !== t.species && (
                  <> · 원문명 {t.raw_name || '미상'}</>
                )}
              </div>
              <div>
                수고 {m(t.height_m)} · 수관폭 {m(t.width_m)}
                <br />
                기호 지름 {m(t.symbol_m)}
                {!t.width_m && ' · 기호 대체 표시, 간섭 제외'}
              </div>
              <div>
                표 {t.schedule || '미확인'} · 배치 {row?.placed ?? '—'} / 실수량{' '}
                {row?.listed ?? '—'} / 인정 {row?.credited ?? '—'}
                <br />
                {
                  {
                    exact: '원시 좌표 일치',
                    tolerance: '수치 오차 이내 일치',
                    unmatched: '비교도 미대응',
                    ambiguous: '대응 보류',
                  }[t.match]
                }{' '}
                {t.match_path}
              </div>
            </div>
          )}
          {t &&
            site.checks
              .filter((c) => c.path === t.path)
              .map((c) => (
                <p key={c.entity_id}>
                  건물 {c.center_inside ? '중심점 내부' : '기호 겹침'} ·{' '}
                  {(c.symbol_overlap_m * 1000).toFixed(3)} mm · 시공 간섭 미확정
                </p>
              ))}
          {a && !x.surface && (
            <p>
              {a.spec} · {a.quantity ?? '수량 미확인'}
              {a.unit} · 원문 {a.area_m2?.toFixed(3) ?? '—'} m² /{' '}
              {x.surface ? '기존 분석 표시' : '표시'} {a.display_m2.toFixed(3)}{' '}
              m² · {a.repaired ? '표시 전용 보정' : '원문 경계'} ·{' '}
              {a.refs.join(' · ')}
            </p>
          )}
          {f && (
            <p>
              원본 삽입{' '}
              {rawXY(site.matrix, f.origin)
                .map((v) => v.toFixed(3))
                .join(' / ')}{' '}
              {x.equipment?.unit.bounds ? (
                <span>
                  {' '}
                  · 회전 {f.angle_deg.toFixed(1)}° {f.reflected ? '반사' : ''} ·
                  도면 XY 범위{' '}
                  {m(x.equipment.unit.bounds[2] - x.equipment.unit.bounds[0])} ×{' '}
                  {m(x.equipment.unit.bounds[3] - x.equipment.unit.bounds[1])}
                </span>
              ) : (
                f.kind !== 'pergola' && (
                  <>
                    {' '}
                    · 회전 {f.angle_deg.toFixed(1)}° {f.reflected ? '반사' : ''}{' '}
                    · {m(f.width_m)} × {m(f.depth_m)}
                  </>
                )
              )}{' '}
              · {f.inside_detail ? '상세 구역 안' : '상세 구역 밖'} ·{' '}
              {x.equipment || f.kind === 'parking' || f.kind === 'pergola'
                ? '평면 기호'
                : '높이 가정'}
            </p>
          )}
          {f?.kind === 'pergola' && <CanopyEvidence item={f} site={site} />}
          <AnnexPanel state={state} />
          <EquipmentPanel state={state} />
          <StreetPanel state={state} />
          <SurfacePanel state={state} />
          <RoutePanel state={state} />
          {!x.equipment && !x.street && !x.surface && !x.route && (
            <SiteInkPanel state={state} />
          )}
          {d && (
            <>
              {!t && (
                <p>
                  비교 표식 · 교목도 표 {schedule} · 규격별 배치{' '}
                  {row?.placed ?? '—'} / 인정 {row?.credited ?? '—'} · 추가 수량
                  제외
                </p>
              )}
              <div className="site-actions">
                {state.items
                  .filter((i) => i.diff === d)
                  .map((i) => (
                    <button
                      key={i.id}
                      data-point={i.id}
                      aria-pressed={x === i}
                      onClick={() => pick(i)}
                    >
                      {i.side === 'left' ? '● 교목' : '◇ 비교'} {i.path}
                    </button>
                  ))}
              </div>
              <p>
                {d.spec} · 그룹 간 거리 {m(d.distance_m)} ·{' '}
                {d.leaders.map((y) => y.type + ' ' + y.path).join(' / ')} · 도면
                발행 순서와 개별 이동은 미확정입니다.
              </p>
              {branchId && contextId && (
                <Hold
                  key={d.key + contextId}
                  {...{ state, project, branchId, contextId }}
                />
              )}
            </>
          )}
        </>
      ) : (
        <span>
          평면이나 입체에서 나무와 식재 구역, 시설을 선택하세요. 기준면은 상대 0
          m이며 수형·색·마감은 표시 가정입니다.
        </span>
      )}
      <StreetLedger
        state={state}
        key={site.layers.annex?.street?.content_sha256}
      />
      <Quantities site={site} />
    </aside>
  )
}

function Hold({
  project,
  contextId,
  branchId,
  state,
}: {
  project: string
  contextId: string
  branchId: string
  state: Landscape
}) {
  const d = state.active!.diff!
  const mark =
    state.site.drawings.map((s) => s.source_version_id).join('/') + '#' + d.key
  const [reason, set] = useState('')
  const history = useQuery({
    queryKey: ['site-issues', project, branchId],
    queryFn: () => issues(project, branchId),
  })
  const existing = history.data?.filter(
    (i) => i.description.endsWith(mark) && i.review_context_id === contextId,
  )
  const earlier = history.data?.filter(
    (i) => i.description.endsWith(mark) && i.review_context_id !== contextId,
  )
  const save = useMutation({
    mutationFn: () =>
      createIssue(project, {
        review_context_id: contextId,
        branch_id: branchId,
        entity_ids: [],
        finding_ids: [],
        assignee_user_id: null,
        title: '[배치 보류] ' + d.species,
        description: reason.trim() + '\n' + mark,
        position: state.active!.xy,
      }),
    onSuccess: () => history.refetch(),
  })
  return (
    <div className="site-actions">
      {earlier?.map((i) => (
        <span key={i.issue_id} title={i.review_context_id}>
          이전 판본 기록 · {i.description.split('\n')[0]}
        </span>
      ))}
      {existing?.length ? (
        existing.map((i) => (
          <b key={i.issue_id}>보류 기록 · {i.description.split('\n')[0]}</b>
        ))
      ) : (
        <>
          <input
            aria-label="배치 보류 사유"
            placeholder="확인할 사항"
            value={reason}
            onChange={(ev) => set(ev.target.value)}
          />
          <button
            disabled={!reason.trim() || save.isPending || history.isFetching}
            onClick={() => save.mutate()}
          >
            보류 기록 저장
          </button>
        </>
      )}
      {(save.error || history.error)?.message}
    </div>
  )
}

function Quantities({ site }: { site: Site }) {
  const { layers: l } = site
  const sum = (k: 'listed' | 'credited') =>
    l.schedule.length && l.schedule.every((r) => r[k] != null)
      ? l.schedule.reduce((s, r) => s + r[k]!, 0)
      : '미확인'
  return (
    <details>
      <summary>
        도면별 수량과 산정 범위　·　실수량 {sum('listed')}주　인정{' '}
        {sum('credited')}주
      </summary>
      <p>
        일치 {l.trees.filter((t) => t.match === 'exact').length} · 0.0000001 m
        이내 {l.trees.filter((t) => t.match === 'tolerance').length} · 미대응
        표식은 집계 제외
      </p>
      {(['natural', 'artificial', 'shrub', 'groundcover'] as const).map(
        (k, i) => {
          const a = l.areas.filter((a) => a.kind === k)
          const measured = a
            .map((v) => (i < 2 ? v.area_m2 : v.quantity))
            .filter((v) => v != null)
          const total = measured.reduce((s, v) => s + v, 0)
          const label = !measured.length
            ? '자료 없음'
            : measured.length !== a.length
              ? '일부 미확인'
              : i < 2
                ? total.toFixed(2) + ' m²'
                : a[0]?.unit && a.every((v) => v.unit === a[0].unit)
                  ? total + a[0].unit
                  : '단위 확인 필요'
          return (
            <b key={k}>
              {['자연지반', '인공지반', '관목', '지피'][i]}{' '}
              {a.length ? a.length + '개 확인 · ' : ''}
              {label}　
            </b>
          )
        },
      )}
      {[...l.tree_notes, ...l.ground_notes].map((v, i) => (
        <p key={i}>{v}</p>
      ))}
      <table>
        <thead>
          <tr>
            <th>표</th>
            <th>수종</th>
            <th>규격</th>
            <th>배치</th>
            <th>표 수량</th>
            <th>차이</th>
            <th>인정</th>
          </tr>
        </thead>
        <tbody>
          {l.schedule.map((r) => (
            <tr key={r.path}>
              <td>{r.path}</td>
              <td>{r.species}</td>
              <td>{r.spec}</td>
              <td>{r.placed}</td>
              <td>{r.listed ?? '—'}</td>
              <td>{r.listed == null ? '—' : r.placed - r.listed}</td>
              <td>{r.credited ?? '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {site.drawings.map((d) => (
        <p key={d.role}>
          {roleNames[d.role]} · {d.name} · {d.source_version_id} · {d.sha256}
        </p>
      ))}
    </details>
  )
}
