import type { Domain } from '@groundcheck/contracts'
import type { Entity, XY, XYZ } from './model'
import type { Focus } from './siteModel'
import { contains } from './siteModel'
import { distance } from './buildingLines'
import { resolveBuilding } from './buildingHeight'

export type Survey = Domain['BuildingDetailReview']
export type Path = Domain['ExteriorStroke']
export type Grid = Domain['ExteriorGrid']
export type Note = Domain['ExteriorNote']
export type Edge = Domain['ExteriorEdge']
export type Profile = Domain['ExteriorProfile']
export type Aim = Focus & { direction: XYZ; low: number; high: number }
// One green edge may meet more than one finite stretch of a base path.
// The overlap index lives only within this immutable survey and view.
export type Pick = { id: string; edge?: number; overlap?: number }
export type Match = Survey['matches'][number] & { overlap: number }
export function matchesPick(mark: Pick, hit?: Pick) {
  return mark.id === hit?.id && mark.overlap === hit.overlap
}
export const greenPick = (m: Match): Pick => ({
  id: m.green_id,
  edge: m.green_edge,
  overlap: m.overlap,
})
export type Mark = Pick & { points: XY[]; ink: string; dashed?: boolean }
export type Topic = 'tiles' | 'projection' | 'passage' | 'site' | 'entry'
export type Mode = 'shell' | 'cut' | 'plane'
export type Entry = 'plan' | 'model' | 'guide' | 'search'
export type Study = {
  scope: string
  topic: Topic
  entity: string
  profile: number
  cluster: number
  aim: Aim
  mode: Mode
  cut: number
  // Plan ordinate relative to the original footprint minimum, never a Z value.
  ordinate: number
  green: boolean
  hits: Pick[]
  index: number
  from: Entry
}
const tau = Math.PI * 2
export const ink = {
  source: '#115b71',
  hidden: '#83669b',
  active: '#d7470e',
  grid: '#f7bf41',
  green: '#168249',
  arc: '#0064b6',
  line: '#10568d',
  axis: '#af3e78',
  shell: '#183840',
  floor: ['#e69641', '#29a792', '#757dc7', '#c46890'],
}

export function box(points: XY[], margin = 0): Focus {
  let left = Infinity,
    right = -Infinity,
    bottom = Infinity,
    top = -Infinity
  for (const [x, y] of points) {
    left = Math.min(left, x)
    right = Math.max(right, x)
    bottom = Math.min(bottom, y)
    top = Math.max(top, y)
  }
  return {
    cx: (left + right) / 2,
    cy: (top + bottom) / 2,
    width: Math.max(0.01, right - left + 2 * margin),
    height: Math.max(0.01, top - bottom + 2 * margin),
  }
}
export const center = (f: Focus): XY => [f.cx, f.cy]
export const datum = (f: Focus): XY => [f.cx - f.width / 2, f.cy - f.height / 2]
export const close = (ring: XY[]) => [...ring, ring[0]]
const d = (a: XY, b: XY) => Math.hypot(a[0] - b[0], a[1] - b[1])
export function area(rings: XY[][]) {
  const ring = (r: XY[]) => {
    const [x, y] = r[0]
    return (
      Math.abs(
        r.reduce((v, p, i) => {
          const q = r[(i + 1) % r.length]
          return v + (p[0] - x) * (q[1] - y) - (q[0] - x) * (p[1] - y)
        }, 0),
      ) / 2
    )
  }
  return ring(rings[0]) - rings.slice(1).reduce((v, r) => v + ring(r), 0)
}
export function arcPoint(edge: Edge, t: number): XY {
  const { start: a, end: b, center: c, sweep_rad: s } = edge
  if (t <= 0) return a
  if (t >= 1) return b
  if (!c || !s) return [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]
  const dx = a[0] - c[0],
    dy = a[1] - c[1],
    m = -2 * Math.sin((s * t) / 2) ** 2,
    n = Math.sin(s * t)
  return [a[0] + dx * m - dy * n, a[1] + dy * m + dx * n]
}
// Chords are only for display. Isolation and authority retain the original arcs.
export function sample(edge: Edge, from = 0, to = 1) {
  const count =
    edge.radius_m && edge.sweep_rad
      ? Math.max(
          1,
          Math.min(
            16384,
            Math.ceil(
              Math.abs(edge.sweep_rad * (to - from)) /
                (4 *
                  Math.asin(
                    Math.sqrt(Math.min(0.5, 0.00005 / (2 * edge.radius_m))),
                  )),
            ),
          ),
        )
      : 1
  return Array.from({ length: count + 1 }, (_, i) =>
    arcPoint(edge, from + ((to - from) * i) / count),
  )
}

