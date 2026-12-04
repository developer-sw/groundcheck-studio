import { useMemo } from 'react'
import { Circle, Line as PlanLine } from 'react-konva'
import type { Domain } from '@groundcheck/contracts'
import { vertices, type Entity, type XY } from './model'

export type Highlight = Pick<
  Domain['Finding'],
  'finding_id' | 'geometry' | 'entity_ids' | 'evaluator_key'
> & {
  feature_id?: string
  label?: string
  observed_at?: string | null
  overlays?: Domain['SceneGeometry'][]
}
function contours(shape: Domain['SceneGeometry']): XY[][] {
  return shape.type === 'polygon'
    ? shape.rings
    : shape.type === 'polyline'
      ? [shape.coordinates]
      : [[shape.coordinates]]
}
// A distance finding supplies one authoritative closest point. Include the
// nearby part of the other referenced shape when framing it, even for long lines.
function closestBoundaryPoint(shape: Entity['geometry'], at: XY): XY {
  if (shape.type === 'point') return shape.coordinates
  const paths = contours(shape)
  let nearest = paths[0][0],
    distance = Infinity
  let inside = false
  for (const path of paths) {
    for (let i = 1; i < path.length; i++) {
      const [x, y] = path[i - 1],
        [nextX, nextY] = path[i]
      const dx = nextX - x,
        dy = nextY - y
      const length2 = dx * dx + dy * dy
      const t = length2
        ? Math.max(
            0,
            Math.min(1, ((at[0] - x) * dx + (at[1] - y) * dy) / length2),
          )
        : 0
      const point: XY = [x + t * dx, y + t * dy]
      const d = (point[0] - at[0]) ** 2 + (point[1] - at[1]) ** 2
      if (d < distance) {
        distance = d
        nearest = point
      }
      if (
        shape.type === 'polygon' &&
        y > at[1] !== nextY > at[1] &&
        at[0] < x + ((at[1] - y) * dx) / dy
      )
        inside = !inside
    }
  }
  return inside ? at : nearest
}
export function focusEntity(focus: Highlight, entities: Entity[]) {
  const members = entities.filter((e) => focus.entity_ids.includes(e.entity_id))
  const key = focus.evaluator_key
  const reference = key?.includes('utility')
    ? 'utility'
    : key === 'site_boundary'
      ? 'site_boundary'
      : key === 'forbidden_overlap' || key === 'soil_depth'
        ? 'zone'
        : null
  return members.find((e) => e.kind !== reference) ?? members[0]
}
export function highlightedBounds(
  focus: Highlight | undefined,
  entities: Entity[],
) {
  if (!focus) return null
  const shapes = [
    ...(focus.geometry ? [focus.geometry] : []),
    ...(focus.overlays ?? []),
  ]
  const points = shapes.length
    ? shapes.flatMap((shape) => contours(shape).flat())
    : entities
        .filter((e) => focus.entity_ids.includes(e.entity_id))
        .flatMap(vertices)
  if (!points.length) return null
  if (
    !focus.feature_id &&
    focus.geometry?.type === 'point' &&
    focus.entity_ids.length > 1
  ) {
    for (const e of entities)
      if (focus.entity_ids.includes(e.entity_id))
        points.push(
          closestBoundaryPoint(e.geometry, focus.geometry.coordinates),
        )
  }
  let l = Infinity,
    r = -Infinity,
    b = Infinity,
    t = -Infinity
  for (const [x, y] of points) {
    l = Math.min(l, x)
    r = Math.max(r, x)
    b = Math.min(b, y)
    t = Math.max(t, y)
  }
  return {
    cx: (l + r) / 2,
    cy: (b + t) / 2,
    width: Math.max(12, (r - l) * 1.5),
    height: Math.max(9, (t - b) * 1.5),
  }
}
export function PlanHighlight({
  geometry,
  scale,
  ink = '#df5819',
}: {
  geometry: Domain['SceneGeometry']
  scale: number
  ink?: string
}) {
  if (geometry.type === 'point')
    return (
      <Circle
        x={geometry.coordinates[0]}
        y={-geometry.coordinates[1]}
        radius={8 / scale}
        stroke={ink}
        strokeWidth={3 / scale}
        fill="rgba(253,203,159,0.35)"
        listening={false}
      />
    )
  return (
    <>
      {contours(geometry).map((ring, i) => (
        <PlanLine
          key={i}
          points={ring.flatMap(([x, y]) => [x, -y])}
          closed={geometry.type === 'polygon'}
          lineJoin="round"
          stroke={ink}
          strokeWidth={3 / scale}
          dash={[8 / scale, 3 / scale]}
          listening={false}
        />
      ))}
    </>
  )
}
export function ModelHighlight({
  geometry,
  ink = '#ff831d',
}: {
  geometry: Domain['SceneGeometry']
  ink?: string
}) {
  const lines = useMemo(() => {
    const coords: number[] = []
    for (const ring of contours(geometry)) {
      for (let i = 1; i < ring.length; i++)
        coords.push(
          ring[i - 1][0],
          0,
          -ring[i - 1][1],
          ring[i][0],
          0,
          -ring[i][1],
        )
    }
    return new Float32Array(coords)
  }, [geometry])
  // This marks a plan location on the reference plane; it has no surveyed Z.
  if (geometry.type === 'point')
    return (
      <mesh
        position={[geometry.coordinates[0], 0, -geometry.coordinates[1]]}
        rotation={[-Math.PI / 2, 0, 0]}
        renderOrder={20}
        raycast={() => {}}
      >
        <ringGeometry args={[0.5, 0.65, 32]} />
        <meshBasicMaterial color={ink} depthTest={false} depthWrite={false} />
      </mesh>
    )
  return (
    <lineSegments renderOrder={20} raycast={() => {}}>
      <bufferGeometry>
        <bufferAttribute attach="attributes-position" args={[lines, 3]} />
      </bufferGeometry>
      <lineBasicMaterial color={ink} depthTest={false} depthWrite={false} />
    </lineSegments>
  )
}
