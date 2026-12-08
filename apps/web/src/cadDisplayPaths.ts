import type { Domain } from '@groundcheck/contracts'
import type { XYZ } from './model'

type Definition = Domain['CadDisplayDefinition']
type Transform = (p: XYZ) => XYZ

// A planar display_transform does not encode a tilted placement's Z-to-XY term.
export function tiltedCadPlacement(matrix: number[]) {
  return (
    Math.hypot(matrix[8], matrix[9]) >
    1e-12 * Math.max(Math.hypot(matrix[8], matrix[9], matrix[10]), 1e-24)
  )
}

// ezdxf uses row vectors. Each child maps definition coordinates into the parent.
function composed(m: number[], parent: Transform): Transform {
  return ([x, y, z]) =>
    parent([
      x * m[0] + y * m[4] + z * m[8] + m[12],
      x * m[1] + y * m[5] + z * m[9] + m[13],
      x * m[2] + y * m[6] + z * m[10] + m[14],
    ])
}

export function visitCadPaths(
  definitions: Map<string, Definition>,
  root: Definition,
  onPath: (points: XYZ[]) => void,
  limits: { placements: number; points: number },
) {
  let count = 0,
    visits = 0,
    limited = false
  const ancestors = new Set<string>()
  function visit(def: Definition, transform: Transform) {
    if (limited) return
    if (
      ++visits > limits.placements ||
      ancestors.size >= 16 ||
      ancestors.has(def.definition_id)
    ) {
      limited = true
      return
    }
    ancestors.add(def.definition_id)
    for (const line of def.paths) {
      if (count + line.points.length > limits.points) {
        limited = true
        break
      }
      onPath(line.points.map((p) => transform(p as XYZ)))
      count += line.points.length
    }
    for (const child of def.placements) {
      if (limited) break
      if (child.cad_role === 'xref') continue
      const nested = definitions.get(child.definition_id)
      if (nested) visit(nested, composed(child.transform, transform))
    }
    ancestors.delete(def.definition_id)
  }
  visit(root, (p) => p)
  return { count, limited }
}