function inSweep(edge: Edge, p: XY) {
  const c = edge.center!,
    a = edge.start,
    s = edge.sweep_rad!
  const angle = (pt: XY) => Math.atan2(pt[1] - c[1], pt[0] - c[0])
  const sweep = ((angle(p) - angle(a)) * Math.sign(s) + tau) % tau
  return sweep <= Math.abs(s) + 1e-10 || tau - sweep <= 1e-10
}
export function intersections(edge: Edge, axis: 0 | 1, value: number): XY[] {
  const { start: a, end: b, center: c, radius_m: r } = edge
  const normal = axis === 1 ? 0 : 1
  if (!c || !r) {
    const delta = b[axis] - a[axis]
    if (Math.abs(delta) < 1e-10) return []
    const t = (value - a[axis]) / delta
    return t >= -1e-10 && t <= 1 + 1e-10 ? [arcPoint(edge, t)] : []
  }
  const h = value - c[axis]
  if (Math.abs(h) > r + 1e-10) return []
  const offset = Math.sqrt(Math.max(0, (r - h) * (r + h)))
  return (offset ? [offset, -offset] : [0])
    .map((d) => {
      const p: XY = [0, 0]
      p[axis] = value
      p[normal] = c[normal] + d
      return p
    })
    .filter((p) => inSweep(edge, p))
}
export function measure(
  profile: Profile,
  paths: Map<string, Path>,
  origin: XY,
  local: number,
) {
  const k = profile.axis === 'Y' ? 1 : 0
  const along = 1 - k
  const value = origin[k] + local
  const sources = profile.sides.map((s) =>
    [s.line, s.arc].map((id) => paths.get(id)!),
  )
  const range = sources.map((list) => {
    const found: { point: XY; path: Path }[] = []
    for (const path of list)
      for (const edge of path.edges)
        for (const p of intersections(edge, k, value))
          if (!found.some((h) => d(h.point, p) < 1e-8))
            found.push({ point: p, path })
    return found
  })
  const valid = range.every((v) => v.length === 1)
  const width = valid
    ? Math.abs(range[0][0].point[along] - range[1][0].point[along])
    : null
  const middle = (profile.straight_range[0] + profile.straight_range[1]) / 2
  const reference = sources.map(
    ([path]) => intersections(path.edges[0], k, middle)[0],
  )
  const straight = reference.every(Boolean)
    ? Math.abs(reference[0][along] - reference[1][along])
    : null
  return { range, valid, width, straight, k, along, value }
}

function cluster<T>(items: T[], touch: (a: T, b: T) => boolean) {
  const groups: T[][] = []
  for (const item of items) {
    const combined = [item]
    for (let i = groups.length - 1; i >= 0; i--)
      if (groups[i].some((x) => touch(item, x)))
        combined.push(...groups.splice(i, 1)[0])
    groups.push(combined)
  }
  return groups
}
function touching(a: XY[], b: XY[]) {
  return a.some((p) => b.some((q) => d(p, q) < 1e-4))
}
function sortXY(a: Focus, b: Focus) {
  return Math.abs(a.cy - b.cy) > 1e-4 ? a.cy - b.cy : a.cx - b.cx
}
export function gridGroups(tiles: Grid[]) {
  const centers = new Map(tiles.map((t) => [t, box(t.corners)]))
  // Quantized buckets accelerate a proximity test only. They never become
  // an identity or alter the coordinates of a corner or marker.
  const owner = tiles.map((_, i) => i)
  const root = (i: number): number => {
    while (i !== owner[i]) {
      owner[i] = owner[owner[i]]
      i = owner[i]
    }
    return i
  }
  const buckets = new Map<string, { i: number; p: XY }[]>()
  tiles.forEach((tile, i) =>
    tile.corners.forEach((p) => {
      const [x, y] = p.map((v) => Math.floor(v * 1e4))
      for (let a = x - 1; a <= x + 1; a++)
        for (let b = y - 1; b <= y + 1; b++)
          for (const q of buckets.get(a + ',' + b) ?? [])
            if (d(p, q.p) < 1e-4) owner[root(i)] = root(q.i)
      const id = x + ',' + y,
        list = buckets.get(id) ?? []
      list.push({ p, i })
      buckets.set(id, list)
    }),
  )
  const groups = new Map<number, Grid[]>()
  tiles.forEach((tile, i) => {
    const k = root(i),
      list = groups.get(k) ?? []
    list.push(tile)
    groups.set(k, list)
  })
  return Array.from(groups.values(), (group) => {
    const items = group.sort((a, b) => sortXY(centers.get(a)!, centers.get(b)!))
    return { items, bounds: box(items.flatMap((t) => t.corners)) }
  }).sort((a, b) => sortXY(a.bounds, b.bounds))
}
const reason = (path: Path, entity: string) =>
  path.relations.find((r) => r.entity_id === entity)?.reason
