import type { XY } from './model'
import { contains } from './siteModel'
import { distance } from './buildingLines'
import { arcPoint, type Edge } from './campusGeometry'

const side = (a: XY, b: XY, p: XY) =>
  Math.sign((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]))

function chordDistance(a: XY, b: XY, rings: XY[][]) {
  if (
    contains(a, rings[0]) &&
    !rings.some((ring, i) => i > 0 && contains(a, ring))
  )
    return 0
  let best = Infinity
  for (const ring of rings) {
    for (let i = 0; i < ring.length; i++) {
      const p = ring[i],
        q = ring[(i + 1) % ring.length]
      if (
        side(a, b, p) * side(a, b, q) < 0 &&
        side(p, q, a) * side(p, q, b) < 0
      )
        return 0
      best = Math.min(
        best,
        distance(p, a, b),
        distance(a, p, q),
        distance(b, p, q),
      )
    }
  }
  return best
}

// Display only. A multi-edge source can touch a building far from the
// highlighted interval. Its server-side path distance is still authoritative
// for discovery. Use the original signed arc, never a screen polyline.
export function intervalDistance(
  edge: Edge,
  from: number,
  to: number,
  rings: XY[][],
) {
  const work = rings.reduce((sum, ring) => sum + ring.length, 0)
  const stack = [[from, to]]
  let budget = 200_000,
    best = Infinity
  while (stack.length) {
    budget -= work
    if (budget < 0 || work === 0) return null
    const [u, v] = stack.pop()!
    const sweep = Math.abs((edge.sweep_rad ?? 0) * (v - u))
    // For sweeps <= π, distance to a closed set can differ from the
    // chord result by at most the sagitta, in either direction. Prune
    // only if this entire interval cannot improve the upper bound by
    // more than 0.0005 mm. Meter rounding adds at most another 0.0005 mm.
    if (sweep <= Math.PI) {
      const gap = chordDistance(arcPoint(edge, u), arcPoint(edge, v), rings)
      const sag = 2 * (edge.radius_m ?? 0) * Math.sin(sweep / 4) ** 2
      best = Math.min(best, gap + sag)
      if (best - Math.max(0, gap - sag) <= 5e-7) continue
    }
    const m = (u + v) / 2
    if (m === u || m === v) return null
    stack.push([u, m], [m, v])
  }
  return Number.isFinite(best) ? best : null
}
