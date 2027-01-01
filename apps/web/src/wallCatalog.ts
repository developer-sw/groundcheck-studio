import type { Domain } from '@groundcheck/contracts'
import {
  color,
  frame,
  distance,
  names,
  type Drawing,
  type Frame,
  type Stroke,
  type Support,
} from './buildingLines'
import { box, datum, type Aim } from './campusGeometry'
import { contains } from './siteModel'
import type { Entity, XY, XYZ } from './model'

export type Stack = Domain['WallStack']
export type Seam = Domain['WallSeam']
export type Corner = Domain['WallCorner']
type Span = Seam['spans'][number]
export type Face = 'front' | 'opposite' | 'left' | 'right'
export const faces = {
  front: '앞면',
  opposite: '반대편',
  left: '왼쪽 면',
  right: '오른쪽 면',
}
export const states = { direct: '직접 대응', near: '근접', gap: '근거 공백' }
export const ink = {
  ...color,
  direct: '#0a836f',
  near: '#b16b09',
  gap: '#c72e51',
}
export type Panel = {
  id: string
  entity: string
  wall: XY[]
  normal: XY
  low: number
  high: number
  label: string
  tone: string
} & (
  | {
      kind: 'wall'
      path: Stroke
      part: Support
      index: number
      stack?: Stack
      corner?: Corner
    }
  | { kind: 'seam'; seam: Seam; span: Span; ordinal: number; index: number }
)
export type Building = Frame & {
  panels: Panel[]
  originXY: XY
  byId: Map<string, Stroke>
}

function stepNormal(m: Frame, seam: Seam): XY | undefined {
  const [a, b] = seam.wall
  const dx = b[0] - a[0],
    dy = b[1] - a[1],
    l = Math.hypot(dx, dy)
  const k = seam.tops_m[0] < seam.tops_m[1] ? 0 : 1
  const lower = m.zones?.find((z) => z.zone_id === seam.zones[k])
  if (!l || !lower) return
  // The camera should see the high riser from the low roof. Do not assume
  // the original direction of the cut or the order of zone IDs.
  for (const delta of [0.001, 0.00001, 0.0000001])
    for (const sign of [1, -1]) {
      const u: XY = [(-sign * dy) / l, (sign * dx) / l]
      const q: XY = [
        (a[0] + b[0]) / 2 + u[0] * delta,
        (a[1] + b[1]) / 2 + u[1] * delta,
      ]
      if (
        contains(q, lower.rings[0]) &&
        !lower.rings.slice(1).some((r) => contains(q, r))
      )
        return u
    }
}
function panels(m: Frame, row: Drawing): Panel[] {
  const review = row.wall_review,
    entity = m.entity.entity_id
  const result: Panel[] = []
  const stacks = new Map<string, Stack>()
  const corners = new Map<string, Corner>()
  for (const s of review?.stacks ?? [])
    for (const k of s.supports) stacks.set(s.path_id + '/' + k, s)
  for (const c of review?.corners ?? [])
    corners.set(c.path_id + '/' + c.support, c)
  for (const path of row.paths) {
    path.supports.forEach((part, index) => {
      const id = path.id + '/' + index
      result.push({
        kind: 'wall',
        id,
        entity,
        path,
        part,
        index,
        wall: part.wall,
        normal: part.normal,
        low: part.base_m,
        high: part.top_m,
        label: names[path.role] + ' · ' + path.handle + ' / 변 ' + part.edge,
        tone: ink[path.role],
        stack: stacks.get(id),
        corner: corners.get(id),
      })
    })
  }
  review?.seams.forEach((seam, ordinal) => {
    const n = stepNormal(m, seam)
    if (!n) return
    const [a, b] = seam.wall
    const dx = b[0] - a[0],
      dy = b[1] - a[1],
      l = Math.hypot(dx, dy)
    const at = (t: number): XY => [a[0] + (dx * t) / l, a[1] + (dy * t) / l]
    seam.spans.forEach((span, index) => {
      result.push({
        kind: 'seam',
        id: entity + '/' + seam.boundary_id + '/' + index,
        entity,
        seam,
        ordinal,
        span,
        index,
        normal: n,
        wall: [at(span.start_m), at(span.end_m)],
        low: Math.min(...seam.tops_m),
        high: Math.max(...seam.tops_m),
        label:
          '단차 ' +
          (ordinal + 1) +
          ' · ' +
          states[span.state] +
          ' ' +
          Number(((span.end_m - span.start_m) * 1000).toFixed(3)) +
          ' mm',
        tone: ink[span.state],
      })
    })
  })
  return result
}

export function catalog(entities: Entity[], rows: Drawing[]): Building[] {
  const map = new Map(entities.map((e) => [e.entity_id, e]))
  return rows
    .flatMap((row) => {
      const e = map.get(row.entity_id)
      if (!e || e.geometry.type !== 'polygon') return []
      const m = frame(e, row)
      return [
        {
          ...m,
          originXY: datum(box(row.wall_review?.outline?.points ?? m.rings[0])),
          panels: panels(m, row),
          byId: new Map(row.paths.map((path) => [path.id, path])),
        },
      ]
    })
    .sort((a, b) =>
      a.entity.label.localeCompare(b.entity.label, 'ko', { numeric: true }),
    )
}

