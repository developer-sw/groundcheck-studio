import { createContext, useContext } from 'react'
import type { Domain } from '@groundcheck/contracts'
import type { XY } from './model'
import { streetItems, type StreetPick, type StreetTrace } from './siteStreet.ts'
import { edgeOnly, edgeMarker } from './siteInk.ts'
import {
  equipmentOf,
  type Machine,
  type InkMask,
  type Trace,
} from './siteEquipment.ts'

export type Site = Domain['SiteStudy']
export type Area = Domain['SiteArea']
export type Tree = Domain['SiteTree']
export type Fixture = Domain['SiteFixture']
export type Difference = Domain['SiteDifference']
export type Item = {
  id: string
  label: string
  xy: XY
  path: string
  tree?: Tree
  area?: Area
  surface?: Domain['SurfaceFace']
  route?: Domain['RoutePath']
  proposal?: Domain['RoadComparison']
  fixture?: Fixture
  foregroundInk?: boolean
  equipment?: Machine
  street?: StreetPick
  annex?: Domain['AnnexItem']
  ink?: Domain['SiteInkArea']
  symbol?: Domain['SiteSymbol']
  diff?: Difference
  side?: 'left' | 'right'
}
export type Focus = {
  cx: number
  cy: number
  width: number
  height: number
  drawing?: boolean
}
export const layerLabels = {
  tree: '교목',
  green: '지반 녹지',
  parking: '주차 기호',
  detail: '상세 구역',
  facility: '시설 기호',
  bed: '식재·포장·수경',
  annex: '부대시설과 접근선',
  route: '도로·보행·구획 원선',
}
export type SiteLayer = keyof typeof layerLabels
export const areaLayer = (a: Area): SiteLayer =>
  a.kind === 'detail'
    ? 'detail'
    : a.kind === 'natural' || a.kind === 'artificial'
      ? 'green'
      : 'bed'
export const fixtureLayer = (f: Fixture): SiteLayer =>
  f.kind === 'parking' ? 'parking' : 'facility'
export function layerOf(i: Item): SiteLayer {
  if (i.route) return 'route'
  if (i.annex) return 'annex'
  if (i.street) return 'facility'
  return i.area
    ? areaLayer(i.area)
    : i.fixture
      ? fixtureLayer(i.fixture)
      : 'tree'
}
export type Display = {
  layer?: SiteLayer
  compare: boolean
  solo: boolean
  hide: boolean
  raw: boolean
  elevation: boolean
  equipment?: InkMask
}
type SurfaceView = ReturnType<typeof import('./siteSurface').surfaceView>
// Per mounted drawing session. Pose data contains numbers only. In
// particular, no canvas, OrbitControls or Three scene outlives its view.
type PlanPose = { x: number; y: number; scale: number }
type OrbitPose = { position: number[]; target: number[]; zoom: number }
type Lens<P> = { read: () => P; write: (pose: P) => void }
export type ViewLenses = {
  plan?: Lens<PlanPose>
  orbit?: Lens<OrbitPose>
  moved?: () => void
}
export type Landscape = {
  lenses?: ViewLenses
  remember?: () => void
  ground: SurfaceView
  tile?: SurfaceView
  site: Site
  items: Item[]
  active?: Item
  near: boolean
  focus?: Focus
  display: Display
  on: boolean
  moving?: boolean
  locate: (item: Item) => void
  pick: (item: Item) => void
  overlay: boolean
  trace?: Trace
  groundPart?: number
  proposalVisible?: boolean
  toggleProposal?: () => void
  inspectGround?: (part?: number, zoom?: boolean) => void
  streetTrace?: StreetTrace
  inspectStreet?: (source?: StreetTrace, extent?: 'source' | 'used') => void
  examine?: (source?: Trace, zoom?: boolean) => void
  setEquipment?: (mask: InkMask) => void
  focusBody?: () => void
  toggleOverlay: () => void
  ink: import('./siteInk').InkSegment[]
  pointAt: (input: import('./sitePicking').SurfaceClick) => boolean
}
// While a saved drawing set is loading the outside camera and the selection
// scope may still change. A missing/unlinked set is a stable state, too.
export const SiteSettling = createContext(false)
export const LandscapeContext = createContext<Landscape | null>(null)
export const useLandscape = () => useContext(LandscapeContext)
export const roleNames = {
  base: '건축 기준',
  green: '구적',
  primary: '교목',
  planting: '관목·초화',
  facility: '시설',
}
export const palette = {
  site: '#d7d3c6',
  natural: '#9dbd78',
  artificial: '#b2ca8f',
  shrub: '#63894a',
  groundcover: '#bbab75',
  water: '#68babe',
  paving: '#d6c4a8',
  detail: '#9c7856',
}
export const keyOf = (s: string) => {
  let h = 7
  for (const c of s) h = (Math.imul(h, 31) + c.charCodeAt(0)) >>> 0
  return h
}
export const radius = (t: Tree, raw = false) =>
  ((!raw && t.width_m) || t.symbol_m || 0) / 2

