import { contains, limits, targets, type Item, type Display } from './siteModel'
import type { XY } from './model'
import { canopyOf } from './siteCanopy'
import { edgeOnly, pathsOf } from './siteInk'

export type SurfaceClick = {
  view: 'plan' | 'model'
  cursor: XY
  ground?: XY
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
// A small world-space index is shared by Konva and Three. A query checks
// paths in one bucket, not the CAD documents, texture colours or scene mesh.
export function buildHitIndex(
  items: Item[],
  filter: Pick<Display, 'compare' | 'solo' | 'layer'>,
) {
  const buckets = new Map<string, Region[]>(),
    large: Region[] = []
  const shown = targets(items, filter)
  for (const [order, item] of shown.entries()) {
    if (!item.fixture && !item.area && !item.annex) continue
    const paths = pathsOf(item)
    if (!paths.length) continue
    const bounds = limits(paths.flat())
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
  function hit({ front, ground: p, pixelsPerMetre }: SurfaceClick) {
    const choices: Choice[] = []
    if (front && allowed.has(front))
      choices.push({ item: front, hit: 'symbol' })
    if (!p || !p.every(Number.isFinite) || !(pixelsPerMetre > 0)) return choices
    const [x, y] = p
    const margin = Math.min(0.12, 1.25 / pixelsPerMetre)
    const bin =
      buckets.get(key(Math.floor(x / cell), Math.floor(y / cell))) ?? []
    const hits: { c: Choice; priority: number; order: number }[] = []
    for (const { item, paths, bounds, order } of [...bin, ...large]) {
      if (
        item === front ||
        Math.abs(bounds.cx - x) > bounds.width / 2 + 0.4 ||
        Math.abs(bounds.cy - y) > bounds.height / 2 + 0.4
      )
        continue
      if (item.annex) {
        // Source strokes are finite. The display tolerance is in CSS pixels,
        // not a closure rule or a replacement for measured CAD widths.
        const { label, hatch, source, area_m2 } = item.annex
        const r =
          Math.min(0.26, 2.6 / pixelsPerMetre) +
          Math.min(0.12, (source.stroke_m ?? 0) / 2)
        const distance2 = inkDistance2(p, paths[0], r, false, true)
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
          inkDistance2(p, line, halfInk + margin, !!area && !edgeOnly(item)),
        ),
      )
      const inside = area
        ? !edgeOnly(item) &&
          area.polygons.some(
            (poly) =>
              poly.length &&
              contains(p, poly[0]) &&
              !poly.slice(1).some((hole) => contains(p, hole)),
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

export function repeatIndex(
  previous: Stack | undefined,
  next: Stack,
  chosen: string,
) {
  if (
    !previous ||
    previous.view !== next.view ||
    Math.hypot(
      previous.cursor[0] - next.cursor[0],
      previous.cursor[1] - next.cursor[1],
    ) > 2 ||
    !next.choices.length ||
    previous.choices.length !== next.choices.length ||
    next.choices.some((c, i) => c.item !== previous.choices[i].item)
  )
    return 0
  return (
    (next.choices.findIndex((c) => c.item.id === chosen) + 1) %
    next.choices.length
  )
}
