import { useMemo, useLayoutEffect } from 'react'
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js'
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js'
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js'
import { DoubleSide } from 'three'
import type { Item, Landscape } from './siteModel'
import type { XY } from './model'
import {
  colors,
  drawingY,
  tint,
  plot,
  hatchInk,
  type Machine,
  type InkRole,
  type InkMask,
  type Trace,
} from './siteEquipment'

// Keep metre coordinates in doubles until after removing the placement origin.
// The viewer alone lifts this drawing over the ground. DWG Z isn't a height.
function strokes(
  machine: Machine,
  xy: XY,
  overview: boolean,
  mask?: InkMask,
  trace?: Trace,
) {
  const groups = new Map<InkRole, number[]>()
  plot(
    machine,
    mask,
    (p, i, end, role) => {
      let coords = groups.get(role)
      if (!coords) groups.set(role, (coords = []))
      if (role === 'label') {
        const a = p[i] - xy[0],
          b = xy[1] - p[i + 1]
        coords.push(
          a - 0.055,
          0,
          b,
          a + 0.055,
          0,
          b,
          a,
          0,
          b - 0.055,
          a,
          0,
          b + 0.055,
        )
      }
      for (let j = i + 3; j < end; j += 3) {
        const x = p[j - 3],
          y = p[j - 2]
        if (x === p[j] && y === p[j + 1]) continue
        coords.push(x - xy[0], 0, xy[1] - y, p[j] - xy[0], 0, xy[1] - p[j + 1])
      }
    },
    trace,
    overview,
  )
  const cap: number[] = []
  if (!trace) {
    const { caps, dashes } = hatchInk(machine, mask)
    const hatch = groups.get('hatch')
    for (let i = 0; i < caps.length; i += 2)
      cap.push(caps[i] - xy[0], 0, xy[1] - caps[i + 1])
    if (hatch)
      for (let i = 0; i < dashes.length; i += 2)
        hatch.push(dashes[i] - xy[0], 0, xy[1] - dashes[i + 1])
  }
  return {
    parts: Array.from(groups, ([role, p]) => ({
      role,
      points: new Float32Array(p),
    })).filter((q) => q.points.length),
    faces: new Float32Array(cap),
  }
}

function Detail({ points }: { points: Float32Array }) {
  const line = useMemo(() => {
    const g = new LineSegmentsGeometry().setPositions(points)
    const m = new LineMaterial({
      color: colors.trace,
      linewidth: 3.5,
      depthWrite: false,
      toneMapped: false,
    })
    const obj = new LineSegments2(g, m)
    obj.name = 'equipment-trace'
    obj.raycast = () => {}
    obj.renderOrder = 8
    return obj
  }, [points])
  useLayoutEffect(
    () => () => {
      line.geometry.dispose()
      line.material.dispose()
    },
    [line],
  )
  return <primitive object={line} />
}

function Placed({
  item,
  machine,
  mask,
  selected,
  overview = false,
  origin,
  trace,
}: {
  item: Item
  machine: Machine
  mask?: InkMask
  selected: boolean
  overview?: boolean
  origin: XY
  trace?: Trace
}) {
  const { xy } = item
  const { parts, faces } = useMemo(
    () => strokes(machine, xy, overview, mask, trace),
    [machine, xy, overview, mask, trace],
  )
  return (
    <group
      name={(trace ? 'equipment-focus/' : 'equipment/') + item.id}
      position={[xy[0] - origin[0], drawingY, origin[1] - xy[1]]}
    >
      {faces.length > 0 && (
        <mesh name="equipment-fill" raycast={() => {}} renderOrder={4}>
          <bufferGeometry>
            <bufferAttribute attach="attributes-position" args={[faces, 3]} />
          </bufferGeometry>
          <meshBasicMaterial
            color={colors.hatch}
            side={DoubleSide}
            toneMapped={false}
            depthWrite={false}
          />
        </mesh>
      )}
      {parts.map(({ role, points }) =>
        trace ? (
          <Detail key={role} points={points} />
        ) : (
          <lineSegments
            key={role}
            name={'equipment-' + role}
            renderOrder={role === 'safety' ? 6 : 5}
            raycast={() => {}}
            userData={{ siteId: item.id, role, selected, overview }}
          >
            <bufferGeometry key={overview ? 'overview' : 'full'}>
              <bufferAttribute
                attach="attributes-position"
                args={[points, 3]}
              />
            </bufferGeometry>
            <lineBasicMaterial
              color={tint(role, machine.unit, selected)}
              toneMapped={false}
              depthWrite={false}
            />
          </lineSegments>
        ),
      )}
    </group>
  )
}

export function EquipmentModel({
  state,
  items,
  origin,
  detail,
}: {
  state: Landscape
  detail: boolean
  items: Item[]
  origin: XY
}) {
  const { active, trace } = state
  return (
    <group name="equipment-drawing">
      {items.map(
        (i) =>
          i.equipment && (
            <Placed
              key={i.id}
              item={i}
              machine={i.equipment}
              selected={i === active}
              overview={!detail && i !== active}
              origin={origin}
              mask={state.display.equipment}
            />
          ),
      )}
      {active?.equipment && trace && (
        <Placed
          item={active}
          machine={active.equipment}
          trace={trace}
          selected
          origin={origin}
          mask={state.display.equipment}
        />
      )}
    </group>
  )
}
