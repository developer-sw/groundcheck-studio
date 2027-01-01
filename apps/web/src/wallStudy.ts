import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useQuery } from '@tanstack/react-query'
import type { ThreeEvent } from '@react-three/fiber'
import { buildingLinesQuery } from './buildingLines'
import { box, type Aim } from './campusGeometry'
import { useUI, type Entity, type XY } from './model'
import {
  SiteSettling,
  type Focus,
  type ViewLenses,
  useLandscape,
} from './siteModel'
import { useSun, useSunCamera } from './sunContext'
import {
  catalog,
  closeUp,
  seamContext,
  floorAt,
  fromSide,
  modelHits,
  planHits,
  type Panel,
  type Face,
  type Building,
} from './wallCatalog'

type Entrance = 'plan' | 'model' | 'guide'
type Trace = {
  scope: string
  tower: string | null
  solo: boolean
  returns: boolean
  bare: boolean
  hits: string[]
  index: number
  from?: Entrance
  floor: number
  z?: number
  view?: Face
  aim?: Aim & { plan?: Focus }
  focus?: 'level' | 'micro'
  clicks: number
}
type Home = {
  plan?: ReturnType<NonNullable<ViewLenses['plan']>['read']>
  orbit?: ReturnType<NonNullable<ViewLenses['orbit']>['read']>
}

