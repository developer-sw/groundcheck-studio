import { resolveBuilding } from './buildingHeight'
import { objectName, type Entity, type XY, type XYZ } from './model'

// Three's Z corresponds to drawing -Y. This is a camera visibility hint,
// never the analytical solar ray or a clearance used for approval.
export const plantingEye: XYZ = [0.48, 1.5, 1]

export function surroundings([x, y]: XY, entities: Entity[]) {
  const [vx, vy, vz] = plantingEye
  const u = vx / vy,
    v = -vz / vy
  let obscured = false
  let nearest: { distance: number; label: string } | undefined
  for (const b of entities) {
    if (b.kind !== 'building' || b.geometry.type !== 'polygon') continue
    const visit = (rings: XY[][], roof: number, measure: boolean) => {
      for (const ring of rings) {
        for (let i = 0; i < ring.length; i++) {
          const [x1, y1] = ring[i],
            [x2, y2] = ring[(i + 1) % ring.length]
          const ax = x1 - x,
            ay = y1 - y,
            dx = x2 - x1,
            dy = y2 - y1
          const length2 = dx * dx + dy * dy
          if (!length2) continue
          if (measure) {
            const t = Math.min(1, Math.max(0, -(ax * dx + ay * dy) / length2))
            const distance = Math.hypot(ax + t * dx, ay + t * dy)
            if (!nearest || distance < nearest.distance)
              nearest = { distance, label: objectName(b) }
          }
          const cross = u * dy - v * dx
          if (Math.abs(cross) < 1e-10) continue
          const at = (ax * dy - ay * dx) / cross,
            along = (ax * v - ay * u) / cross
          if (at >= 0 && at <= roof && along >= 0 && along <= 1) obscured = true
        }
      }
    }
    const levels = b.height_zones
    const height = resolveBuilding(b)
    visit(
      b.geometry.rings,
      levels ? -1 : (height.baseM ?? 0) + (height.heightM ?? 0),
      true,
    )
    if (levels)
      for (const zone of levels.zones) {
        visit(
          zone.rings,
          levels.base_m + zone.floors * zone.floor_height_m,
          false,
        )
      }
  }
  return { nearest, obscured }
}
