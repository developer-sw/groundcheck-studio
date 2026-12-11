import { useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { useThree } from '@react-three/fiber'
import {
  BufferAttribute,
  BufferGeometry,
  Color,
  InstancedMesh,
  Object3D,
} from 'three'
import { kinds, numberProperty, type Entity } from './model'

function Batch({
  entities,
  selected,
  select,
  shape,
}: {
  entities: Entity[]
  selected: string | null
  select: (id: string) => void
  shape: 'tree' | 'facility' | 'marker'
}) {
  const mesh = useRef<InstancedMesh>(null)
  const invalidate = useThree((s) => s.invalidate)
  useLayoutEffect(() => {
    if (!mesh.current) return
    const pose = new Object3D()
    entities.forEach((e, i) => {
      if (e.geometry.type !== 'point') return
      const [x, y] = e.geometry.coordinates
      const radius = numberProperty(
        e,
        'canopy_radius_m',
        shape === 'marker' ? 0.45 : 1.4,
      )
      const height =
        shape === 'marker'
          ? 0.12
          : numberProperty(
              e,
              'height_m',
              Math.max(
                0.5,
                (e.vertical.z_max_m ?? (e.vertical.z_min_m ?? 0) + 2 * radius) -
                  (e.vertical.z_min_m ?? 0),
              ),
            )
      pose.position.set(x, (e.vertical.z_min_m ?? 0) + height * 0.5, -y)
      pose.rotation.y = (numberProperty(e, 'rotation_deg', 0) * Math.PI) / 180
      pose.scale.set(
        radius,
        height / 2,
        shape === 'facility' ? radius * 0.6 : radius,
      )
      pose.updateMatrix()
      mesh.current!.setMatrixAt(i, pose.matrix)
    })
    mesh.current.instanceMatrix.needsUpdate = true
    mesh.current.computeBoundingSphere()
    invalidate()
  }, [entities, invalidate, shape])
  const indexes = useMemo(
    () => new Map(entities.map((e, i) => [e.entity_id, i])),
    [entities],
  )
  const previous = useRef<number | undefined>(undefined)
  useLayoutEffect(() => {
    const m = mesh.current
    if (!m) return
    const color = new Color()
    entities.forEach((e, i) => m.setColorAt(i, color.set(kinds[e.kind][1])))
    previous.current = undefined
    if (m.instanceColor) m.instanceColor.needsUpdate = true
    invalidate()
  }, [entities, invalidate])
  useLayoutEffect(() => {
    const m = mesh.current
    if (!m) return
    const old = previous.current,
      next = selected ? indexes.get(selected) : undefined
    if (old === next) return
    if (old !== undefined)
      m.setColorAt(old, new Color(kinds[entities[old].kind][1]))
    if (next !== undefined) m.setColorAt(next, new Color('#b9ef60'))
    previous.current = next
    if (m.instanceColor) m.instanceColor.needsUpdate = true
    invalidate()
  }, [entities, indexes, selected, invalidate])
  if (!entities.length) return null
  return (
    <instancedMesh
      ref={mesh}
      args={[undefined, undefined, entities.length]}
      onClick={(event) => {
        if (event.delta >= 5 || event.instanceId === undefined) return
        const entity = entities[event.instanceId]
        if (entity) {
          event.stopPropagation()
          select(entity.entity_id)
        }
      }}
    >
      {shape === 'tree' ? (
        <icosahedronGeometry args={[1, 1]} />
      ) : shape === 'facility' ? (
        <boxGeometry args={[2, 2, 2]} />
      ) : (
        <cylinderGeometry args={[1, 1, 2, 4]} />
      )}
      <meshStandardMaterial flatShading />
    </instancedMesh>
  )
}

export function CadInstances3D({
  entities,
  selected,
  select,
}: {
  entities: Entity[]
  selected: string | null
  select: (id: string) => void
}) {
  const groups = useMemo(() => {
    const trees: Entity[] = [],
      facilities: Entity[] = [],
      markers: Entity[] = []
    for (const e of entities)
      (e.kind === 'tree'
        ? trees
        : e.kind === 'facility'
          ? facilities
          : markers
      ).push(e)
    return { trees, facilities, markers }
  }, [entities])
  return (
    <>
      <Batch
        entities={groups.trees}
        selected={selected}
        select={select}
        shape="tree"
      />
      <Batch
        entities={groups.facilities}
        selected={selected}
        select={select}
        shape="facility"
      />
      <Batch
        entities={groups.markers}
        selected={selected}
        select={select}
        shape="marker"
      />
    </>
  )
}

export function ReferenceLines3D({
  entities,
  select,
  selected,
}: {
  entities: Entity[]
  select: (id: string) => void
  selected: string | null
}) {
  const lines = useMemo(() => {
    const positions: number[] = [],
      owners: string[] = []
    for (const e of entities) {
      const g = e.geometry,
        z = e.vertical.z_min_m ?? 0
      if (g.type === 'point') continue
      for (const pts of g.type === 'polygon' ? g.rings : [g.coordinates]) {
        for (let i = 1; i < pts.length; i++) {
          positions.push(
            pts[i - 1][0],
            z,
            -pts[i - 1][1],
            pts[i][0],
            z,
            -pts[i][1],
          )
          owners.push(e.entity_id)
        }
      }
    }
    const geometry = new BufferGeometry()
    geometry.setAttribute(
      'position',
      new BufferAttribute(new Float32Array(positions), 3),
    )
    geometry.setAttribute(
      'color',
      new BufferAttribute(new Float32Array(positions.length), 3),
    )
    return { geometry, owners }
  }, [entities])
  useEffect(() => () => lines.geometry.dispose(), [lines])
  useLayoutEffect(() => {
    const colors = lines.geometry.getAttribute('color'),
      ink = new Color('#80968d'),
      hi = new Color('#b9ef60')
    lines.owners.forEach((id, i) => {
      const c = selected === id ? hi : ink
      colors.setXYZ(i * 2, c.r, c.g, c.b)
      colors.setXYZ(i * 2 + 1, c.r, c.g, c.b)
    })
    colors.needsUpdate = true
  }, [lines, selected])
  return (
    <lineSegments
      geometry={lines.geometry}
      onClick={(event) => {
        if (event.delta >= 5 || event.index === undefined) return
        const owner = lines.owners[Math.floor(event.index / 2)]
        if (owner) {
          event.stopPropagation()
          select(owner)
        }
      }}
    >
      <lineBasicMaterial vertexColors />
    </lineSegments>
  )
}
