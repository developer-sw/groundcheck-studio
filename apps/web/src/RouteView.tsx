import { memo, useMemo } from 'react'
import { Shape, Line } from 'react-konva'
import { ShapeUtils, Vector2, DoubleSide } from 'three'
import type { Domain } from '@groundcheck/contracts'
import type { Display, Item } from './siteModel'
import type { XY } from './model'

type Role = Domain['RoutePath']['role']
type Props = { items: Item[]; display: Display; compare?: Item }
const palette: Record<Role, [string, string, number]> = {
  road: ['#705535', '#593925', 1.65],
  border: ['#256f70', '#16816f', 1.45],
  plot: ['#756f5a', '#7e5143', 1],
  plan: ['#686558', '#384958', 1],
  placed: ['#81796d', '#496072', 1],
  paving: ['#885f37', '#763e16', 1.1],
  marking: ['#918675', '#5e6b67', 0.75],
  grid: ['#75614c', '#576b6e', 1.2],
}

function groups(items: Item[], single: boolean) {
  const batches = new Map<Role, XY[][]>()
  const visible = single ? new Set(items.map((i) => i.id)) : null
  for (const i of items) {
    const r = i.route
    if (!r) continue
    let batch = batches.get(r.role)
    if (!batch) batches.set(r.role, (batch = []))
    for (const p of r.runs)
      if (
        !p.shared ||
        (visible && !p.shared.some((h) => visible.has(h) && h !== i.id))
      )
        batch.push(p.points)
  }
  return [...batches]
}

function polygon(item: Item) {
  return [
    ...item.route!.runs.flatMap((q) => q.points.slice(0, -1)),
    ...item.proposal!.boundary.points.slice(0, -1),
  ]
}

const planar = ([x, y]: XY) => [x, -y]

export function RoutePlan({
  items,
  display,
  scale,
  compare,
}: Props & { scale: number }) {
  const one = display.layer === 'route'
  const batches = useMemo(() => groups(items, one), [items, one])
  return (
    <>
      {batches.map(([role, paths]) => (
        <Shape
          key={role}
          name={'route-plan/' + role}
          listening={false}
          perfectDrawEnabled={false}
          sceneFunc={(c) => {
            c.save()
            c.beginPath()
            for (const q of paths) {
              c.moveTo(q[0][0], -q[0][1])
              for (let j = 1; j < q.length; j++) c.lineTo(q[j][0], -q[j][1])
            }
            const [color, ink, bold] = palette[role]
            c.strokeStyle = display.raw || one ? ink : color
            c.lineWidth = bold * Math.max(0.055, (one ? 1.35 : 0.9) / scale)
            c.lineJoin = 'round'
            c.globalAlpha =
              display.raw || one ? 0.95 : role === 'marking' ? 0.53 : 0.83
            c.stroke()
            c.restore()
          }}
        />
      ))}
      {compare?.proposal && (
        <>
          <Line
            name="route-preview"
            points={polygon(compare).flatMap(planar)}
            closed
            fill="#1b849044"
            listening={false}
          />
          <Line
            name="route-return"
            points={compare.proposal.boundary.points.flatMap(planar)}
            stroke="#00608c"
            strokeWidth={4 / scale}
            lineCap="round"
            dash={[6 / scale, 5 / scale]}
            listening={false}
          />
        </>
      )}
    </>
  )
}

const Batch = memo(function Batch({
  items,
  one,
  origin,
  raw,
}: {
  items: Item[]
  one: boolean
  origin: XY
  raw: boolean
}) {
  const lines = useMemo(
    () =>
      groups(items, one).map(([role, paths]) => {
        const points: number[] = []
        for (const p of paths) {
          for (let j = 1; j < p.length; j++) {
            points.push(
              p[j - 1][0] - origin[0],
              0,
              origin[1] - p[j - 1][1],
              p[j][0] - origin[0],
              0,
              origin[1] - p[j][1],
            )
          }
        }
        return { role, vertices: new Float32Array(points) }
      }),
    [items, one, origin],
  )
  return lines.map(
    ({ role, vertices }) =>
      !!vertices.length && (
        <lineSegments
          key={role}
          name={'route-model/' + role}
          raycast={() => {}}
          renderOrder={-1}
        >
          <bufferGeometry>
            <bufferAttribute
              attach="attributes-position"
              args={[vertices, 3]}
            />
          </bufferGeometry>
          <lineBasicMaterial
            color={palette[role][one || raw ? 1 : 0]}
            transparent
            depthWrite={false}
            opacity={one || raw ? 0.95 : role === 'marking' ? 0.58 : 0.83}
            toneMapped={false}
          />
        </lineSegments>
      ),
  )
})

function Alternative({ item, origin }: { item: Item; origin: XY }) {
  const { points, indices, bridge } = useMemo(() => {
    const p = polygon(item)
    const local = ([x, y]: XY) => [x - origin[0], 0, origin[1] - y]
    return {
      points: new Float32Array(p.flatMap(local)),
      indices: new Uint32Array(
        ShapeUtils.triangulateShape(
          p.map(([x, y]) => new Vector2(x, y)),
          [],
        ).flat(),
      ),
      bridge: new Float32Array(
        item.proposal!.boundary.points.flatMap((p, j, path) =>
          j ? [...local(path[j - 1]), ...local(p)] : [],
        ),
      ),
    }
  }, [item, origin])
  return (
    <>
      <mesh name="route-preview" raycast={() => {}} renderOrder={1}>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[points, 3]} />
          <bufferAttribute attach="index" args={[indices, 1]} />
        </bufferGeometry>
        <meshBasicMaterial
          depthWrite={false}
          side={DoubleSide}
          transparent
          opacity={0.3}
          color="#1b8490"
          toneMapped={false}
        />
      </mesh>
      <lineSegments name="route-return" raycast={() => {}} renderOrder={3}>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[bridge, 3]} />
        </bufferGeometry>
        <lineBasicMaterial
          color="#00608c"
          transparent
          depthWrite={false}
          toneMapped={false}
        />
      </lineSegments>
    </>
  )
}

export function RouteModel({
  items,
  display,
  origin,
  compare,
}: Props & { origin: XY }) {
  return (
    <>
      <Batch
        items={items}
        one={display.layer === 'route'}
        raw={display.raw}
        origin={origin}
      />
      {compare?.proposal && <Alternative item={compare} origin={origin} />}
    </>
  )
}