export function exteriorIndex(
  data: Survey,
  entities: Entity[],
  facades?: Domain['FacadeReview'],
) {
  const paths = new Map(data.paths.map((p) => [p.id, p]))
  const overlaps = data.matches.map((m, overlap) => ({ ...m, overlap }))
  const tiles = new Map(data.tiles.map((t) => [t.id, t]))
  const notes = new Map(data.notes.map((n) => [n.id, n]))
  const shapes = new Map(
    data.paths.map((path) => [path.id, path.edges.map((e) => sample(e))]),
  )
  const buildings = entities.flatMap((entity) => {
    if (entity.geometry.type !== 'polygon' || entity.cad_class !== 'building')
      return []
    const id = entity.entity_id,
      model = entity.height_zones,
      shape = entity.geometry.rings
    const facade = facades?.buildings.find((b) => b.entity_id === id)
    const origin = datum(box(shape[0]))
    const parts = (model?.projection_parts ?? []).map((part, i) => {
      const z = model!.zones.find((s) => s.zone_id === part.zone_id)!
      return {
        ...part,
        id: 'projection/' + id + '/' + i,
        area: area(part.rings),
        zone: z,
        color: ink.floor[i % ink.floor.length],
      }
    })
    const extensions = cluster(parts, (p, q) =>
      touching(p.rings[0], q.rings[0]),
    )
      .map((items) => ({
        items,
        bounds: box(items.flatMap((t) => t.rings[0])),
        area: items.reduce((sum, p) => sum + p.area, 0),
      }))
      .sort((a, b) => sortXY(a.bounds, b.bounds))
    const related = (v: Grid | Path | Note) =>
      v.relations.some((r) => r.entity_id === id)
    const labels = data.notes.filter(related)
    const pilotis = labels.filter((n) =>
      facade?.pilotis?.some((v) => v.handle === n.handle),
    )
    const profiles = data.profiles.filter((p) => p.entity_id === id)
    const grids = gridGroups(data.tiles.filter(related))
    const strokes = data.paths.filter(related)
    const baseIds = new Set(
      strokes.filter((p) => p.role === 'base').map((p) => p.id),
    )
    const pairs = overlaps.filter((m) => baseIds.has(m.base_id))
    const resolved = resolveBuilding(entity)
    const base = model?.base_m ?? resolved.baseM ?? 0
    const height = model
      ? Math.max(...model.zones.map((z) => z.floors * z.floor_height_m))
      : resolved.heightM
    return [
      {
        entity,
        id,
        shape,
        origin,
        base,
        height,
        resolved,
        parts,
        extensions,
        grids,
        strokes,
        pairs,
        labels,
        pilotis,
        profiles,
        facade,
      },
    ]
  })
  // Distant locator only. Never connect the centres of two disjoint tiles
  // or diagonally touching frames. Ground meshes retain their actual size.
  const strips = gridGroups(data.tiles).flatMap(({ items }) => {
    const linear: XY[][] = []
    for (let i = 1; i < items.length; i++) {
      const left = items[i - 1].corners,
        right = items[i].corners
      if (left.filter((p) => right.some((q) => d(p, q) < 1e-4)).length === 2) {
        linear.push([center(box(left)), center(box(right))])
      }
    }
    return linear
  })
  return { data, buildings, paths, shapes, notes, tiles, strips }
}
export type Library = ReturnType<typeof exteriorIndex>
export type Block = Library['buildings'][number]

