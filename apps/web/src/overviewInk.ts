// Overview only. Reject shortcuts that erase a path, turn a ring into a
// line, or exceed 0.025 CSS pixels at the 10 px/m transition. Click tests,
// inspection, close-ups and exports always use the original source arrays.
const threshold2 = 0.0025 ** 2
const cache = new WeakMap<Float64Array, Map<number, Float64Array | null>>()

function thin(p: Float64Array, start: number, end: number) {
  const last = end - 3
  const todo = [start, last]
  // The cache applies only to body strokes. Neither shared hatch loops
  // nor the measured safety clearances pass through this code.
  const keep = [start]
  // Bound work on an adversarial sawtooth. Falling back is lossless.
  let budget = (end - start) * 12
  while (todo.length) {
    const b = todo.pop()!,
      a = todo.pop()!
    const dx = p[b] - p[a],
      dy = p[b + 1] - p[a + 1],
      sq = dx * dx + dy * dy
    let far = -1,
      max = threshold2
    for (let j = a + 3; j < b; j += 3) {
      if (--budget < 0) return null
      const x = p[j] - p[a],
        y = p[j + 1] - p[a + 1]
      const t = sq ? Math.min(1, Math.max(0, (x * dx + y * dy) / sq)) : 0
      const d = (x - t * dx) ** 2 + (y - t * dy) ** 2
      if (d > max) {
        max = d
        far = j
      }
    }
    if (far >= 0) todo.push(far, b, a, far)
    else if (!sq) return null
    else keep.push(b)
  }
  if (keep.length * 3 === end - start) return null
  if (keep.length < 4 && p[start] === p[last] && p[start + 1] === p[last + 1])
    return null
  const next = new Float64Array(3 * keep.length)
  for (let i = 0; i < keep.length; i++) {
    const j = keep[i]
    next[i * 3] = p[j]
    next[i * 3 + 1] = p[j + 1]
    next[i * 3 + 2] = p[j + 2]
  }
  return next
}

// Offsets are immutable and disjoint within each placed batch. Never cache
// by block name or handle: separate instances can have different transforms.
export function overviewInk(p: Float64Array, start: number, end: number) {
  if (end - start <= 6) return null
  let map = cache.get(p)
  if (!map) cache.set(p, (map = new Map()))
  let result = map.get(start)
  if (result === undefined) map.set(start, (result = thin(p, start, end)))
  return result
}
