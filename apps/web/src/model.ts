import type { Domain } from '@groundcheck/contracts'
import { create } from 'zustand'

export type Entity = Domain['SceneEntity']
export type XY = [number, number]
export type XYZ = [number, number, number]

export const toThree = ([x, y, z]: XYZ): XYZ => [x, z, -y]
export const fromThree = ([x, y, z]: XYZ): XYZ => [x, -z, y]

export function vertices(entity: Entity): XY[] {
  const g = entity.geometry
  return g.type === 'point'
    ? [g.coordinates]
    : g.type === 'polyline'
      ? g.coordinates
      : g.rings[0]
}

export function siteBounds(entities: Entity[]) {
  const site = entities.find((e) => e.kind === 'site_boundary')
  const points = (site ? [site] : entities).flatMap(vertices)
  const xs = points.map((p) => p[0]),
    ys = points.map((p) => p[1])
  const limits = points.length
    ? [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
    : [-15, 15, -10, 10]
  return {
    cx: (limits[0] + limits[1]) / 2,
    cy: (limits[2] + limits[3]) / 2,
    width: Math.max(limits[1] - limits[0], 1),
    height: Math.max(limits[3] - limits[2], 1),
  }
}

// Unscaled projects start with a useful viewport in local meters. These
// display bounds do not add a site boundary or a surveyed measurement.
export function viewportBounds(entities: Entity[]) {
  const bounds = siteBounds(entities)
  if (entities.some((e) => e.kind === 'site_boundary')) return bounds
  return {
    ...bounds,
    width: Math.max(30, bounds.width),
    height: Math.max(20, bounds.height),
  }
}

export function numberProperty(
  e: Entity,
  key: string,
  displayFallback: number,
) {
  const value = e.properties.find((p) => p.key === key)?.value
  return typeof value === 'number' ? value : displayFallback
}

export const kinds: Record<Entity['kind'], [string, string]> = {
  site_boundary: ['부지', '#bbd1ac'],
  building: ['건물', '#b0bdc1'],
  zone: ['구역', '#e5bd74'],
  path: ['동선', '#eae4ce'],
  facility: ['시설', '#b79882'],
  utility: ['관로', '#50999d'],
  tree: ['수목', '#528761'],
  planting_area: ['식재', '#8db797'],
  lawn: ['잔디', '#a2c98c'],
  terrain: ['지형', '#beac8d'],
  drain: ['배수', '#688fac'],
  reference_proxy: ['참조', '#a6a3ba'],
}

type View = 'split' | 'plan' | 'model'
type UI = {
  selected: string | null
  select: (id: string | null) => void
  view: View
  setView: (v: View) => void
}
export const useUI = create<UI>((set) => ({
  selected: null,
  select: (selected) => set({ selected }),
  view: 'split',
  setView: (view) => set({ view }),
}))
