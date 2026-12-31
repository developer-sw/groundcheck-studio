import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read } from './api'
import { entryEvidence } from './entranceEvidence'
import { buildingLinesQuery } from './buildingLines'
import { useLandscape, type ViewLenses } from './siteModel'
import { useSun, useSunCamera } from './sunContext'
import { useUI, type Entity, type XY } from './model'
import {
  box,
  exteriorIndex,
  greenPick,
  linework,
  measure,
  type Aim,
  type Study,
  type Block,
  type Topic,
  type Pick,
  type Match,
  type Entry,
} from './campusGeometry'

type Home = {
  scope: string
  plan?: ReturnType<NonNullable<ViewLenses['plan']>['read']>
  orbit?: ReturnType<NonNullable<ViewLenses['orbit']>['read']>
}
const empty = { marks: [], matches: [] }
function frame(b: Block, topic: Topic, cluster: number): Aim {
  if (topic === 'entry')
    return {
      ...box(b.shape[0], 3),
      low: 0,
      high: 0.4,
      direction: [0.1, 2, 0.24],
    }
  const ext = b.extensions[cluster]
  const grid = b.grids[cluster]
  if (topic === 'tiles' && grid)
    return {
      ...box(
        grid.items.flatMap((t) => t.corners),
        0.39,
      ),
      low: 0,
      high: 0.3,
      direction: [0.48, 1.8, 0.54],
    }
  if (topic === 'passage')
    return {
      ...box(b.shape[0], 6),
      low: 0,
      high: 8,
      direction: [0.38, 1.7, 0.8],
    }
  if (topic === 'projection' && ext)
    return {
      ...box(
        ext.items.flatMap((p) => p.rings[0]),
        1.4,
      ),
      low: 0,
      high: 5,
      direction: [1.1, 1.6, 0.32],
    }
  return {
    ...box(b.shape[0], 1.6),
    low: b.base,
    high: b.base + (b.height ?? 2),
    direction: [1.5, 0.76, 0.46],
  }
}

