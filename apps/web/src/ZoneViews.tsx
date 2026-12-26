import { useMemo } from 'react'
import { Group, Line, Path, Text } from 'react-konva'
import type { KonvaEventObject } from 'konva/lib/Node'
import type { Domain } from '@groundcheck/contracts'
import { useUI, type Entity, type XY } from './model'

type Props = { entity: Entity; origin: XY }
type Face = Domain['HeightZoneModel']['mesh']['faces'][number]
const colors = ['#75b5af', '#9baecf', '#e5bd89', '#afc091', '#cc9dbe']

export function ZonePlan({
  entity: e,
  origin,
  scale,
}: Props & { scale: number }) {
  const { selected, zone, boundary, pickZone } = useUI()
  const m = e.height_zones!,
    p = m.proposal
  const active = selected === e.entity_id,
    pixel = 1 / scale
  const local = ([x, y]: XY) => [x - origin[0], origin[1] - y]
  const xy = (line: XY[]) => line.flatMap(local)
  const choose =
    (id: string | null, edge?: string) => (ev: KonvaEventObject<Event>) => {
      if (!active) return
      ev.cancelBubble = true
      pickZone(e.entity_id, id, edge)
    }
  return (
    <Group>
      {m.zones.map((z, i) => (
        <Path
          key={z.zone_id}
          name="height-zone"
          id={z.zone_id}
          data={z.rings
            .map(
              (r) =>
                'M' +
                r
                  .map(local)
                  .map((pt) => pt.join(' '))
                  .join('L') +
                'Z',
            )
            .join(' ')}
          fillRule="evenodd"
          fill={
            active && z.zone_id === zone ? '#bbe664' : colors[i % colors.length]
          }
          stroke={active ? '#07564f' : '#526b75'}
          strokeWidth={pixel * (active ? 2 : 1)}
          onTap={choose(z.zone_id)}
          onClick={choose(z.zone_id)}
        />
      ))}
      {e.geometry.type === 'polygon' && (
        <Path
          name="height-outline"
          data={e.geometry.rings
            .map(
              (r) => 'M' + r.map(([x, y]) => [x, -y].join(' ')).join('L') + 'Z',
            )
            .join(' ')}
          stroke={active ? '#07564f' : '#526b75'}
          strokeWidth={pixel * (active ? 2 : 1)}
          listening={false}
        />
      )}
      {active && (
        <>
          {p.seams.flatMap((c) =>
            c.segments.map((s, j) => (
              <Line
                key={c.boundary_id + j}
                points={xy(s.points)}
                stroke="#526675"
                dash={[pixel * 2, pixel * 3]}
                strokeWidth={pixel}
                listening={false}
              />
            )),
          )}
          {m.boundaries.map((b, i) => {
            const cut = p.cuts[i],
              focused = boundary === b.boundary_id
            return (
              <Group
                key={b.boundary_id}
                name="height-boundary"
                id={b.boundary_id}
                onClick={choose(null, b.boundary_id)}
                onTap={choose(null, b.boundary_id)}
              >
                {focused && (
                  <Line
                    points={xy(b.points)}
                    stroke="#fff7a8"
                    strokeWidth={pixel * 10}
                  />
                )}
                <Line
                  points={xy(cut.points)}
                  stroke="#be5415"
                  dash={[pixel * 6, pixel * 4]}
                  strokeWidth={pixel * 3}
                  hitStrokeWidth={pixel * 9}
                />
                {cut.segments.map((s, j) => (
                  <Line
                    key={j}
                    points={xy(s.points)}
                    stroke="#006b65"
                    strokeWidth={pixel * 3}
                    hitStrokeWidth={pixel * 9}
                  />
                ))}
                <Line
                  name="reviewed-cut"
                  points={xy(b.points)}
                  stroke={b.offset_m ? '#7322aa' : 'transparent'}
                  strokeWidth={pixel * 2}
                  hitStrokeWidth={pixel * 9}
                />
              </Group>
            )
          })}
          {[...p.labels, ...p.numbers].map((l) => {
            const [x, y] = local(l.point)
            const text = 'floors' in l ? l.floors + 'F' : e.label
            return (
              <Text
                key={l.handle}
                x={x}
                y={y - 11 * pixel}
                fontSize={pixel * 12}
                text={text}
                fill="#113539"
                stroke="white"
                strokeWidth={pixel * 2.3}
                fillAfterStrokeEnabled
                fontStyle="bold"
                listening={false}
              />
            )
          })}
        </>
      )}
    </Group>
  )
}

function Surface({
  face,
  origin,
  color,
}: {
  face: Face
  origin: XY
  color: string
}) {
  const vertices = useMemo(
    () =>
      new Float32Array(
        face.vertices.flatMap(([x, y, z]) => [x - origin[0], z, origin[1] - y]),
      ),
    [face, origin],
  )
  return (
    <mesh
      userData={{
        kind: face.kind,
        zone_id: face.zone_id,
        boundary_id: face.boundary_id,
      }}
      name={face.kind}
    >
      <bufferGeometry
        onUpdate={(g) => {
          g.computeVertexNormals()
          g.computeBoundingSphere()
        }}
      >
        <bufferAttribute attach="attributes-position" args={[vertices, 3]} />
      </bufferGeometry>
      <meshStandardMaterial flatShading color={color} roughness={0.9} />
    </mesh>
  )
}

export function ZoneBody({ entity: e, origin }: Props) {
  const { selected, zone, boundary, pickZone } = useUI()
  const m = e.height_zones!
  const anchor = m.proposal.rings[0][0]
  return (
    <group
      position={[anchor[0] - origin[0], 0, origin[1] - anchor[1]]}
      onClick={(ev) => {
        if (ev.delta >= 5 || selected !== e.entity_id) return
        ev.stopPropagation()
        const hit = ev.object.userData
        pickZone(e.entity_id, hit.zone_id, hit.boundary_id)
      }}
    >
      {m.mesh.faces.map((face, i) => {
        const index = m.zones.findIndex((z) => z.zone_id === face.zone_id)
        const highlight =
          selected === e.entity_id &&
          (zone === face.zone_id || (!zone && !boundary))
        const step = face.kind === 'step'
        const color =
          step && boundary === face.boundary_id
            ? '#ffb440'
            : highlight && zone
              ? '#b5e363'
              : step
                ? '#d58143'
                : highlight && face.kind === 'roof'
                  ? '#b7e6b2'
                  : colors[index % colors.length]
        return (
          <Surface
            key={m.review_hash + i}
            face={face}
            origin={anchor}
            color={color}
          />
        )
      })}
    </group>
  )
}