export function useWallStudy(
  project: string,
  revision: string,
  entities: Entity[],
  allowed: boolean,
) {
  const [local, set] = useState<Trace>()
  const settling = useContext(SiteSettling)
  const site = useLandscape(),
    sun = useSun(),
    sunPose = useSunCamera()
  const enabled =
    allowed && !site?.moving && !site?.display.hide && !sun && !sunPose
  const savedSelection = useUI((u) => u.selected)
  const scope = JSON.stringify([
    project,
    revision,
    savedSelection,
    site?.active?.id,
    site?.site.branch_id,
    site?.site.review_context_id,
    site?.site.binding_sha256,
    site?.display,
    site?.near,
    site?.on,
  ])
  const study = local?.scope === scope && enabled ? local : undefined
  const review = buildingLinesQuery(project, revision, true)
  const query = useQuery({
    ...review,
    // A disabled observer still keeps a pending fetch alive. Detach on
    // close so a later visit cannot inherit a suspended request.
    queryKey: study ? review.queryKey : ['idle-wall-review'],
    enabled: !!study,
    staleTime: 0,
  })
  const focus = useMemo<ViewLenses>(() => ({}), [])
  const lenses = site?.lenses ?? focus
  const home = useRef<Home | undefined>(undefined)
  const raf = useRef(0)
  useEffect(() => {
    if (!enabled || local?.scope !== scope) {
      set(undefined)
      home.current = undefined
    }
  }, [enabled, scope, local?.scope])
  useEffect(() => () => cancelAnimationFrame(raf.current), [scope, enabled])
  // Do not expose a cached, newly inaccessible placement during validation.
  const rows =
    study && !query.isError && !query.isFetching
      ? query.data?.buildings
      : undefined
  const buildings = useMemo(
    () => (rows ? catalog(entities, rows) : []),
    [entities, rows],
  )
  const block = buildings.find((b) => b.entity.entity_id === study?.tower)
  const solo = study?.solo && block ? block.entity.entity_id : undefined
  const panels = useMemo(
    () =>
      buildings.flatMap((b) =>
        solo && solo !== b.entity.entity_id
          ? []
          : b.panels.filter(
              (p) =>
                study?.returns ||
                p.kind !== 'wall' ||
                p.path.role !== 'interior',
            ),
      ),
    [buildings, solo, study?.returns],
  )
  const byId = useMemo(() => new Map(panels.map((p) => [p.id, p])), [panels])
  const hit = study && byId.get(study.hits[study.index])
  const floor = hit && study ? floorAt(hit, study.floor, study.z) : 0
  const level = hit?.kind === 'wall' ? hit.stack?.levels[floor - 1] : undefined
  const lens = study?.aim
  const update = (patch: Partial<Trace>) =>
    set((prev) => (prev?.scope === scope ? { ...prev, ...patch } : prev))
  function enter() {
    if (!enabled || study || settling) return
    cancelAnimationFrame(raf.current)
    home.current = { plan: lenses.plan?.read(), orbit: lenses.orbit?.read() }
    set({
      scope,
      tower: savedSelection,
      solo: false,
      returns: false,
      bare: false,
      hits: [],
      index: 0,
      floor: 1,
      clicks: 0,
    })
  }
  function back() {
    const pose = home.current
    home.current = undefined
    set(undefined)
    if (!pose || study?.scope !== scope) return
    cancelAnimationFrame(raf.current)
    raf.current = requestAnimationFrame(() => {
      raf.current = requestAnimationFrame(() => {
        if (pose.plan) lenses.plan?.write(pose.plan)
        if (pose.orbit) lenses.orbit?.write(pose.orbit)
      })
    })
  }
  useEffect(() => {
    if (!study) return
    function close(e: KeyboardEvent) {
      if (
        e.key === 'Escape' &&
        !e.defaultPrevented &&
        !document.querySelector('dialog[open]')
      )
        back()
    }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  })
  function fit(b?: Building, view: Face = 'front') {
    if (!b) {
      const all = buildings.flatMap((v) => v.rings[0])
      if (!all.length) return
      update({
        tower: null,
        solo: false,
        hits: [],
        index: 0,
        from: undefined,
        view: undefined,
        z: undefined,
        focus: undefined,
        aim: {
          ...box(all, 8),
          direction: [0.65, 0.78, 1],
          low: Math.min(...buildings.map((v) => v.base)),
          high: Math.max(...buildings.map((v) => v.base + v.height)),
        },
      })
      return
    }
    update({
      tower: b.entity.entity_id,
      solo: true,
      view,
      aim: fromSide(b, view),
      focus: undefined,
      ...(b !== block
        ? { index: 0, hits: [], from: undefined, z: undefined, floor: 1 }
        : {}),
    })
  }
  function zoom(p: Panel, macro = false, desired = floor) {
    const t = closeUp(p, floorAt(p, desired), block, macro)
    update({
      tower: p.entity,
      solo: true,
      aim: t,
      view: undefined,
      focus: macro ? 'micro' : 'level',
    })
  }
  function around(p: Extract<Panel, { kind: 'seam' }>) {
    update({
      tower: p.entity,
      solo: true,
      view: undefined,
      focus: undefined,
      aim: seamContext(p),
    })
  }
  function vertex(
    p: Extract<Panel, { kind: 'wall' }>,
    [cx, cy]: XY,
    size: number,
  ) {
    const model = closeUp(p, floor, block, true)
    const z = (model.high + model.low) / 2
    const radius = Math.max(model.width, p.part.storey_m * 0.68)
    update({
      tower: p.entity,
      solo: true,
      view: undefined,
      bare: true,
      focus: 'micro',
      aim: {
        ...model,
        low: z - radius,
        high: z + radius,
        plan: { cx, cy, width: size, height: size },
      },
    })
  }
  function inspect(p: Panel) {
    const interior = p.kind === 'wall' && p.path.role === 'interior'
    const macro = p.kind === 'seam' && p.span.end_m - p.span.start_m < 0.15
    const k = floorAt(p, floor || 1)
    update({
      tower: p.entity,
      solo: true,
      hits: [p.id],
      index: 0,
      from: 'guide',
      z: undefined,
      floor: k,
      returns: !!study?.returns || interior,
      bare: !!study?.bare || interior,
      view: undefined,
      focus: macro ? 'micro' : 'level',
      aim: closeUp(p, k, block, macro),
    })
  }
  function pick(matches: Panel[], from: Entrance, z?: number) {
    if (!matches.length || !study) return
    const hits = matches.map((x) => x.id)
    const same =
      hits.length === study.hits.length &&
      hits.every((id, i) => id === study.hits[i])
    const index =
      same && study.from === from && study.z === z
        ? (study.index + 1) % hits.length
        : 0
    const item = matches[index]
    update({
      tower: item.entity,
      hits,
      from,
      index,
      z,
      floor: floorAt(item, floor || 1, z),
      clicks: study.clicks + 1,
    })
  }
  function next() {
    if (!study?.hits.length) return
    const index = (study.index + 1) % study.hits.length
    const p = byId.get(study.hits[index])
    if (p) update({ index, tower: p.entity })
  }
  function jump(n: number) {
    if (hit?.kind !== 'wall') return
    const k = floorAt(hit, n)
    update({
      floor: k,
      z: undefined,
      ...(study?.focus
        ? { aim: closeUp(hit, k, block, study.focus === 'micro') }
        : {}),
    })
  }
  function plan(point: XY, scale: number) {
    pick(planHits(panels, point, scale), 'plan')
  }
  function model(event: ThreeEvent<MouseEvent>, id: string, origin: XY) {
    if (!event.face || event.delta >= 5) return
    const n = event.face.normal
      .clone()
      .transformDirection(event.object.matrixWorld)
    if (Math.abs(n.y) > 0.01 || n.dot(event.ray.direction) >= 0) return
    const at: XY = [event.point.x + origin[0], origin[1] - event.point.z]
    const options = modelHits(
      panels.filter((p) => p.entity === id),
      at,
      event.point.y,
      [n.x, -n.z],
      event.object.userData.boundary_id ?? undefined,
    )
    pick(options, 'model', event.point.y)
  }
  const data = {
    'data-wall-id': hit?.id,
    'data-wall-entity': hit?.entity,
    'data-wall-floor': floor || undefined,
    'data-storey-id': level?.id,
    'data-wall-source': hit?.kind === 'wall' ? hit.path.id : undefined,
  }
  return {
    study,
    enabled,
    settling,
    enter,
    back,
    fit,
    building: block,
    buildings,
    lenses,
    lens,
    planLens: lens?.plan ?? lens,
    vertex,
    around,
    solo,
    panels,
    hit,
    level,
    floor,
    data,
    error: query.error,
    retry: query.refetch,
    loading: query.isFetching,
    zoom,
    inspect,
    next,
    jump,
    plan,
    model,
    update,
  }
}
export type WallStudy = ReturnType<typeof useWallStudy>
export const WallContext = createContext<WallStudy | null>(null)
export const useWall = () => useContext(WallContext)
