// Run with node --experimental-strip-types scripts/test-boundary-focus.mjs.
import assert from 'node:assert/strict'
import test from 'node:test'
import { reviewFrame } from '../apps/web/src/siteModel.ts'

test('the tree and both boundary feet fit even when the source is far away', () => {
  for (const points of [
    [
      [0, 0],
      [-8, 0],
    ],
    [
      [2, -7],
      [7, 13],
      [3, -17],
    ],
    [
      [1501, 1701],
      [1500, 1701.03],
      [1509, 1707],
    ],
    [
      [0, 0],
      [0, 0],
      [0, 0],
    ],
  ]) {
    const snapshot = structuredClone(points)
    const { cx, cy, width, height } = reviewFrame(points)
    assert.ok(width >= 6 && height >= 6)
    for (const [x, y] of points) {
      assert.ok(Math.abs(x - cx) <= 0.42 * width)
      assert.ok(Math.abs(y - cy) <= 0.42 * height)
    }
    assert.deepEqual(points, snapshot)
  }
})

test('reference-point and millimetre-scale review keep the local view', () => {
  for (const points of [
    [[17, 9]],
    [
      [17, 9],
      [17, 9.002],
      [17, 8.999],
    ],
  ]) {
    assert.deepEqual(reviewFrame(points), {
      cx: 17,
      cy: 9,
      width: 6,
      height: 6,
    })
  }
})
