import type { Domain } from '@groundcheck/contracts'
import type { XY } from './model'
import type { Item } from './siteModel'
import { overviewInk } from './overviewInk.ts'

type Unit = Domain['EquipmentUnit']
type Batch = Domain['EquipmentBatch']
type Frame = Domain['EquipmentFrame']
// Screen separation only. The camera, pointer ray, strokes and highlight
// must share the same plane even at the closest oblique zoom.
export const drawingY = 0.024
export type InkRole = Batch['role']
export type InkMask = Partial<Record<InkRole | 'merged', boolean>>
export type Run = {
  frame: Frame
  batch: Batch
  points: Float64Array
  starts: Int32Array
  parts: Map<string, Domain['EquipmentRecord']>
}
export type Machine = {
  unit: Unit
  runs: Run[]
  held: { frame: Frame; source: Domain['EquipmentHold'] }[]
}
export type Trace = { run: Run; index: number }
export const enabled = (mask: InkMask | undefined, role: InkRole) =>
  mask?.[role] ?? role !== 'label'

function triples(source: string) {
  const bytes = atob(source)
  if (bytes.length % 24) throw new Error('기구 좌표 길이를 확인하세요.')
  const buffer = new Uint8Array(bytes.length)
  for (let j = 0; j < buffer.length; j++) buffer[j] = bytes.charCodeAt(j)
  if (new Uint8Array(new Uint16Array([1]).buffer)[0] === 1)
    return new Float64Array(buffer.buffer)
  const view = new DataView(buffer.buffer)
  return Float64Array.from({ length: bytes.length / 8 }, (_, i) =>
    view.getFloat64(8 * i, true),
  )
}

// The API sends each block once. Keep addresses as (frame, batch, index)
// instead of allocating paths / objects for every placed source vertex.
const drawings = new WeakMap<Unit, Machine>()
export function equipmentOf(plan?: Domain['EquipmentPlan']) {
  const result = new Map<string, Machine>()
  if (!plan?.units.length) return result
  const blocks = new Map(plan.definitions.map((b) => [b.id, b] as const))
  const records = new Map(
    plan.definitions.map(
      (b) => [b.id, new Map(b.records.map((r) => [r.handle, r]))] as const,
    ),
  )
  const decoded = new Map<Batch, Float64Array>()
  for (const unit of plan.units) {
    let machine = drawings.get(unit)
    if (!machine) {
      const runs: Run[] = [],
        held: Machine['held'] = []
      for (const frame of unit.frames) {
        const id = frame.chain.at(-1)!.definition_id
        const block = blocks.get(id)!
        for (const source of block.held) held.push({ frame, source })
        for (const batch of block.batches) {
          let raw = decoded.get(batch)
          if (!raw) decoded.set(batch, (raw = triples(batch.vertices)))
          const starts = new Int32Array(batch.counts.length + 1)
          for (let i = 0; i < batch.counts.length; i++)
            starts[i + 1] = starts[i] + batch.counts[i] * 3
          if (starts[batch.counts.length] !== raw.length)
            throw new Error('기구의 원문 구간과 정점 수가 다릅니다.')
          const m = frame.transform,
            points = new Float64Array(raw.length)
          for (let j = 0; j < raw.length; j += 3) {
            const x = raw[j],
              y = raw[j + 1],
              z = raw[j + 2]
            points[j] = m[0] * x + m[1] * y + m[2] * z + m[3]
            points[j + 1] = m[4] * x + m[5] * y + m[6] * z + m[7]
            points[j + 2] = m[8] * x + m[9] * y + m[10] * z + m[11]
          }
          runs.push({ frame, batch, starts, points, parts: records.get(id)! })
        }
      }
      machine = { unit, runs, held }
      drawings.set(unit, machine)
    }
    result.set(unit.path, machine)
  }
  return result
}

export function visit(
  run: Run,
  draw: (p: Float64Array, first: number, end: number) => void,
  only?: number,
) {
  const { starts, points, batch, parts } = run
  for (
    let i = only ?? 0;
    i < (only == null ? batch.counts.length : only + 1);
    i++
  ) {
    let from = starts[i]
    const loops = parts.get(batch.handles[i])?.parts
    if (!loops) draw(points, from, starts[i + 1])
    else
      for (const count of loops) {
        draw(points, from, from + count * 3)
        from += count * 3
      }
  }
}

export type Plot = (
  p: Float64Array,
  start: number,
  end: number,
  role: InkRole,
  text?: string,
) => void
export function plot(
  machine: Machine,
  mask: InkMask | undefined,
  draw: Plot,
  trace?: Trace,
  overview = false,
) {
  const normalized = mask?.merged && machine.unit.safety?.paths
  for (const run of machine.runs) {
    const { role } = run.batch
    if (!enabled(mask, role) || (trace && trace.run !== run)) continue
    if (role === 'label') {
      for (const [j, handle] of run.batch.handles.entries()) {
        if (!trace || trace.index === j)
          draw(
            run.points,
            run.starts[j],
            run.starts[j + 1],
            role,
            run.parts.get(handle)?.text,
          )
      }
    } else if (overview && !trace && role === 'body') {
      visit(run, (p, i, end) => {
        const q = overviewInk(p, i, end)
        if (q) draw(q, 0, q.length, role)
        else draw(p, i, end, role)
      })
    } else if (!normalized || role !== 'safety' || trace)
      visit(run, (p, i, end) => draw(p, i, end, role), trace?.index)
  }
  if (!trace && normalized && enabled(mask, 'safety')) {
    for (const row of normalized) {
      const p = Float64Array.from(row.flatMap(([x, y]) => [x, y, 0]))
      draw(p, 0, p.length, 'safety')
    }
  }
}
export function traceName({ run, index }: Trace) {
  return run.frame.path + '/' + run.batch.handles[index]
}
export function tracePoints({ run, index }: Trace) {
  const result: XY[] = []
  visit(
    run,
    (p, i, end) => {
      for (; i < end; i += 3) result.push([p[i], p[i + 1]])
    },
    index,
  )
  return result
}
export function reviewSource(i?: Item) {
  return i?.annex || i?.equipment || i?.street || i?.surface || i?.route
}
export function machineBounds(m: Machine): XY[] {
  const b = m.unit.bounds
  return b
    ? [
        [b[0], b[1]],
        [b[2], b[3]],
      ]
    : []
}

