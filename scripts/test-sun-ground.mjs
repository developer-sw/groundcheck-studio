// Run with node --experimental-strip-types scripts/test-sun-ground.mjs.
// Original synthetic polygons. No project, browser, API or local CAD files.
import assert from 'node:assert/strict'
import test from 'node:test'
import { Shape, ShapeGeometry } from 'three'
import { shadowMesh } from '../apps/web/src/sunGroundMesh.ts'

// A triangular return is just above the diagonal y = 0.6x + 0.4. Subtracting
// the display origin changes which side of the diagonal the near point lies on.
const folded = [
  [0, 0],
  [0, 4],
  [1.5, 1.3 + 1e-15],
  [1, 1],
  [6, 4],
  [6, 0],
  [0, 0],
]
const rect = (x, y, w, h) => [
  [x, y],
  [x + w, y],
  [x + w, y + h],
  [x, y + h],
  [x, y],
]
const origin = [100, 100]
const eps = 0.0001

function triangles({ positions, indices }, [ox, oy]) {
  assert.equal(indices.length % 3, 0)
  const result = []
  for (let j = 0; j < indices.length; j += 3) {
    result.push(
      [0, 1, 2].map((i) => {
        const p = indices[j + i] * 3
        assert.equal(positions[p + 2], 0)
        return [positions[p] + ox, positions[p + 1] + oy]
      }),
    )
  }
  return result
}
function area([[x, y], [u, v], [a, b]]) {
  return ((u - x) * (b - y) - (v - y) * (a - x)) / 2
}
function contains([x, y], ring) {
  let inside = false
  for (let j = ring.length - 1, i = 0; i < ring.length; j = i++) {
    const [a, b] = ring[j],
      [u, v] = ring[i]
    if (b > y !== v > y && x < a + ((u - a) * (y - b)) / (v - b))
      inside = !inside
  }
  return inside
}
function verify(polys, expected, at = origin) {
  const before = structuredClone(polys)
  const mesh = shadowMesh(polys, at)
  assert.deepEqual(polys, before)
  const faces = triangles(mesh, at)
  assert.ok(
    faces.every((t) => area(t) > 0),
    'Flipped or degenerate triangle after GPU cast',
  )
  const total = faces.reduce((sum, t) => sum + area(t), 0)
  assert.ok(
    Math.abs(total - expected) < eps,
    'Ground area: ' + total + ' vs ' + expected,
  )
  // Check spatial coverage independently. Equal sums alone could hide a gap
  // and an overlap of the same size. Samples avoid vertices and strip seams.
  for (let x = 0.081; x < 10; x += 0.25)
    for (let y = 0.159; y < 5; y += 0.25) {
      const point = [x, y]
      const covered = polys.some(
        ([outer, ...holes]) =>
          contains(point, outer) && !holes.some((h) => contains(point, h)),
      )
      assert.equal(
        faces.filter((t) => contains(point, t)).length,
        Number(covered),
      )
    }
  return mesh
}

test('recentered narrow return preserves area and point coverage', (t) => {
  const path = new Shape()
  folded.forEach(([x, y], i) =>
    i
      ? path.lineTo(x - origin[0], y - origin[1])
      : path.moveTo(x - origin[0], y - origin[1]),
  )
  path.closePath()
  const previous = new ShapeGeometry(path)
  const original = triangles(
    {
      positions: previous.getAttribute('position').array,
      indices: previous.index.array,
    },
    origin,
  )
  previous.dispose()
  t.diagnostic(
    'Three.js direct triangle area ' +
      original.reduce((sum, f) => sum + Math.abs(area(f)), 0) +
      ' m²',
  )
  // 6 × 4 rectangle minus a triangular 6 × 2.7 / 2 notch.
  const expected = 6 * 4 - (6 * 2.7) / 2
  verify([[folded]], expected)
  verify([[[...folded].reverse()]], expected)
  verify([[folded]], expected, [0, 0])
})
test('interior ring, disconnected footprint and both windings', () => {
  const hole = rect(2, 0.25, 2, 0.5)
  for (const h of [hole, [...hole].reverse()]) {
    verify([[folded, h], [rect(7, 1, 2, 3)]], 15.9 - 1 + 6)
  }
})
test('a tiny triangle that collapses at GPU precision is omitted', () => {
  const mesh = verify([[rect(0, 0, 4, 4)], [rect(5, 0, 1e-8, 1)]], 16)
  assert.equal(mesh.indices.length, 6)
  assert.equal(shadowMesh([], origin).indices.length, 0)
})
