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

export type CameraCommand = {
  mode: 'scene' | 'work' | 'selection'
  entityId?: string
}

export function geometryBounds(entities: Entity[]) {
  let left = Infinity,
    right = -Infinity,
    low = Infinity,
    high = -Infinity
  for (const entity of entities) {
    for (const [x, y] of vertices(entity)) {
      left = Math.min(left, x)
      right = Math.max(right, x)
      low = Math.min(low, y)
      high = Math.max(high, y)
    }
  }
  const limits = Number.isFinite(left)
    ? [left, right, low, high]
    : [-15, 15, -10, 10]
  return {
    cx: (limits[0] + limits[1]) / 2,
    cy: (limits[2] + limits[3]) / 2,
    width: Math.max(limits[1] - limits[0], 1),
    height: Math.max(limits[3] - limits[2], 1),
  }
}

export function siteBounds(entities: Entity[]) {
  const sites = entities.filter((e) => e.kind === 'site_boundary')
  return geometryBounds(sites.length ? sites : entities)
}

const groupNames = {
  trees: '교목·수목',
  shrubs: '관목',
  herbs: '초화',
  facilities: '시설물',
  areas: '식재·녹지',
  paths: '포장·보행',
  space: '건물·구역',
  other: '참조·기타',
}
export const objectGroups = Object.entries(groupNames) as [
  keyof typeof groupNames,
  string,
][]
export type ObjectGroup = keyof typeof groupNames
export function objectGroup(e: Entity): ObjectGroup {
  if (e.cad_class === 'shrub') return 'shrubs'
  if (e.cad_class === 'herbaceous') return 'herbs'
  if (e.kind === 'tree') return 'trees'
  if (e.kind === 'facility') return 'facilities'
  if (e.kind === 'planting_area' || e.kind === 'lawn') return 'areas'
  if (e.kind === 'path') return 'paths'
  if (['site_boundary', 'building', 'zone'].includes(e.kind)) return 'space'
  return 'other'
}

export function objectName(e: Entity) {
  if (!e.cad_class && !e.cad_instance) return e.label
  const cadLabel =
    /^(?:INSERT|HATCH|LWPOLYLINE|POLYLINE|CIRCLE|ARC|LINE|POINT|SPLINE|ELLIPSE) · (.+)$/.exec(
      e.label,
    )
  if (!cadLabel) return e.label
  const label =
    e.cad_class === 'tree'
      ? '교목'
      : e.cad_class === 'shrub'
        ? '관목'
        : e.cad_class === 'herbaceous'
          ? '초화'
          : kinds[e.kind][0]
  return label + ' · ' + cadLabel[1]
}

// A mapped CAD outline may be the only object, without any INSERT symbols.
export function usesCadOrigin(e: Entity) {
  return !!e.cad_instance || e.cad_class === 'building'
}

// Unscaled projects start with a useful viewport in local meters. These
// display bounds do not add a site boundary or a surveyed measurement.
export function viewportBounds(entities: Entity[]) {
  const reviewed =
    entities.some(usesCadOrigin) &&
    entities.filter(
      (e) => e.kind !== 'reference_proxy' && e.cad_class !== 'background',
    )
  const bounds = siteBounds(reviewed && reviewed.length ? reviewed : entities)
  if (entities.some((e) => e.kind === 'site_boundary')) return bounds
  return {
    ...bounds,
    width: Math.max(30, bounds.width),
    height: Math.max(20, bounds.height),
  }
}

// Subtract before converting any vertex to a GPU float. Stored entities and edit
// deltas always remain in canonical project metres.
export function displayEntity(e: Entity, origin: XY): Entity {
  const cadOutline = e.cad_class === 'building' && e.geometry.type === 'polygon'
  if (!origin[0] && !origin[1] && !cadOutline) return e
  const local = (p: XY): XY => [p[0] - origin[0], p[1] - origin[1]]
  // Keep the original indexing in the stored geometry and evidence. Only
  // exact consecutive repeats can be removed without moving an edge.
  const ring = (r: XY[]) =>
    (cadOutline
      ? r.filter(([x, y], i) => !i || x !== r[i - 1][0] || y !== r[i - 1][1])
      : r
    ).map(local)
  const g = e.geometry
  const geometry =
    g.type === 'point'
      ? { ...g, coordinates: local(g.coordinates) }
      : g.type === 'polyline'
        ? { ...g, coordinates: g.coordinates.map(local) }
        : { ...g, rings: g.rings.map(ring) }
  return { ...e, geometry }
}

export function numberProperty(
  e: Entity,
  key: string,
  displayFallback: number,
) {
  const value = e.properties.find((p) => p.key === key)?.value
  return typeof value === 'number' ? value : displayFallback
}

// A location or a height alone does not define a facility footprint. Preserve
// genuine CAD symbols, meshes and dimensioned catalog items on their own paths.
export function locationOnlyFacility(e: Entity) {
  return (
    e.kind === 'facility' &&
    e.geometry.type === 'point' &&
    !e.cad_instance &&
    !e.derived_mesh_asset_id &&
    !e.canonical_geometry_asset &&
    !e.properties.some(
      (p) =>
        ['width_m', 'length_m', 'radius_m', 'diameter_m', 'canopy_radius_m'].includes(p.key) &&
        p.state !== 'unknown' &&
        typeof p.value === 'number' &&
        p.value > 0,
    )
  )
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
export type FacadePart = 'glass' | 'frame' | 'rail' | 'trim'
type UI = {
  facade: {
    revision: string
    band: string
    piece: string | null
    part?: FacadePart
  } | null
  pickFacade: (
    selected: string,
    zone: string | null,
    revision: string,
    band: string,
    piece: string | null,
    part?: FacadePart,
  ) => void
  selected: string | null
  zone: string | null
  boundary: string | null
  pickZone: (
    selected: string,
    zone: string | null,
    boundary?: string | null,
  ) => void
  select: (id: string | null) => void
  view: View
  setView: (v: View) => void
}
export const useUI = create<UI>((set) => ({
  selected: null,
  zone: null,
  boundary: null,
  facade: null,
  pickFacade: (selected, zone, revision, band, piece, part) =>
    set({
      selected,
      zone,
      boundary: null,
      facade: { revision, band, piece, part },
    }),
  select: (selected) =>
    set({ selected, zone: null, boundary: null, facade: null }),
  pickZone: (selected, zone, boundary = null) =>
    set({ selected, zone, boundary, facade: null }),
  view: 'split',
  setView: (view) => set({ view }),
}))