export function bodyBounds(machine: Machine) {
  let minX = Infinity,
    minY = Infinity,
    maxX = -Infinity,
    maxY = -Infinity
  plot(machine, undefined, (p, start, end, role) => {
    if (role !== 'body' && role !== 'hatch') return
    for (let j = start; j < end; j += 3) {
      minX = Math.min(minX, p[j])
      minY = Math.min(minY, p[j + 1])
      maxX = Math.max(maxX, p[j])
      maxY = Math.max(maxY, p[j + 1])
    }
  })
  return minX === Infinity
    ? machineBounds(machine)
    : ([
        [minX, minY],
        [maxX, maxY],
      ] as XY[])
}

export function nearMachine(m: Machine, p: XY, margin: number, mask?: InkMask) {
  let best = Infinity
  const [x, y] = p
  // Both canvases use the same verified tessellation. A click in a
  // hatch hole has no triangle, even though it lies inside the bounds.
  if (enabled(mask, 'hatch')) {
    const { caps, dashes } = hatchInk(m)
    for (let j = 0; j < caps.length; j += 6) {
      const u = caps[j] - x,
        v = caps[j + 1] - y,
        a = caps[j + 2] - x,
        b = caps[j + 3] - y,
        c = caps[j + 4] - x,
        d = caps[j + 5] - y
      const signs = [u * b - v * a, a * d - b * c, c * v - d * u]
      if (
        (signs.some((t) => t > 0) && signs.every((t) => t >= 0)) ||
        (signs.some((t) => t < 0) && signs.every((t) => t <= 0))
      )
        return 0
    }
    for (let i = 0; i < dashes.length; i += 4) {
      const a = dashes[i],
        b = dashes[i + 1],
        c = dashes[i + 2] - a,
        d = dashes[i + 3] - b
      const t = Math.max(
        0,
        Math.min(1, ((x - a) * c + (y - b) * d) / (c * c + d * d || 1)),
      )
      const r = (x - a - t * c) ** 2 + (y - b - t * d) ** 2
      if (r <= margin * margin) best = Math.min(best, r)
    }
  }
  plot(m, mask, (v, i, end) => {
    if (end - i === 3) {
      const r = (x - v[i]) ** 2 + (y - v[i + 1]) ** 2
      if (r <= margin * margin) best = Math.min(best, r)
    }
    for (let j = i + 3; j < end; j += 3) {
      const ax = v[j - 3],
        ay = v[j - 2],
        bx = v[j],
        by = v[j + 1]
      if (
        x < Math.min(ax, bx) - margin ||
        x > Math.max(ax, bx) + margin ||
        y < Math.min(ay, by) - margin ||
        y > Math.max(ay, by) + margin
      )
        continue
      const u = x - ax,
        vv = y - ay,
        dx = bx - ax,
        dy = by - ay
      const t = Math.max(
        0,
        Math.min(1, (u * dx + vv * dy) / (dx * dx + dy * dy || 1)),
      )
      const r = (u - t * dx) ** 2 + (vv - t * dy) ** 2
      if (r <= margin * margin) best = Math.min(best, r)
    }
  })
  return best
}

export const colors = {
  body: '#723923',
  exercise: '#075567',
  safety: '#bf3b12',
  axis: '#7c467f',
  hatch: '#9a7339',
  dimension: '#295991',
  label: '#203a49',
  selected: '#006cc2',
  trace: '#d11555',
}
export const tint = (role: InkRole, unit: Unit, selected: boolean) => {
  if (role !== 'body') return colors[role]
  return selected
    ? colors.selected
    : unit.kind === 'exercise'
      ? colors.exercise
      : colors.body
}

// Only the verified faces are tinted. Do not paint holes from the bounding
// box, repeat the pattern at a new phase, or join successive dashed lines.
const decoration = new WeakMap<Machine, { caps: number[]; dashes: number[] }>()
export function hatchInk(machine: Machine, mask?: InkMask) {
  const caps: number[] = [],
    dashes: number[] = []
  if (enabled(mask, 'hatch')) {
    const cached = decoration.get(machine)
    if (cached) return cached
    for (const run of machine.runs) {
      if (run.batch.kind !== 'HATCH' || run.batch.role !== 'hatch') continue
      const m = run.frame.transform
      for (const [i, h] of run.batch.handles.entries()) {
        const value = run.parts.get(h)
        for (const tri of value?.faces ?? []) {
          for (const v of tri) {
            const j = run.starts[i] + v * 3
            caps.push(run.points[j], run.points[j + 1])
          }
        }
        for (const path of value?.strokes ?? [])
          for (const [x, y, z] of path)
            dashes.push(
              m[0] * x + m[1] * y + m[2] * z + m[3],
              m[4] * x + m[5] * y + m[6] * z + m[7],
            )
      }
    }
    decoration.set(machine, { caps, dashes })
  }
  return { caps, dashes }
}
