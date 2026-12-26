import type { Entity } from './model'

type State = Entity['vertical']['status']
type Source = 'height_m' | 'vertical' | 'floors' | 'base_elevation_m'
type Reading = { value: number; state: State; source: Source }

// Same physical readings and tolerance as building_height.resolve_building.
// Screen reference planes and label offsets are deliberately absent here.
const toleranceM = 1e-6

function typed(entity: Entity, key: string) {
  const p = entity.properties.find((item) => item.key === key)
  if (
    !p ||
    p.unit !== (key === 'floor_count' ? 'count' : 'm') ||
    p.state === 'unknown' ||
    typeof p.value !== 'number' ||
    !Number.isFinite(p.value)
  )
    return null
  return { value: p.value, state: p.state }
}

function disagree(readings: Reading[]) {
  const values = readings.map((v) => v.value)
  return Math.max(...values) - Math.min(...values) > toleranceM
}

export function resolveBuilding(e: Entity) {
  const { z_min_m: low, z_max_m: high, status } = e.vertical
  const count = typed(e, 'floor_count')
  const floors =
    count && Number.isInteger(count.value) && count.value > 0
      ? count.value
      : null
  const storey = typed(e, 'floor_height_m')
  const floorHeight = storey && storey.value > 0 ? storey.value : null
  const explicit = typed(e, 'height_m')
  const base = typed(e, 'base_elevation_m')
  const bases: Reading[] = []
  const heights: Reading[] = []
  if (explicit && explicit.value >= 0)
    heights.push({ ...explicit, source: 'height_m' })
  if (
    status !== 'unknown' &&
    low !== null &&
    high !== null &&
    Number.isFinite(low)
  ) {
    bases.push({ value: low, state: status, source: 'vertical' })
    if (high >= low && Number.isFinite(high - low))
      heights.push({ value: high - low, state: status, source: 'vertical' })
  }
  if (base) bases.push({ ...base, source: 'base_elevation_m' })
  if (floors && floorHeight && Number.isFinite(floors * floorHeight))
    heights.push({
      value: floors * floorHeight,
      state: 'assumed',
      source: 'floors',
    })

  const baseConflict = disagree(bases)
  const elevation = baseConflict
    ? undefined
    : (bases.find((v) => v.state === 'known') ?? bases[0])
  const conflict = baseConflict || disagree(heights)
  const height = conflict
    ? undefined
    : (heights.find((v) => v.state === 'known') ?? heights[0])
  return {
    floors,
    floorHeight,
    heightM: height?.value ?? null,
    heightState: height?.state ?? 'unknown',
    source: height?.source ?? (conflict ? 'conflict' : 'unknown'),
    baseM: elevation?.value ?? null,
    baseState: elevation?.state ?? 'unknown',
    conflict,
  } as const
}

export const stateLabel = { known: '확인', assumed: '가정', unknown: '미확인' }
export const metres = (n: number | null) =>
  n === null ? '미확인' : Number(n.toFixed(6)) + ' m'

export function evidenceLabel(e: Entity, index: number) {
  if(e.height_zones){
    const proposal=e.height_zones.proposal
    const id=e.evidence_ids[index]
    const floor=proposal.labels.find(l=>l.evidence_id===id)
    if(floor) return floor.floors+'층 · '+floor.handle
    if(id===proposal.insert.evidence_id)return '블록 배치 원문'
    if(id===proposal.evidence_id)return '외곽선 원문'
    if(proposal.numbers.some(n=>n.evidence_id===id))return '동 번호 원문'
  }
  const count = e.properties.find((p) => p.key === 'floor_count')
  if (e.kind !== 'building' || !count || !e.cad_class)
    return '원문 근거 ' + (index + 1)
  const id = e.evidence_ids[index]
  if (!index) return '외곽선 원문'
  const floor = count.evidence_ids.includes(id)
  const group = e.evidence_ids
    .slice(1)
    .filter((key) => count.evidence_ids.includes(key) === floor)
  return (
    (floor ? '층수 원문' : '동 번호 원문') +
    (group.length > 1 ? ' ' + (group.indexOf(id) + 1) : '')
  )
}
