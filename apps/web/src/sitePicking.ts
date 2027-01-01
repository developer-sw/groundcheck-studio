import {
  contains,
  limits,
  radius,
  targets,
  type Item,
  type Display,
} from './siteModel'
import type { XY } from './model'
import { canopyOf } from './siteCanopy'
import { edgeOnly, pathsOf } from './siteInk'
import { machineBounds, nearMachine } from './siteEquipment'

export type SurfaceClick = {
  view: 'plan' | 'model'
  cursor: XY
  ground?: XY
  drawing?: XY
  datum?: XY
  pixelsPerMetre: number
  front?: Item
}
export type Choice = {
  item: Item
  hit: 'symbol' | 'edge' | 'inside' | 'outline' | 'label' | 'hatch'
}
export type Stack = {
  view: SurfaceClick['view']
  cursor: XY
  choices: Choice[]
  via?: 'first' | 'repeat' | 'list'
}

function inkDistance2(
  p: XY,
  line: XY[],
  r: number,
  close: boolean,
  nearest = false,
) {
  const [x, y] = p
  let best = Infinity
  for (let j = close ? 0 : 1; j < line.length; j++) {
    const a = line[j === 0 ? line.length - 1 : j - 1],
      b = line[j]
    if (
      x < Math.min(a[0], b[0]) - r ||
      x > Math.max(a[0], b[0]) + r ||
      y < Math.min(a[1], b[1]) - r ||
      y > Math.max(a[1], b[1]) + r
    )
      continue
    const dx = b[0] - a[0],
      dy = b[1] - a[1],
      u = x - a[0],
      v = y - a[1]
    const t = Math.max(
      0,
      Math.min(1, (dx * u + dy * v) / (dx * dx + dy * dy || 1)),
    )
    const distance = (u - dx * t) ** 2 + (v - dy * t) ** 2
    if (distance <= r * r) {
      if (!nearest) return distance
      best = Math.min(best, distance)
    }
  }
  return best
}
function closed(line: XY[]) {
  const [x, y] = line[0],
    [u, v] = line[line.length - 1]
  return line.length > 3 && x === u && y === v
}
const cell = 12
const key = (a: number, b: number) => a + ',' + b
type Region = {
  item: Item
  paths: XY[][]
  bounds: ReturnType<typeof limits>
  order: number
}
const rank = {
  detail: 0,
  site: 0,
  artificial: 1,
  natural: 2,
  paving: 3,
  water: 4,
  shrub: 5,
  groundcover: 6,
}
/** Keep Konva's circle and the independent pointer check in the same units. */
export function planSymbolRadius(item: Item, scale: number, raw = false) {
  if (item.equipment) return Math.max(3.5 / scale, 0.045)
  if (item.fixture)
    return Math.max(3.5 / scale, Math.min(1.3, item.fixture.width_m / 2))
  return Math.max(2.2 / scale, item.tree ? radius(item.tree, raw) : 0.4)
}

