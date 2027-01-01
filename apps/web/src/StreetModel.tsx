import { useLayoutEffect, useMemo } from 'react'
import { DoubleSide } from 'three'
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js'
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js'
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js'
import type { XY } from './model'
import type { Item, Landscape } from './siteModel'
import { drawingY } from './siteEquipment'
import {
  streetPalette,
  uniqueStrokes,
  sharedInk,
  type StreetPick,
} from './siteStreet'

function Shell({
  pick,
  id,
  origin,
  active,
  shared,
  raw,
}: {
  pick: StreetPick
  id: string
  origin: XY
  active?: StreetPick
  shared: Set<string>
  raw: boolean
}) {
  const { feature } = pick
  const [fill, ink] = streetPalette[feature.kind]
  const [x, y] = feature.annotation.tip
  const { wire, faces } = useMemo(() => {
    const local = ([u, v]: XY) => [u - x, 0, y - v]
    const points: number[] = []
    for (const run of uniqueStrokes(pick.parts, shared))
      for (let i = 1; i < run.length; i++)
        points.push(...local(run[i - 1]), ...local(run[i]))
    const wire = points.length
      ? new LineSegments2(
          new LineSegmentsGeometry().setPositions(points),
          new LineMaterial({
            color: ink,
            linewidth: 1.5,
            transparent: true,
            depthWrite: false,
            toneMapped: false,
          }),
        )
      : undefined
    if (wire) {
      wire.name = 'street-ink/' + id
      wire.renderOrder = 6
      wire.raycast = () => {}
    }
    const faces = pick.rings.map((ring, i) => ({
      vertices: new Float32Array(ring.flatMap(local)),
      triangles: new Uint32Array(pick.parts[i].triangles.flat()),
    }))
    return { wire, faces }
  }, [id, pick, ink, x, y, shared])
  useLayoutEffect(
    () => () => {
      wire?.geometry.dispose()
      wire?.material.dispose()
    },
    [wire],
  )
  return (
    <group
      name={'street-evidence/' + id}
      position={[x - origin[0], drawingY, origin[1] - y]}
    >
      {faces.map(({ vertices, triangles }, i) => {
        const on =
          active?.feature === feature &&
          (active.part === undefined || active.part === i)
        return (
          <mesh
            name={'street-face/' + id + '/' + i}
            key={i}
            raycast={() => {}}
            renderOrder={0}
          >
            <bufferGeometry>
              <bufferAttribute
                attach="attributes-position"
                args={[vertices, 3]}
              />
              <bufferAttribute attach="index" args={[triangles, 1]} />
            </bufferGeometry>
            <meshBasicMaterial
              side={DoubleSide}
              transparent
              opacity={on ? 0.88 : raw ? 0.29 : 0.82}
              color={on ? '#ffc679' : fill}
              toneMapped={false}
              depthWrite={false}
            />
          </mesh>
        )
      })}
      {wire && <primitive object={wire} />}
    </group>
  )
}

export function StreetModel({
  state,
  items,
  origin,
}: {
  state: Landscape
  items: Item[]
  origin: XY
}) {
  const visible = useMemo(
    () => items.filter((q) => q.street && q.street.part === undefined),
    [items],
  )
  const shared = useMemo(() => sharedInk(items), [items])
  return (
    <group name="street-plan">
      {visible.map((i) => (
        <Shell
          key={i.id}
          id={i.id}
          pick={i.street!}
          shared={shared}
          active={state.active?.street}
          origin={origin}
          raw={state.display.raw}
        />
      ))}
    </group>
  )
}
