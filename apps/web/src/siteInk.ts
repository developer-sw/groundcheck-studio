import type { Domain } from '@groundcheck/contracts'
import type { XY } from './model'
import type { Item } from './siteModel'
import { streetInk } from './siteStreet.ts'

type Trace = Domain['SiteInkTrace']
export type InkSegment = { points: XY[]; paired: boolean }

const sag = 0.00005
// Tessellate the selected trace only. Never use this array to update an
// approved boundary. Every source edge has its own finite domain.
export function projected(t: Trace) {
  const paths: XY[][] = []
  let total = 0
  for (const e of t.edges) {
    const c = e.center,
      start = e.start
    if (e.kind === 'zero') continue
    if (!c || e.sweep_rad === undefined) {
      paths.push([start, e.end])
      continue
    }
    const u = e.major ?? [start[0] - c[0], start[1] - c[1]]
    const v = e.minor ?? [-u[1], u[0]]
    // The circle stepping bound applies under a linear contraction too.
    const r = Math.max(Math.hypot(...u), Math.hypot(...v))
    const n = Math.max(
      2,
      Math.ceil(
        Math.abs(e.sweep_rad) /
          (4 * Math.asin(Math.sqrt(Math.min(1, sag / (2 * r))))),
      ),
    )
    total += n
    if (!Number.isFinite(total) || total > 100000) return []
    const points: XY[] = [start]
    for (let i = 1; i < n; ++i) {
      // Work relative to the first endpoint. Subtracting an enormous
      // radius from a remote centre loses the finite chord.
      const startAngle = e.start_rad ?? 0
      const half = (e.sweep_rad * i) / (2 * n)
      const d = 2 * Math.sin(half)
      const x = -d * Math.sin(startAngle + half)
      const y = d * Math.cos(startAngle + half)
      points.push([
        start[0] + x * u[0] + y * v[0],
        start[1] + x * u[1] + y * v[1],
      ])
    }
    points.push(e.end)
    paths.push(points)
  }
  return paths
}
// Retain disjoint components and holes. A reflected stall is already in
// world coordinates. Its independently closed marks are ink, never holes.
export function pathsOf(item: Item) {
  if (item.route) return item.route.runs.map((r) => r.points)
  if (item.surface) return item.surface.polygons.flat()
  if (item.street) return item.street.rings
  if (item.annex) {
    const { label, points } = item.annex
    if (!label) return [points]
    const corners = label.extent.length
      ? label.extent
      : label.approximate_bounds
    return corners.length ? [[...corners, corners[0]]] : [points]
  }
  if (item.ink && edgeOnly(item)) {
    let paths = held.get(item.ink.source)
    if (!paths) {
      paths = projected(item.ink.source)
      held.set(item.ink.source, paths)
    }
    if (paths.length) return paths
  }
  return item.area?.polygons.flat() ?? item.fixture?.lines ?? []
}
export function edgeOnly(i: Item) {
  return (
    (i.area?.drawing === 'green' && i.area.repaired) ||
    (!!i.ink && !i.ink.source.closed)
  )
}

// Only unresolved outlines are queried more than once before selection.
// The reference lifetime follows the immutable trace, never a handle.
const held = new WeakMap<Trace, XY[][]>()
export function edgeMarker(item: Item): XY {
  let span = -1,
    at = item.xy
  for (const line of pathsOf(item)) {
    for (let j = 1; j < line.length; j++) {
      const a = line[j - 1],
        b = line[j]
      const length = Math.hypot(a[0] - b[0], a[1] - b[1])
      if (length > span) {
        span = length
        at = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
      }
    }
  }
  return at
}
export function selectedInk(
  item?: Item,
  paired = false,
  part?: number,
): InkSegment[] {
  if (!item || item.equipment) return []
  if (item.route) {
    const path = item.route
    const selected = part !== undefined ? path.runs[part] : undefined
    const lines = (selected ? [selected] : path.runs).map((r) => ({
      points: r.points,
      paired: false,
    }))
    if (paired) {
      const src = projected(path.source)
      for (const points of src.length ? src : pathsOf(item))
        lines.push({ points, paired: true })
    }
    return lines
  }
  if (item.surface) {
    const f = item.surface,
      edge = part !== undefined ? f.outlines[part] : undefined
    const lines = (edge ? [edge.points] : f.polygons.flat()).map((points) => ({
      points,
      paired: false,
    }))
    if (paired)
      for (const source of f.rings)
        for (const points of projected(source))
          lines.push({ points, paired: true })
    return lines
  }
  if (item.street) return streetInk(item.street, paired)
  const q = item.ink
  const primary = q && projected(q.source)
  const direct = primary?.length
    ? primary
    : pathsOf(item)
        .filter((p) => p.length >= 2)
        .map((r) => (item.area && !edgeOnly(item) ? [...r, r[0]] : r))
  const lines = direct.map((points) => ({ points, paired: false }))
  if (paired && item.annex?.band)
    for (const points of item.annex.band.spans)
      lines.push({ points, paired: true })
  if (paired && q)
    for (const other of q.base ? [q.base] : q.hatches) {
      for (const points of projected(other))
        lines.push({ points, paired: true })
    }
  return lines
}