// A small world-space index is shared by Konva and Three. A query checks
// paths in one bucket, not the CAD documents, texture colours or scene mesh.
export function buildHitIndex(
  items: Item[],
  filter: Pick<Display, 'compare' | 'solo' | 'layer'> &
    Partial<Pick<Display, 'raw' | 'equipment'>>,
) {
  const buckets = new Map<string, Region[]>(),
    large: Region[] = []
  const shown = targets(items, filter)
  for (const [order, item] of shown.entries()) {
    if (
      !item.fixture &&
      !item.area &&
      !item.annex &&
      !item.street &&
      !item.route
    )
      continue
    const paths = item.equipment
      ? [machineBounds(item.equipment)]
      : pathsOf(item)
    if (!paths.length || !paths[0]?.length) continue
    const bounds = limits(
      item.annex?.ribbon
        ? [...paths.flat(), ...item.annex.ribbon.ring]
        : paths.flat(),
    )
    const { cx, cy, width, height } = bounds
    const row = { item, paths, bounds, order }
    const x = Math.floor((cx - width / 2 - 0.4) / cell),
      y = Math.floor((cy - height / 2 - 0.4) / cell)
    const r = Math.floor((cx + width / 2 + 0.4) / cell),
      t = Math.floor((cy + height / 2 + 0.4) / cell)
    if (
      !Number.isSafeInteger(x) ||
      !Number.isSafeInteger(y) ||
      !Number.isSafeInteger(r) ||
      !Number.isSafeInteger(t) ||
      (r - x + 1) * (t - y + 1) > 256
    ) {
      large.push(row)
      continue
    }
    for (let i = x; i <= r; i++)
      for (let j = y; j <= t; j++) {
        const k = key(i, j)
        let bin = buckets.get(k)
        if (!bin) buckets.set(k, (bin = []))
        bin.push(row)
      }
  }
  const allowed = new Set(shown)
  function hit({
    view,
    front,
    ground: p,
    drawing,
    datum,
    pixelsPerMetre,
  }: SurfaceClick) {
    // A blended hit-canvas pixel can decode to another registered shape.
    // Only accept a plan symbol whose drawn circle reaches the pointer.
    // An inclined 3D ray can legitimately hit a crown well away from its
    // ground intersection, so keep the mesh/instance hit in that view.
    if (front && view === 'plan') {
      if (!p || !p.every(Number.isFinite) || !(pixelsPerMetre > 0)) return []
      const reach = planSymbolRadius(front, pixelsPerMetre, filter.raw)
      const stroke = front.fixture ? 0.85 / 2 : 0
      const d = Math.hypot(front.xy[0] - p[0], front.xy[1] - p[1])
      if (d > reach + (stroke + Math.SQRT1_2) / pixelsPerMetre)
        front = undefined
    }
    const choices: Choice[] = []
    if (front && allowed.has(front))
      choices.push({ item: front, hit: 'symbol' })
    if (!p || !p.every(Number.isFinite) || !(pixelsPerMetre > 0)) return choices
    const [x, y] = p
    const margin = Math.min(0.12, 1.25 / pixelsPerMetre)
    const binAt = ([u, v]: XY) =>
      buckets.get(key(Math.floor(u / cell), Math.floor(v / cell)))
    const bin = binAt(p)
    const plane = drawing ?? p
    const next = binAt(plane)
    const exact = datum ? binAt(datum) : bin
    const regions =
      bin === next && bin === exact
        ? [...(bin ?? []), ...large]
        : new Set([...(bin ?? []), ...(next ?? []), ...(exact ?? []), ...large])
    const hits: { c: Choice; priority: number; order: number }[] = []
    for (const { item, paths, bounds, order } of regions) {
      const point =
        item.surface || item.route
          ? (datum ?? p)
          : item.equipment || item.street
            ? plane
            : p
      if (
        item === front ||
        Math.abs(bounds.cx - point[0]) > bounds.width / 2 + 0.4 ||
        Math.abs(bounds.cy - point[1]) > bounds.height / 2 + 0.4
      )
        continue
      if (item.route) {
        const r = Math.min(0.34, 3.6 / pixelsPerMetre)
        let distance = Infinity
        for (const path of paths)
          distance = Math.min(
            distance,
            inkDistance2(point, path, r, false, true),
          )
        if (Number.isFinite(distance))
          hits.push({
            c: { item, hit: 'edge' },
            priority: -4 - distance,
            order,
          })
        continue
      }
      if (item.street) {
        const r = Math.min(0.15, 2.75 / pixelsPerMetre)
        const edge = paths.some((path) =>
          Number.isFinite(inkDistance2(point, path, r, true)),
        )
        const inside = paths.some((path) => contains(point, path))
        if (edge || inside) {
          // Edge clicks reach the complete facility, interior clicks the
          // corresponding bay. Keep both available in the overlap stack.
          const whole = item.street.part === undefined
          hits.push({
            c: { item, hit: edge ? 'edge' : 'inside' },
            priority: whole === edge ? 28.5 : 27.5,
            order,
          })
        }
        continue
      }
      if (item.equipment) {
        const r = Math.min(0.25, 3 / pixelsPerMetre)
        const symbol =
          Math.hypot(item.xy[0] - point[0], item.xy[1] - point[1]) <=
          Math.max(0.12, r)
        const distance = nearMachine(item.equipment, point, r, filter.equipment)
        if (symbol || Number.isFinite(distance))
          hits.push({
            c: { item, hit: symbol ? 'symbol' : 'edge' },
            priority: symbol ? 29 : 28 - distance,
            order,
          })
        continue
      }
      if (item.annex) {
        // Source strokes are finite. The display tolerance is in CSS pixels,
        // not a closure rule or a replacement for measured CAD widths.
        const { label, hatch, source, area_m2, ribbon } = item.annex
        const r =
          Math.min(0.26, 2.6 / pixelsPerMetre) +
          (ribbon ? 0 : Math.min(0.12, (source.stroke_m ?? 0) / 2))
        const axis = inkDistance2(p, paths[0], r, false, true)
        const distance2 =
          !ribbon || Number.isFinite(axis)
            ? axis
            : contains(p, ribbon.ring)
              ? 0
              : inkDistance2(p, ribbon.ring, r, true, true)
        const edge = Number.isFinite(distance2)
        const inside =
          (label || (hatch && area_m2 && source.closed)) &&
          contains(p, paths[0])
        const atText = label && Math.hypot(x - item.xy[0], y - item.xy[1]) <= r
        if (edge || inside || atText) {
          // Leave previously reachable surface hits ahead of a new overlap.
          const priority = label ? -0.5 : edge ? -1 - distance2 : -3
          const hit = label ? 'label' : edge ? 'edge' : 'hatch'
          hits.push({ c: { item, hit }, priority, order })
        }
        continue
      }
      const area = item.area,
        parking = item.fixture?.kind === 'parking',
        roof = item.fixture?.kind === 'pergola',
        frame = canopyOf(item.fixture)?.frame
      // Match the actual plan strokes (CSS pixels and drawing metres).
      const halfInk = area
        ? area.kind === 'water'
          ? 0.16
          : 0.06
        : parking
          ? 0.0575
          : 0.0475
      const ink = paths.some((line) =>
        Number.isFinite(
          inkDistance2(
            point,
            line,
            halfInk + margin,
            !!area && !edgeOnly(item),
          ),
        ),
      )
      const inside = area
        ? !edgeOnly(item) &&
          (item.surface?.polygons ?? area.polygons).some(
            (poly) =>
              poly.length &&
              contains(point, poly[0]) &&
              !poly.slice(1).some((hole) => contains(point, hole)),
          )
        : frame
          ? contains(p, frame.corners)
          : parking &&
            paths.some(
              (line, j) =>
                item.symbol?.children[j]?.closed !== false &&
                closed(line) &&
                contains(p, line),
            )
      const symbol =
        !area &&
        !parking &&
        !roof &&
        Math.hypot(item.xy[0] - x, item.xy[1] - y) < 0.34
      if (!ink && !inside && !symbol) continue
      const detail = area?.kind === 'detail'
      const c: Choice = {
        item,
        hit: ink ? 'edge' : detail ? 'outline' : inside ? 'inside' : 'symbol',
      }
      // Preserve foreground objects. A dashed, unfilled detail is reached
      // behind a painted surface, but remains pickable in open space.
      const priority =
        (inside || symbol ? 20 : 0) + (area ? rank[area.kind] : parking ? 8 : 9)
      hits.push({ c, priority, order })
    }
    hits.sort((a, b) => b.priority - a.priority || b.order - a.order)
    return choices.concat(hits.map((h) => h.c))
  }
  return hit
}

// Pointer state belongs to the canvas, even when a panel or the page moves.
export function canvasPoint(
  event: Pick<MouseEvent, 'clientX' | 'clientY'>,
  bounds: Pick<DOMRect, 'left' | 'top'>,
): XY {
  return [event.clientX - bounds.left, event.clientY - bounds.top]
}

export function samePick(previous: Stack | undefined, next: Stack) {
  return (
    !!previous &&
    previous.view === next.view &&
    Math.hypot(
      previous.cursor[0] - next.cursor[0],
      previous.cursor[1] - next.cursor[1],
    ) <= 2 &&
    next.choices.length > 0 &&
    previous.choices.length === next.choices.length &&
    next.choices.every((c, i) => c.item === previous.choices[i].item)
  )
}

export function repeatIndex(
  previous: Stack | undefined,
  next: Stack,
  chosen: string,
) {
  if (!samePick(previous, next)) return 0
  return (
    (next.choices.findIndex((c) => c.item.id === chosen) + 1) %
    next.choices.length
  )
}
