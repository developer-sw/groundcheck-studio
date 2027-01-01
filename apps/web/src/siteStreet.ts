import type { Domain } from '@groundcheck/contracts'
import type { XY } from './model'
import type { Item } from './siteModel'

export type StreetPart = Domain['StreetPart']
export type StreetTrace = Domain['StreetSource']
type Feature = Domain['StreetFeature']
export type StreetPick = {
  feature: Feature
  part?: number
  parts: StreetPart[]
  sources: StreetTrace[]
  rings: XY[][]
  runs: Domain['StreetRun'][]
}
export const streetPalette = {
  seat_wall: ['#e8b370', '#673717'],
  radial_canopy: ['#82d0d3', '#124758'],
} as const

export function contour(part: StreetPart) {
  return part.edges.flatMap((run) => run.points.slice(0, -1))
}
export function streetItems(plan?: Domain['StreetPlan']): Item[] {
  if (!plan) return []
  const all = new Map(plan.sources.map((s) => [s.source.handle, s]))
  const result: Item[] = []
  for (const feature of plan.features) {
    const add = (parts: StreetPart[], part?: number) => {
      const name = feature.annotation.text
      const path =
        feature.path + (part === undefined ? '' : '/bay-' + (part + 1))
      const runs = parts.flatMap((p) => [...p.edges, ...p.braces])
      const handles = new Set(runs.map((e) => e.handle))
      if (part === undefined)
        for (const r of feature.coincident) handles.add(r.handle)
      const sources: StreetTrace[] = []
      for (const h of handles) {
        const source = all.get(h)
        if (source) sources.push(source)
      }
      const rings = parts.map(contour)
      result.push({
        id: 'facility/' + path,
        label: part === undefined ? name : name + ' · ' + (part + 1) + '칸',
        path,
        xy: part === undefined ? feature.annotation.tip : parts[0].anchor,
        street: { feature, part, parts, runs, rings, sources },
      })
    }
    add(feature.parts)
    if (feature.parts.length > 1) feature.parts.forEach((p, i) => add([p], i))
  }
  return result
}

// Paint each verified run once. A shared rib belongs to both bay boundaries.
export function sharedInk(items: Item[]) {
  return new Set(
    items
      .filter((i) => i.annex?.drawing === 'base' && !i.annex.label)
      .map((i) => i.path),
  )
}
export function uniqueStrokes(parts: StreetPart[], shared?: Set<string>) {
  const seen = new Set<string>()
  const strokes: XY[][] = []
  for (const p of parts)
    for (const r of [...p.edges, ...p.braces]) {
      if (shared?.has(r.handle)) continue
      const k = JSON.stringify([
        r.handle,
        r.edge,
        Math.min(r.t0, r.t1),
        Math.max(r.t0, r.t1),
      ])
      if (!seen.has(k)) strokes.push(r.points)
      seen.add(k)
    }
  return strokes
}

export function streetInk(
  pick: StreetPick,
  paired = false,
  source?: StreetTrace,
) {
  // Do not let an overlay on a neighboring part highlight the whole feature.
  const runs = source
    ? [...pick.runs, ...pick.feature.coincident]
        .filter((r) => r.handle === source.source.handle)
        .map((r) => r.points)
    : uniqueStrokes(pick.parts)
  const blue = paired
    ? (source ? [source] : pick.sources).map((src) => ({
        points: src.points,
        paired: true,
      }))
    : []
  return [...blue, ...runs.map((points) => ({ points, paired: false }))]
}
export function searchStreet(street?: StreetPick) {
  if (!street) return
  const { annotation: lead } = street.feature
  return [
    lead.text.replace(/\s/g, ''),
    lead.label,
    lead.note,
    lead.note_text,
    ...street.sources.map((s) => s.source.handle),
  ].join(' ')
}
export function siteLink(ref: Domain['StreetLink']) {
  return (ref.type === 'street' ? 'facility/' : 'base/') + ref.path
}
