import { ShapeUtils, Vector2 } from 'three'
import type { XY } from './model'

// Most shadows triangulate directly. With a hole touching a shell, or two
// almost coincident edges, a bridge chosen by the triangulator can cross
// another edge. Compare unsigned triangle area with shell minus holes before
// sending anything to the GPU. The fallback uses the same even-odd rule as
// the plan. All intersections are computed before conversion to float32.
type Edge = { low: Vector2; high: Vector2 }
function at(edge: Edge, y: number) {
  const { low, high } = edge
  if (y === low.y) return low.x
  if (y === high.y) return high.x
  return low.x + (high.x - low.x) * ((y - low.y) / (high.y - low.y))
}

function fillStrips(rings: Vector2[][], xyz: number[], indices: number[]) {
  const edges: Edge[] = []
  const levels = new Set<number>()
  for (const ring of rings) {
    for (let j = 0; j < ring.length; j++) {
      const a = ring[j],
        b = ring[(j + 1) % ring.length]
      levels.add(a.y)
      if (a.y !== b.y)
        edges.push(a.y < b.y ? { low: a, high: b } : { low: b, high: a })
    }
  }
  edges.sort((a, b) => a.low.y - b.low.y)
  const ys = [...levels].sort((a, b) => a - b)
  let cursor = 0,
    active: Edge[] = []
  for (let i = 1; i < ys.length; i++) {
    const y = ys[i - 1],
      top = ys[i]
    active = active.filter((edge) => edge.high.y > y)
    while (cursor < edges.length && edges[cursor].low.y === y)
      active.push(edges[cursor++])
    // Vertices delimit the strips. Valid polygon edges cannot cross inside
    // one strip, so sorting by the sum of its two endpoint abscissae suffices.
    const spans = active
      .map((e) => [at(e, y), at(e, top)])
      .sort((a, b) => a[0] - b[0] + (a[1] - b[1]))
    for (let j = 1; j < spans.length; j += 2) {
      const [a, b] = spans[j - 1],
        [c, d] = spans[j],
        k = xyz.length / 3
      xyz.push(a, y, 0, c, y, 0, d, top, 0, b, top, 0)
      if (c > a) indices.push(k, k + 1, k + 2)
      if (d > b) indices.push(k, k + 2, k + 3)
    }
  }
}

export function shadowMesh(polygons: XY[][][], [ox, oy]: XY) {
  const xyz: number[] = [],
    indices: number[] = []
  let subdivisions = 0
  for (const polygon of polygons) {
    const rings = polygon.map((ring) =>
      ring.map(([x, y]) => new Vector2(x - ox, y - oy)),
    )
    if (!rings[0]?.length) continue
    // triangulateShape may drop a repeated closing vertex. Flatten afterwards.
    const faces = ShapeUtils.triangulateShape(rings[0], rings.slice(1)),
      vertices = rings.flat()
    const expected = rings.reduce(
      (sum, r, i) => sum + (i ? -1 : 1) * Math.abs(ShapeUtils.area(r)),
      0,
    )
    let total = 0
    for (const [i, j, k] of faces) {
      const a = vertices[i],
        b = vertices[j],
        c = vertices[k]
      total +=
        Math.abs((b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)) / 2
    }
    if (Math.abs(total - expected) > 1e-9 * Math.max(1, expected)) {
      fillStrips(rings, xyz, indices)
      subdivisions++
    } else {
      const offset = xyz.length / 3
      for (const point of vertices) xyz.push(point.x, point.y, 0)
      for (const [a, b, c] of faces)
        indices.push(offset + a, offset + b, offset + c)
    }
  }
  // A strip can collapse to a line at GPU precision. Omit exactly zero
  // area primitives only, never snap or simplify the analysis coordinates.
  const positions = new Float32Array(xyz)
  let kept = 0
  for (let i = 0; i < indices.length; i += 3) {
    const a = 3 * indices[i],
      b = 3 * indices[i + 1],
      c = 3 * indices[i + 2]
    const cross =
      (positions[b] - positions[a]) * (positions[c + 1] - positions[a + 1]) -
      (positions[b + 1] - positions[a + 1]) * (positions[c] - positions[a])
    if (cross === 0) continue
    // Preserve front-face winding for thin triangles rounded past collinearity.
    indices[kept++] = a / 3
    indices[kept++] = (cross > 0 ? b : c) / 3
    indices[kept++] = (cross > 0 ? c : b) / 3
  }
  indices.length = kept
  return { positions, indices: new Uint32Array(indices), subdivisions }
}
