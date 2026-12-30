import { queryOptions } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read } from './api'
import type { Entity, XY } from './model'
import { resolveBuilding } from './buildingHeight'

export type Stroke = Domain['BuildingSourcePath']
export type Drawing = Domain['BuildingLineSet']
export type Support = Domain['BuildingWallLink']
export type Role = Stroke['role']
export type Mode = 'shell' | 'plane' | 'section'
export type Target = { path: Stroke; edge: number; link?: Support }
export type Capture = { hits: Target[]; index: number }
export type Selection = (hits: Target[], fromModel?: boolean) => void
export type Segment = Pick<Target, 'path' | 'edge'> & { a: XY; b: XY }
export const names = {
  front: '앞면',
  opposite: '반대편',
  side: '측면',
  interior: '내부선',
  hatch: '해치',
} as const
export const color = {
  front: '#087865',
  opposite: '#2156b2',
  side: '#8252ae',
  interior: '#687578',
  hatch: '#248f96',
  focus: '#eb5319',
  coincident: '#027a62',
  near: '#c07006',
  different: '#be3559',
}
export const relation = { coincident: '대응', near: '근접', different: '다름' }
export const roles = Object.keys(names) as Role[]
export const mm = (m: number) =>
  (Math.abs(m) < 1e-7 && m !== 0
    ? (m * 1000).toExponential(3)
    : Number((m * 1000).toFixed(7))) + ' mm'
export const metres = (v: number) => Number(v.toFixed(6)) + ' m'
export const formatXY = (p: XY) => p.map((v) => Number(v.toFixed(6))).join(', ')
export const pathName = (s: Stroke) =>
  s.handle + (s.kind === 'HATCH' ? ' · 루프 ' + (s.loop + 1) : '')
export const primary = (s: Stroke) =>
  s.supports.reduce<Support | undefined>(
    (a, b) => (!a || b.length_m > a.length_m ? b : a),
    undefined,
  )
export function target(path: Stroke, edge?: number, link?: Support): Target {
  const part =
    link ??
    (edge == null ? primary(path) : path.supports.find((p) => p.edge === edge))
  return { path, edge: edge ?? part?.edge ?? 0, link: part }
}
export function axes([x, y]: XY) {
  return Math.abs(x) > Math.abs(y) ? (x > 0 ? '+X' : '−X') : y > 0 ? '+Y' : '−Y'
}

export function buildingLinesQuery(
  project: string,
  revision: string,
  walls = false,
) {
  return queryOptions({
    queryKey: [
      'building-lines',
      project,
      revision,
      walls ? 'wall-review-v1' : 'paths',
    ],
    retry: false,
    gcTime: 90_000,
    refetchOnWindowFocus: false,
    queryFn: async ({ signal }) => {
      const data = read(
        await api.GET(
          '/projects/{project_id}/scenes/{revision_id}/building-lines',
          {
            params: {
              path: { project_id: project, revision_id: revision },
              query: walls ? { wall_review: true } : undefined,
            },
            signal,
          },
        ),
      )
      if (
        data.project_id !== project ||
        data.scene_revision_id !== revision ||
        data.edition !== 'cad-plan-lines-v2'
      )
        throw new Error('프로젝트·장면 판본·원선 판독 버전을 다시 확인하세요.')
      if (
        walls &&
        data.buildings.some(
          (b) => b.source && b.wall_review?.edition !== 'wall-review-v1',
        )
      )
        throw new Error(
          '이 빌드에서는 외벽 근거의 판독 버전을 확인할 수 없습니다.',
        )
      return data
    },
  })
}

export function frame(entity: Entity, drawing: Drawing) {
  if (entity.geometry.type !== 'polygon') throw Error('건물 외곽이 없습니다.')
  const rings = entity.geometry.rings
  const xs = rings[0].map((p) => p[0]),
    ys = rings[0].map((p) => p[1])
  const center: XY = [
    (Math.min(...xs) + Math.max(...xs)) / 2,
    (Math.min(...ys) + Math.max(...ys)) / 2,
  ]
  const zones = entity.height_zones?.zones
  const resolved = resolveBuilding(entity)
  const height = zones
    ? Math.max(...zones.map((z) => z.floors * z.floor_height_m))
    : (resolved.heightM ?? 0)
  const front = drawing.paths.find(
    (p) => p.role === 'front' && p.supports.length,
  )
  return {
    entity,
    drawing,
    rings,
    center,
    origin: rings[0][0],
    height,
    base: drawing.base_m,
    width: Math.max(...xs) - Math.min(...xs),
    depth: Math.max(...ys) - Math.min(...ys),
    direction: front && primary(front)?.normal,
    zones,
    resolved,
  }
}
export type Frame = ReturnType<typeof frame>
export function segments(paths: Stroke[]) {
  const items: Segment[] = []
  for (const path of paths)
    for (const e of path.edges)
      for (let i = 1; i < e.points.length; i++)
        items.push({ path, edge: e.index, a: e.points[i - 1], b: e.points[i] })
  return items
}

// One visible trace per shared interval. Retain all original paths for picking.
// Opaque colours prevent darkening when distinct edges overlap only in part.
export function traces(items: Segment[]) {
  const found = new Map<string, Segment>()
  for (const s of items) {
    const a = s.a.join(','),
      b = s.b.join(',')
    const key = a < b ? a + '/' + b : b + '/' + a
    const prev = found.get(key)
    if (!prev || roles.indexOf(s.path.role) < roles.indexOf(prev.path.role))
      found.set(key, s)
  }
  return [...found.values()].sort(
    (a, b) => roles.indexOf(b.path.role) - roles.indexOf(a.path.role),
  )
}
export function distance([x, y]: XY, [a, b]: XY, [c, d]: XY) {
  const dx = c - a,
    dy = d - b
  const s = Math.min(
    1,
    Math.max(0, ((x - a) * dx + (y - b) * dy) / (dx * dx + dy * dy || 1)),
  )
  return Math.hypot(x - a - dx * s, y - b - dy * s)
}

// Sort by the distance to the visible trace in screen space. Do not use a
// local handle as an identity, including when cycling through a shared edge.
export function candidates(
  items: Segment[],
  pixel: XY,
  project: (p: XY) => XY,
) {
  const byPath = new Map<string, { value: Target; d: number }>()
  for (const { a, b, path, edge } of items) {
    const p = project(a),
      q = project(b)
    const d = distance(pixel, p, q)
    if (d > 7 || (byPath.get(path.id)?.d ?? Infinity) <= d) continue
    const link = path.supports
      .filter((s) => s.edge === edge)
      .find(
        (s) =>
          distance(pixel, project(s.source[0]), project(s.source[1])) <=
          d + 0.01,
      )
    byPath.set(path.id, { value: { path, edge, link }, d })
  }
  return [...byPath.values()]
    .sort(
      (a, b) =>
        Math.round(a.d * 10) - Math.round(b.d * 10) ||
        roles.indexOf(a.value.path.role) - roles.indexOf(b.value.path.role),
    )
    .map((x) => x.value)
}
