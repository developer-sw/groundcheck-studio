import type { Domain } from '@groundcheck/contracts'
import { vertices, type Entity, type XY } from './model'
export const categoryLabels = {
  tree: '수목',
  shrub: '관목',
  facility: '시설',
  material: '자재',
}
export const parameterLabels: Record<string, string> = {
  canopy_radius_m: '수관 반경',
  rootball_depth_m: '근분 깊이',
  unit_price: '단가',
  width_m: '폭',
  length_m: '길이',
  height_m: '높이',
  floor_count: '층수',
  floor_height_m: '층고',
  base_elevation_m: '하단 표고',
  soil_depth_m: '토심',
  diameter_m: '직경',
  root_collar_diameter_m: '근원직경',
  dbh_m: '흉고직경',
  depth_m: '깊이',
  rotation_deg: '방향각',
}
export const propertyUnits = {
  canopy_radius_m: 'm',
  rootball_depth_m: 'm',
  unit_price: 'KRW_per_item',
  width_m: 'm',
  length_m: 'm',
  height_m: 'm',
  soil_depth_m: 'm',
  diameter_m: 'm',
  root_collar_diameter_m: 'm',
  dbh_m: 'm',
  depth_m: 'm',
  rotation_deg: 'deg',
} as const satisfies Record<string, Domain['TypedValue']['unit']>
type Key = keyof typeof propertyUnits
const byKind: Partial<Record<Entity['kind'], Key[]>> = {
  tree: ['canopy_radius_m', 'rootball_depth_m', 'height_m', 'unit_price'],
  facility: ['length_m', 'width_m', 'height_m', 'unit_price'],
  path: ['width_m'],
  utility: ['diameter_m', 'depth_m'],
  zone: ['soil_depth_m'],
}
export function editableKeys(e: Entity) {
  return [
    ...new Set([
      ...e.properties.map((p) => p.key).filter((k) => k in propertyUnits),
      ...(byKind[e.kind] ?? []),
      ...(e.kind === 'building' && e.cad_class === 'building' ? ['height_m'] : []),
    ]),
  ].filter((k) => k !== 'rotation_deg') as Key[]
}
export type Item = Domain['CatalogItem']
export function dimensions(item: Item) {
  const dim = (key: string) => {
    const p = item.properties.find((p) => p.key === key)
    return p?.unit === 'm' && typeof p.value === 'number' && p.value > 0
      ? p.value
      : null
  }
  return { length: dim('length_m'), width: dim('width_m') }
}
export function placeable(item: Item) {
  if (item.kind === 'tree' || item.kind === 'facility') return true
  const { length, width } = dimensions(item)
  return !!length && !!width
}
export function placedEntity(item: Item, xy: XY, id: string): Entity {
  const kind = (
    {
      tree: 'tree',
      facility: 'facility',
      shrub: 'planting_area',
      material: 'lawn',
    } as const
  )[item.kind]
  const { length, width } = dimensions(item)
  let geometry: Entity['geometry'] = { type: 'point', coordinates: xy }
  if (kind !== 'tree' && length && width) {
    const [x, y] = xy,
      a = length / 2,
      b = width / 2
    geometry = {
      type: 'polygon',
      rings: [
        [
          [x - a, y - b],
          [x + a, y - b],
          [x + a, y + b],
          [x - a, y + b],
          [x - a, y - b],
        ],
      ],
    }
  }
  return {
    entity_id: id,
    kind,
    geometry,
    ...(kind === 'facility' && geometry.type === 'polygon'
      ? { footprint_mode: 'catalog_rectangle' as const }
      : {}),
    type_schema_version: '1.0',
    layer_id: 'layer_' + kind,
    label: item.name,
    vertical: { z_min_m: null, z_max_m: null, status: 'unknown', note: null },
    properties: item.properties,
    catalog_item_id: item.catalog_item_id,
    locked: false,
    evidence_ids: item.evidence_ids,
    canonical_geometry_asset: null,
    derived_mesh_asset_id: null,
  }
}
export function rotationCommand(e: Entity, degrees: number): Domain['Command'] {
  const g = e.geometry
  if (g.type === 'point')
    throw Error('점 객체에는 회전할 평면 형상이 없습니다.')
  const points = vertices(e)
  const xs = points.map((p) => p[0]),
    ys = points.map((p) => p[1]),
    cx = (Math.min(...xs) + Math.max(...xs)) / 2,
    cy = (Math.min(...ys) + Math.max(...ys)) / 2
  const angle = (degrees * Math.PI) / 180,
    cos = Math.cos(angle),
    sin = Math.sin(angle)
  const rotate = ([x, y]: XY): XY => [
    cx + (x - cx) * cos - (y - cy) * sin,
    cy + (x - cx) * sin + (y - cy) * cos,
  ]
  return {
    type: 'replace_geometry',
    entity_id: e.entity_id,
    geometry:
      g.type === 'polyline'
        ? { type: 'polyline', coordinates: g.coordinates.map(rotate) }
        : { type: 'polygon', rings: g.rings.map((r) => r.map(rotate)) },
    requirement_ids: [],
  }
}