export function fromSide(b: Building, side: Face): Aim {
  const [x, y] = b.direction ?? [0, -1]
  const dirs: Record<Face, XY> = {
    front: [x, y],
    opposite: [-x, -y],
    left: [y, -x],
    right: [-y, x],
  }
  const d = dirs[side]
  return {
    ...box(b.rings[0], 2),
    direction: [d[0], 0.09, -d[1]],
    low: b.base - 0.9,
    high: b.base + Math.max(2, b.height) + 1,
  }
}

// A recess can face another wing of the same building. Check finite outline
// edges at the selected storey, starting with the face normal. Keep the camera
// outside the solid instead of making the intervening geometry non-pickable.
function sightLine(b: Building | undefined, p: Panel, z: number): XY {
  if (!b || p.kind !== 'wall') return p.normal
  const loops =
    b.zones?.flatMap((s) =>
      b.base + s.floor_height_m * s.floors > z ? s.rings : [],
    ) ?? b.rings
  const [a, c] = p.wall
  const [nx, ny] = p.normal
  const angles = [0, 15, -15, 30, -30, 45, -45, 60, -60, 75, -75]
  // Seen edge-on, a short return looks like a full, flat facade. Prefer a
  // view that also shows the adjacent frontage, subject to the same ray test.
  if (p.corner && b.direction) {
    const [x, y] = b.direction
    const side = Math.sign(nx * y - ny * x)
    if (side) angles.unshift(42 * side, 24 * side)
  }
  for (const angle of angles) {
    const co = Math.cos((angle * Math.PI) / 180),
      si = Math.sin((angle * Math.PI) / 180)
    const dx = nx * co - ny * si,
      dy = nx * si + ny * co
    const clear = [0.1, 0.5, 0.9].every((f) => {
      const x = a[0] + (c[0] - a[0]) * f,
        y = a[1] + (c[1] - a[1]) * f
      return !loops.some((r) =>
        r.some(([u, v], i) => {
          const q = r[(i + 1) % r.length]
          const tx = q[0] - u,
            ty = q[1] - v
          const den = dx * ty - dy * tx
          if (Math.abs(den) < 1e-12) return false
          const s = ((u - x) * dy - (v - y) * dx) / den
          const t = ((u - x) * ty - (v - y) * tx) / den
          return s >= 0 && s <= 1 && t > 1e-5
        }),
      )
    })
    if (clear) return [dx, dy]
  }
  return p.normal
}

export function closeUp(
  p: Panel,
  floor: number,
  bld: Building | undefined,
  macro = false,
): Aim {
  const [cx, cy, z] = centerZ(p, floor)
  const [x, y] = sightLine(bld, p, z)
  const [a, b] = p.wall
  const len = Math.hypot(a[0] - b[0], a[1] - b[1])
  const seam = p.kind === 'seam'
  const width = macro ? Math.max(0.01, len * 2.1) : Math.max(7, len * 1.28)
  const height = seam
    ? macro
      ? width
      : Math.max(width, p.high - p.low + 1)
    : Math.max(width * 0.73, 3 * p.part.storey_m)
  return {
    cx,
    cy,
    width,
    height: width,
    direction: [x, 0.06, -y],
    low: z - height / 2,
    high: z + height / 2,
  }
}

// The plan and model share the picked segment, not their magnification.
// Keep the riser visible above the low roof at a useful architectural scale.
export function seamContext(p: Extract<Panel, { kind: 'seam' }>): Aim {
  const [x, y] = p.normal
  const extent = box(p.seam.wall, 1.5)
  return {
    ...extent,
    low: p.low - 2,
    high: p.high + 1,
    direction: [x, 0.58, -y],
  }
}

export function planHits(panels: Panel[], at: XY, scale: number) {
  return panels
    .map((p) => ({ p, d: distance(at, p.wall[0], p.wall[1]) * scale }))
    .filter((v) => v.d <= 7)
    .sort((a, b) => a.d - b.d)
    .map(({ p }) => p)
}

// Called only for the closest real shell hit. Distances are metres here,
// not a forgiving radius in pixels through glazing or an opposite wall.
export function modelHits(
  panels: Panel[],
  at: XY,
  z: number,
  out: XY,
  boundary?: string,
) {
  return panels
    .filter(
      (p) =>
        p.low - 1e-5 <= z &&
        z <= p.high + 1e-5 &&
        p.normal[0] * out[0] + p.normal[1] * out[1] > 0.999 &&
        (p.kind === 'seam' ? p.seam.boundary_id === boundary : !boundary) &&
        distance(at, p.wall[0], p.wall[1]) <= 0.0001,
    )
    .sort(
      (a, b) =>
        distance(at, a.wall[0], a.wall[1]) - distance(at, b.wall[0], b.wall[1]),
    )
}

export function floorAt(p: Panel, desired: number, z?: number) {
  if (p.kind === 'seam') return 0
  const n = z == null ? desired : Math.floor((z - p.low) / p.part.storey_m) + 1
  return Math.min(p.part.floors, Math.max(1, n))
}
export function seamRefs(p: Panel) {
  return p.kind === 'seam'
    ? p.seam.references.filter(
        (v) =>
          v.end_m > p.span.start_m + 1e-9 && v.start_m < p.span.end_m - 1e-9,
      )
    : []
}

export function localPoint(p: XY, b: Building): XY {
  return [p[0] - b.originXY[0], p[1] - b.originXY[1]]
}

export function centerZ(p: Panel, floor: number): XYZ {
  const [a, b] = p.wall
  return [
    (a[0] + b[0]) / 2,
    (a[1] + b[1]) / 2,
    p.kind === 'wall'
      ? p.low + (floor - 0.5) * p.part.storey_m
      : (p.high + p.low) / 2,
  ]
}