export function contains([x, y]: XY, r: XY[]) {
  let hit = false
  for (let k = 0, j = r.length - 1; k < r.length; j = k++) {
    const a = r[j],
      b = r[k]
    if (
      a[1] > y !== b[1] > y &&
      x < ((b[0] - a[0]) * (y - a[1])) / (b[1] - a[1]) + a[0]
    )
      hit = !hit
  }
  return hit
}
export function limits(points: XY[]) {
  let x = Infinity,
    y = Infinity,
    u = -Infinity,
    v = -Infinity
  for (const [a, b] of points) {
    x = Math.min(x, a)
    u = Math.max(u, a)
    y = Math.min(y, b)
    v = Math.max(v, b)
  }
  return { cx: (x + u) / 2, cy: (y + v) / 2, width: u - x, height: v - y }
}
// Keep the local tree view for small offsets. A distant foot can lie
// outside that frame, especially for a point deep inside a planting bed.
export function reviewFrame(points: [XY, ...XY[]]): Focus {
  const [center] = points
  if (points.every(([x, y]) => Math.hypot(x - center[0], y - center[1]) <= 2))
    return { cx: center[0], cy: center[1], width: 6, height: 6 }
  const { cx, cy, width, height } = limits(points)
  const span = Math.max(6, 1.35 * Math.max(width, height))
  return { cx, cy, width: span, height: span }
}

// A screen target lies inside a display fragment, even for a concave bed.
export function interior(poly: XY[][]): XY {
  const b = limits(poly[0])
  let best = poly[0][0],
    span = 0
  for (const t of [0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9]) {
    const y = b.cy + b.height * (t - 0.5),
      xs: number[] = []
    for (const r of poly)
      for (let k = 0, j = r.length - 1; k < r.length; j = k++) {
        const a = r[j],
          c = r[k]
        if (a[1] > y !== c[1] > y)
          xs.push(a[0] + ((c[0] - a[0]) * (y - a[1])) / (c[1] - a[1]))
      }
    xs.sort((a, b) => a - b)
    for (let i = 1; i < xs.length; i += 2)
      if (xs[i] - xs[i - 1] > span) {
        best = [(xs[i] + xs[i - 1]) / 2, y]
        span = xs[i] - xs[i - 1]
      }
  }
  return best
}
export function siteItems({ layers: l }: Site) {
  const machines = equipmentOf(l.annex?.equipment)
  const faces = new Map(
    l.annex?.surfaces?.faces.map((f) => [f.path, f] as const),
  )
  const ink = new Map(
    l.plan_review?.areas.map((q) => [q.drawing + '/' + q.path, q] as const),
  )
  const symbols = new Map(
    l.plan_review?.symbols.map((q) => [q.path, q] as const),
  )
  const diffs = new Map(
    l.differences.flatMap((d) => d.left.map((p) => [p, d] as const)),
  )
  const items: Item[] = l.trees.map((t) => ({
    id: 'primary/' + t.path,
    label: t.species,
    xy: t.xy,
    path: t.path,
    tree: t,
    diff: diffs.get(t.path),
    side: 'left',
  }))
  for (const diff of l.differences)
    for (const other of diff.right)
      items.push({
        id: 'planting/' + other.path,
        label: diff.species,
        xy: other.xy,
        path: other.path,
        diff,
        side: 'right',
      })
  const foregroundInk = new Set(l.annex?.surfaces?.fixture_paths)
  for (const f of l.fixtures)
    items.push({
      id: 'base/' + f.path,
      label: f.label,
      xy: f.xy,
      path: f.path,
      fixture: f,
      foregroundInk: foregroundInk.has(f.path),
      equipment: machines.get(f.path),
      symbol: symbols.get(f.path),
    })
  for (const a of l.areas) {
    const surface = a.drawing === 'base' ? faces.get(a.path) : undefined
    const p = (surface?.polygons ?? a.polygons)
      .filter((p) => p[0]?.length)
      .sort((x, y) => {
        const a = limits(x[0]),
          b = limits(y[0])
        return b.width * b.height - a.width * a.height
      })[0]
    if (p && a.kind !== 'site') {
      const id = a.drawing + '/' + a.path
      const entry: Item = {
        id,
        label: a.label,
        xy: interior(p),
        path: a.path,
        area: a,
        surface,
        ink: ink.get(id),
      }
      if (edgeOnly(entry)) entry.xy = edgeMarker(entry)
      items.push(entry)
    }
  }
  for (const annex of l.annex?.items ?? []) {
    const { drawing, path, points, title } = annex
    const item: Item = {
      id: drawing + '/' + path,
      path,
      label: title,
      annex,
      xy: points[0],
    }
    if (!annex.label)
      item.xy =
        annex.hatch && annex.area_m2 ? interior([points]) : edgeMarker(item)
    items.push(item)
  }
  const closures = new Map(l.annex?.routes?.closures.map((c) => [c.road, c]))
  for (const route of l.annex?.routes?.paths ?? []) {
    const item: Item = {
      id: 'base/' + route.path,
      label: route.title,
      path: route.path,
      route,
      proposal: closures.get(route.path),
      xy: route.runs[0].points[0],
    }
    item.xy = edgeMarker(item)
    items.push(item)
  }
  return items.concat(streetItems(l.annex?.street))
}
export function rawXY(m: number[], p: XY): XY {
  const [a, b, c, d, e, f] = m,
    x = p[0] - c,
    y = p[1] - f,
    det = a * e - b * d
  return [(x * e - y * b) / det, (a * y - d * x) / det]
}
export function targets(
  items: Item[],
  display: Pick<Display, 'compare' | 'solo' | 'layer'>,
) {
  return items.filter(
    (v) =>
      (!display.layer || layerOf(v) === display.layer) &&
      (display.compare || v.side !== 'right') &&
      (!display.solo || v.diff),
  )
}