export function useCampusEvidence(
  project: string,
  revision: string,
  entities: Entity[],
  facades: Domain['FacadeReview'] | undefined,
  eligible: boolean,
) {
  const landscape = useLandscape()
  const solar = useSun(),
    sunCamera = useSunCamera()
  const site = landscape?.site
  const selected = useUI((u) => u.selected)
  const only = site?.binding_sha256
  const branch = site?.branch_id,
    context = site?.review_context_id
  const enabled =
    eligible &&
    !!site &&
    !!only &&
    !site.comparison_only &&
    site.scene_revision_id === revision
  const query = useQuery({
    queryKey: ['building-details', project, revision, branch, context, only],
    enabled,
    retry: false,
    staleTime: 60000,
    gcTime: 90000,
    refetchOnWindowFocus: false,
    queryFn: async ({ signal }) => {
      const result = read(
        await api.GET(
          '/projects/{project_id}/scenes/{revision_id}/building-details',
          {
            params: {
              path: { project_id: project, revision_id: revision },
              query: {
                branch_id: branch,
                review_context_id: context,
                binding_sha256: only!,
              },
            },
            signal,
          },
        ),
      )
      if (
        !site ||
        result.edition !== 'cad-exterior-plan-v3' ||
        result.project_id !== project ||
        result.scene_revision_id !== revision ||
        result.branch_id !== branch ||
        result.review_context_id !== context ||
        result.binding_sha256 !== only ||
        result.calibration_id !== site.calibration_id ||
        result.matrix.length !== site.matrix.length ||
        !result.matrix.every((value, i) => value === site.matrix[i]) ||
        result.drawings.length !== 2 ||
        !result.drawings.every(
          (d, i) =>
            d.role === (i === 0 ? 'base' : 'green') &&
            d.role === site.drawings[i]?.role &&
            d.source_version_id === site.drawings[i]?.source_version_id &&
            d.sha256 === site.drawings[i]?.sha256,
        )
      )
        throw Error('건축 상세의 장면·도면·검토 판본이 다릅니다.')
      return result
    },
  })
  const ready = enabled && !query.isError ? query.data : undefined
  const library = useMemo(
    () => ready && exteriorIndex(ready, entities, facades),
    [ready, entities, facades],
  )
  const available =
    !!library &&
    landscape?.on &&
    !landscape.display.hide &&
    !landscape.moving &&
    !solar &&
    !sunCamera
  const scope = JSON.stringify([
    project,
    revision,
    branch,
    context,
    only,
    selected,
    landscape?.active?.id,
    landscape?.near,
    landscape?.display,
  ])
  const [local, set] = useState<Study>()
  const study = available && local?.scope === scope ? local : undefined
  const home = useRef<Home | undefined>(undefined)
  const pending = useRef(0)
  useEffect(() => {
    if (!available || local?.scope !== scope) {
      set(undefined)
      home.current = undefined
    }
  }, [scope, available, local?.scope])
  useEffect(
    () => () => cancelAnimationFrame(pending.current),
    [scope, available],
  )
  const b = study && library?.buildings.find((t) => t.id === study.entity)
  const profile = study && b?.profiles[study.profile]
  const ruler = useMemo(
    () =>
      study?.topic === 'passage' && profile && library && b
        ? measure(profile, library.paths, b.origin, study.ordinate)
        : undefined,
    [study?.topic, profile, library, b, study?.ordinate],
  )
  const { marks: exterior, matches } = useMemo(
    () => (study && library && b ? linework(library, b, study) : empty),
    [
      study?.topic,
      b,
      library,
      study?.green,
      study?.profile,
      study?.hits,
      study?.index,
    ],
  )
  const entryMode = study?.topic === 'entry'
  const entryQuery = useQuery({
    ...buildingLinesQuery(project, revision),
    enabled: entryMode,
    staleTime: 60000,
  })
  const entrance = useMemo(
    () =>
      entryMode && library && b
        ? entryEvidence(
            b,
            library.data,
            entryQuery.isError ? undefined : entryQuery.data,
          )
        : undefined,
    [b, entryMode, entryQuery.data, entryQuery.isError, library],
  )
  const marks = useMemo(
    () => (entrance ? [...exterior, ...entrance.marks] : exterior),
    [exterior, entrance],
  )
  const hit = study?.hits[study.index]
  const opening = hit && entrance?.opened.find((v) => v.id === hit.id)
  const path = hit && library?.paths.get(hit.id)
  const tile = hit && library?.tiles.get(hit.id)
  const note = hit && library?.notes.get(hit.id)
  const lenses = landscape?.lenses

  function enter(
    block: Block,
    topic: Topic,
    cluster = 0,
    selection?: Pick,
    from: Entry = 'guide',
  ) {
    if (!available) return
    cancelAnimationFrame(pending.current)
    if (!study)
      home.current = {
        scope,
        plan: lenses?.plan?.read(),
        orbit: lenses?.orbit?.read(),
      }
    const initial =
      selection?.id ??
      (topic === 'tiles'
        ? block.grids[cluster]?.items[0]?.id
        : topic === 'passage'
          ? block.pilotis[0]?.id
          : topic === 'projection'
            ? block.extensions[cluster]?.items[0]?.id
            : undefined)
    set({
      scope,
      entity: block.id,
      topic,
      cluster,
      aim: frame(block, topic, cluster),
      mode:
        topic === 'tiles' || topic === 'projection' || topic === 'entry'
          ? 'plane'
          : 'shell',
      hits: initial ? [selection ?? { id: initial }] : [],
      index: 0,
      profile: 0,
      ordinate: 0,
      cut: 0.87,
      green: false,
      from,
    })
  }
  function update(change: Partial<Study>) {
    set((s) => (s?.scope === scope ? { ...s, ...change } : s))
  }
  function select(hits: Pick[], from: Entry = 'guide') {
    if (!hits.length) return
    const index =
      study &&
      study.from === from &&
      hits.length === study.hits.length &&
      hits.every(
        (v, i) =>
          v.id === study.hits[i].id &&
          v.edge === study.hits[i].edge &&
          v.overlap === study.hits[i].overlap,
      )
        ? (study.index + 1) % hits.length
        : 0
    update({ hits, index, from })
  }
  function selectOverlap(m: Match, from: Entry = 'guide') {
    update({ green: true })
    select([greenPick(m)], from)
  }
  function search(id: string) {
    if (!b || !library) return
    if (library.paths.get(id)?.role !== 'green') {
      select([{ id }], 'search')
      return
    }
    // Prefer the measured passage itself, then a visible match, then
    // another confirmed overlap for this building. Never infer edge zero.
    const candidates = b.pairs.filter((m) => m.green_id === id)
    const choice =
      (study?.topic === 'passage' &&
        candidates.find((m) =>
          profile?.sides.some(
            (s) => s.arc === m.base_id || s.line === m.base_id,
          ),
        )) ||
      matches.find((m) => m.green_id === id) ||
      candidates[0]
    if (choice) selectOverlap(choice, 'search')
  }
  function toggleGreen() {
    if (!study?.green) return update({ green: true })
    // Do not retain a cycle entry for strokes that are no longer visible.
    update({
      green: false,
      hits: hit && hit.overlap == null ? [hit] : [],
      index: 0,
    })
  }
  const segment =
    hit?.overlap == null
      ? undefined
      : marks.find((m) => m.overlap === hit.overlap)
  function refocus() {
    if (!study || !b || !library) return
    const points =
      tile?.corners ??
      opening?.edges.flatMap((e) => e.points) ??
      (note?.approximate_bounds.length ? note.approximate_bounds : undefined) ??
      segment?.points ??
      (path?.role === 'base'
        ? hit?.edge == null
          ? library.shapes.get(path.id)?.flat()
          : library.shapes.get(path.id)?.[hit.edge]
        : undefined) ??
      b.parts.find((v) => v.id === hit?.id)?.rings[0]
    if (!points?.length) return
    update({
      aim: {
        ...box(points, tile ? 0.12 : 0.6),
        direction: [0.2, 2, 0.42],
        low: 0,
        high: tile ? 0.1 : 1,
      },
      mode: 'plane',
    })
  }
  function back() {
    const pose = home.current
    set(undefined)
    home.current = undefined
    if (!pose || pose.scope !== scope || !lenses) return
    cancelAnimationFrame(pending.current)
    pending.current = requestAnimationFrame(() => {
      pending.current = requestAnimationFrame(() => {
        if (pose.plan) lenses.plan?.write(pose.plan)
        if (pose.orbit) lenses.orbit?.write(pose.orbit)
      })
    })
  }
  useEffect(() => {
    if (!study) return
    function close(ev: KeyboardEvent) {
      if (
        ev.key === 'Escape' &&
        !document.querySelector('dialog[open]') &&
        !ev.defaultPrevented
      )
        back()
    }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  })
  function findGrid(id: string, from: Entry) {
    if (study) return select([{ id }], from)
    for (const block of library?.buildings ?? []) {
      const i = block.grids.findIndex((g) => g.items.some((t) => t.id === id))
      if (i >= 0) return enter(block, 'tiles', i, { id }, from)
    }
  }
  function showNote(id: string, from: Entry) {
    if (study) return select([{ id }], from)
    const block = library?.buildings.find((x) =>
      x.pilotis.some((n) => n.id === id),
    )
    if (block) enter(block, 'passage', 0, { id }, from)
  }
  const markers = useMemo(
    () => library?.buildings.flatMap((t) => t.pilotis) ?? [],
    [library],
  )
  const reference = study && b && hit && b.parts.find((p) => p.id === hit.id)
  const aim = (points: XY[], margin = 0.6) =>
    update({
      aim: {
        ...box(points, margin),
        direction: [0.18, 2, 0.3],
        low: 0,
        high: 1,
      },
    })
  return {
    scope,
    project,
    revision,
    query,
    available,
    enabled,
    library,
    b,
    study,
    enter,
    back,
    select,
    selectOverlap,
    search,
    toggleGreen,
    segment,
    update,
    refocus,
    findGrid,
    showNote,
    markers,
    marks,
    matches,
    hit,
    path,
    tile,
    note,
    reference,
    ruler,
    profile,
    aim,
    entrance,
    entryQuery,
    opening,
  }
}
export type Campus = ReturnType<typeof useCampusEvidence>
export const CampusContext = createContext<Campus | null>(null)
export const useCampus = () => useContext(CampusContext)
