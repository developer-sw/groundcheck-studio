import { Circle, Group, Line, Arrow, Text } from 'react-konva'
import { DoubleSide, Vector3, Quaternion } from 'three'
import type { XY, XYZ } from './model'
import { radius } from './siteModel'
import { useTreePreview } from './TreeReview'
import { marks, trace, type Probe } from './BoundaryEvidence'

const blue = '#1848ac',
  orange = '#d5420b'
export function TreeMovePlan({
  scale,
  enabled,
}: {
  scale: number
  enabled: boolean
}) {
  const d = useTreePreview()
  if (!d) return null
  const { target, tree, review } = d,
    start = tree.xy,
    px = 1 / scale
  return (
    <Group name="tree-overlay">
      {([start, target] as const).map(([x, y], i) => {
        const row = i ? review?.comparison.after : review?.comparison.before
        const color = i ? orange : blue
        return (
          <Group key={i} listening={false}>
            <Circle
              x={x}
              y={-y}
              radius={radius(tree)}
              stroke={color}
              fill={i ? '#ff942a44' : '#245ad838'}
              strokeWidth={px * 2.5}
              dash={i ? [] : [5 * px, 3 * px]}
            />
            {row?.walls.map(({ xy: [a, b], distance_m, entity_id }) => (
              <Group key={entity_id}>
                <Line
                  points={[x, -y, a, -b]}
                  stroke={color}
                  strokeWidth={2 * px}
                  dash={[4 * px, 3 * px]}
                />
                <Line
                  points={[
                    a - 6 * px,
                    -b,
                    a + 6 * px,
                    -b,
                    a,
                    -b,
                    a,
                    -b - 6 * px,
                    a,
                    -b + 6 * px,
                  ]}
                  stroke={color}
                  strokeWidth={3 * px}
                />
                <Text
                  x={a + 10 * px}
                  y={-b + (i ? 7 : -20) * px}
                  text={(i ? '후보 ' : '시작 ') + distance_m.toFixed(4) + ' m'}
                  fill={color}
                  stroke="#ffffff"
                  strokeWidth={3 * px}
                  fillAfterStrokeEnabled
                  fontSize={12 * px}
                  fontStyle="bold"
                />
              </Group>
            ))}
          </Group>
        )
      })}
      {d.probe && (
        <Group name="boundary-edges" listening={false}>
          {marks(d.probe).map(({ hit, color, role }) => (
            <Group key={role} name={role}>
              <Line
                points={trace(hit, 0.22 * px).flatMap(([x, y]) => [x, -y])}
                stroke={color}
                strokeWidth={px * (role === '원문' ? 3 : 6)}
                dash={role === '원문' ? [7 * px, 3 * px] : undefined}
              />
              <Circle
                x={hit.xy[0]}
                y={-hit.xy[1]}
                radius={px * (role === '원문' ? 10 : 13)}
                stroke={color}
                strokeWidth={2.5 * px}
              />
            </Group>
          ))}
        </Group>
      )}
      <Arrow
        points={[start[0], -start[1], target[0], -target[1]]}
        stroke={orange}
        fill={orange}
        pointerLength={8 * px}
        pointerWidth={8 * px}
        strokeWidth={2 * px}
        listening={false}
      />
      <Circle
        name="move-base"
        x={start[0]}
        y={-start[1]}
        radius={5 * px}
        fill={blue}
        stroke="white"
        strokeWidth={1.5 * px}
        listening={false}
      />
      <Circle
        name="tree-drag"
        x={target[0]}
        y={-target[1]}
        radius={8 * px}
        stroke="#fff"
        fill={orange}
        strokeWidth={2 * px}
        draggable={enabled && !d.locked}
        onMouseEnter={(e) => {
          e.target.getStage()!.container().style.cursor = 'grab'
        }}
        onMouseLeave={(e) => {
          e.target.getStage()!.container().style.cursor = ''
        }}
        onClick={(e) => {
          e.cancelBubble = true
        }}
        onTap={(e) => {
          e.cancelBubble = true
        }}
        onDragMove={(e) => {
          e.cancelBubble = true
          d.drag([e.target.x(), -e.target.y()], false)
        }}
        onDragEnd={(e) => {
          e.cancelBubble = true
          d.drag([e.target.x(), -e.target.y()], true)
        }}
      />
    </Group>
  )
}

function Measure({
  start,
  end,
  color,
}: {
  start: XYZ
  end: XYZ
  color: string
}) {
  const a = new Vector3(...start),
    b = new Vector3(...end),
    dir = b.clone().sub(a)
  const length = dir.length()
  if (length < 0.00001) return null
  return (
    <mesh
      renderOrder={42}
      raycast={() => {}}
      position={a.lerp(b, 0.5)}
      quaternion={new Quaternion().setFromUnitVectors(
        new Vector3(0, 1, 0),
        dir.normalize(),
      )}
    >
      <cylinderGeometry args={[0.017, 0.017, length, 8]} />
      <meshBasicMaterial
        transparent
        depthTest={false}
        depthWrite={false}
        color={color}
      />
    </mesh>
  )
}