export function linework(index: Library, b: Block, state: Study) {
  const { paths, shapes } = index
  const profile = b.profiles[state.profile]
  const through = new Set(profile?.sides.flatMap((s) => [s.line, s.arc]))
  const nearby = new Set(
    profile?.sides.flatMap((s) => s.connections.map((c) => c.path_id)),
  )
  const pilot = state.topic === 'passage'
  const chosen = state.hits[state.index]?.id
  const linked = new Set(
    b.pairs.filter((m) => m.green_id === chosen).map((m) => m.base_id),
  )
  const strokes = b.strokes.filter((path) => {
    if (path.role === 'green') return false
    const kind = reason(path, b.id)
    return (
      state.topic === 'site' ||
      state.topic === 'entry' ||
      chosen === path.id ||
      linked.has(path.id) ||
      (pilot
        ? through.has(path.id) ||
          nearby.has(path.id) ||
          (kind === 'crosses' && path.edges.length < 64)
        : kind === 'projection')
    )
  })
  const shown = new Set(strokes.map((v) => v.id))
  const matches = b.pairs.filter((m) => shown.has(m.base_id))
  const marks: Mark[] = []
  const used = new Set(
    strokes.filter((p) => p.kind !== 'HATCH').map((p) => p.handle),
  )
  for (const path of strokes) {
    const ref = through.has(path.id)
    const inkColor = ref
      ? path.kind === 'ARC'
        ? ink.arc
        : ink.line
      : /HID|CEN/i.test(path.layer)
        ? ink.hidden
        : nearby.has(path.id)
          ? '#54627e'
          : ink.source
    // The association stays selectable even when a hatch follows a polyline.
    const duplicate =
      path.kind === 'HATCH' && path.boundaries.some((h) => used.has(h))
    shapes.get(path.id)!.forEach((points, edge) =>
      marks.push({
        id: path.id,
        edge,
        points,
        ink: duplicate ? '' : inkColor,
        dashed: /HID|CEN/i.test(path.layer),
      }),
    )
  }
  if (state.green)
    for (const m of matches) {
      const e = paths.get(m.green_id)!.edges[m.green_edge]
      marks.push({
        ...greenPick(m),
        ink: ink.green,
        dashed: true,
        points: sample(e, m.green_from, m.green_to),
      })
    }
  return { matches, marks }
}

export function nearby(hits: Mark[], point: XY, pixelsPerMetre: number) {
  const best = new Map<string | number, Pick & { score: number }>()
  for (const m of hits) {
    const list = m.points
    const key = m.overlap ?? m.id
    for (let j = 1; j < list.length; j++) {
      const score = distance(point, list[j - 1], list[j]) * pixelsPerMetre
      if (score > 6 || score >= (best.get(key)?.score ?? Infinity)) continue
      best.set(key, { id: m.id, edge: m.edge, overlap: m.overlap, score })
    }
  }
  return Array.from(best.values()).sort((a, b) => a.score - b.score)
}
export function pickPlane(
  b: Block,
  marks: Mark[],
  xy: XY,
  scale: number,
  overlay?: string,
): Pick[] {
  const grid = b.grids
    .flatMap((g) => g.items)
    .filter((t) => contains(xy, t.corners))
  const lines = nearby(marks, xy, scale)
  const parts = b.parts.filter(
    (p) =>
      contains(xy, p.rings[0]) &&
      !p.rings.slice(1).some((r) => contains(xy, r)),
  )
  // A label or grid has first refusal, but must not swallow a coincident
  // stroke. Preserve edge IDs for each source behind the visible overlay.
  const hits = [
    ...grid.map((t) => ({ id: t.id })),
    ...lines,
    ...parts.map((p) => ({ id: p.id })),
  ]
  return overlay
    ? [{ id: overlay }, ...hits.filter((v) => v.id !== overlay)]
    : hits
}