function BoundaryModel({
  probe,
  point,
}: {
  probe: Probe
  point: (xy: XY, z: number) => XYZ
}) {
  return (
    <group name="boundary-edges">
      {marks(probe).map(({ hit, color, role }, i) => {
        const samples = trace(hit, 0.00005)
        const vertices: number[] = []
        // Thin emphasis strips projected to the same local plane as the
        // movement handles. Widths are display aids, never survey distances.
        for (let j = 1; j < samples.length; j++) {
          const a = samples[j - 1],
            b = samples[j]
          const dx = b[0] - a[0],
            dy = b[1] - a[1]
          const length = Math.hypot(dx, dy)
          if (!length) continue
          const k = (i ? 0.012 : 0.028) / length
          const offset = ([x, y]: XY, n: number) =>
            point([x + n * dy, y - n * dx], 0.13)
          const u = offset(a, k),
            v = offset(a, -k),
            w = offset(b, k),
            t = offset(b, -k)
          vertices.push(...u, ...v, ...t, ...u, ...w, ...t)
        }
        return (
          <group key={role} name={role}>
            <mesh renderOrder={54 + i} raycast={() => {}}>
              <bufferGeometry>
                <bufferAttribute
                  attach="attributes-position"
                  args={[new Float32Array(vertices), 3]}
                />
              </bufferGeometry>
              <meshBasicMaterial
                color={color}
                transparent
                side={DoubleSide}
                depthTest={false}
                depthWrite={false}
              />
            </mesh>
            <mesh
              renderOrder={56 + i}
              position={point(hit.xy, 0.13)}
              rotation-x={-Math.PI / 2}
              raycast={() => {}}
            >
              <ringGeometry args={[i ? 0.065 : 0.11, i ? 0.088 : 0.136, 48]} />
              <meshBasicMaterial
                color={color}
                transparent
                side={DoubleSide}
                depthTest={false}
                depthWrite={false}
              />
            </mesh>
          </group>
        )
      })}
    </group>
  )
}

export function TreeMoveModel({
  point,
}: {
  point: (xy: XY, z: number) => XYZ
}) {
  const d = useTreePreview()
  if (!d) return null
  const { tree, target, review } = d
  const r = radius(tree),
    h = tree.height_m
  return (
    <group name="tree-review">
      {d.probe && <BoundaryModel probe={d.probe} point={point} />}
      {([tree.xy, target] as const).map((p, i) => {
        const row = i ? review?.comparison.after : review?.comparison.before
        const color = i ? orange : blue
        return (
          <group key={i}>
            <mesh
              rotation-x={-Math.PI / 2}
              position={point(p, 0.11)}
              renderOrder={41}
              raycast={() => {}}
            >
              <ringGeometry args={[Math.max(0, r - 0.022), r + 0.022, 64]} />
              <meshBasicMaterial
                color={color}
                transparent
                side={DoubleSide}
                depthTest={false}
                depthWrite={false}
              />
            </mesh>
            {row?.walls.map((w) => (
              <group key={w.entity_id}>
                <Measure
                  start={point(p, 0.1)}
                  end={point(w.xy, 0.1)}
                  color={color}
                />
                <mesh
                  position={point(w.xy, 0.11)}
                  raycast={() => {}}
                  renderOrder={42}
                >
                  <sphereGeometry args={[0.065, 12, 8]} />
                  <meshBasicMaterial
                    color={color}
                    transparent
                    depthTest={false}
                    depthWrite={false}
                  />
                </mesh>
              </group>
            ))}
          </group>
        )
      })}
      <Measure
        start={point(tree.xy, 0.14)}
        end={point(target, 0.14)}
        color={orange}
      />
      {h && r > 0 ? (
        <group name="candidate-crown" position={point(target, 0)}>
          <mesh position-y={h * 0.6} scale={[r, h * 0.4, r]} raycast={() => {}}>
            {tree.habit === 'evergreen' ? (
              <coneGeometry args={[1, 2, 24]} />
            ) : (
              <sphereGeometry args={[1, 24, 16]} />
            )}
            <meshBasicMaterial
              color="#ff892b"
              transparent
              opacity={0.53}
              depthWrite={false}
            />
          </mesh>
          <mesh position-y={h * 0.3} raycast={() => {}}>
            <cylinderGeometry args={[0.035, 0.04, h * 0.6, 10]} />
            <meshBasicMaterial color={orange} />
          </mesh>
        </group>
      ) : null}
    </group>
  )
}
