import { useMemo, useRef } from 'react'
import { useFrame, type ThreeEvent } from '@react-three/fiber'
import {
  Arrow,
  Circle,
  Group,
  Label,
  Line,
  Shape,
  Tag,
  Text,
} from 'react-konva'
import {
  DoubleSide,
  Group as Group3,
  Mesh,
  OrthographicCamera,
  Path,
  Quaternion,
  Shape as Shape3,
  Vector3,
} from 'three'
import type { SunOverlay } from './sunContext'
import type { XY, XYZ } from './model'
import { shadowMesh } from './sunGroundMesh'

type Zone = SunOverlay['model']['zones'][number]
type Ray = SunOverlay['model']['rays'][number]
type Contact = NonNullable<Ray['hit']>
const ink = '#173546',
  sunlight = '#ffd44c',
  wall = '#e65522',
  over = '#007f9b',
  shade = '#17375a'
const colorOf = (r: Ray) =>
  ({ clear: sunlight, blocked: wall, night: ink, unknown: '#737785' })[r.state]
const matches = (zone: Zone, contact?: Contact | null) =>
  zone.entity_id === contact?.entity_id && zone.zone_id === contact.zone_id
function emphasis(zone: Zone, ray?: Ray) {
  if (matches(zone, ray?.hit) || ray?.ties.some((c) => matches(zone, c)))
    return wall
  return ray?.passed.some((c) => matches(zone, c)) ? over : undefined
}

// Contacts are returned in physical site XYZ. Only an unobstructed ray needs a
// drawing endpoint. Stop above the roofs, or at a finite length near the horizon.
function activeRay({ study, model, index }: SunOverlay) {
  const start = study.locations[index]?.xy,
    ray = model.rays[index]
  if (!start || !ray || ray.state === 'night' || ray.state === 'unknown') return
  const az = (study.azimuth_deg * Math.PI) / 180
  const el = (study.elevation_deg * Math.PI) / 180
  // Follow the same horizontal and vertical display limits as the camera.
  // The solver still tests every wall, including those beyond this segment.
  const length = Math.min(80 / Math.sin(el), 55 / Math.cos(el))
  const reach = length * Math.cos(el)
  const end: XY = ray.hit?.xy ?? [
    start[0] + reach * Math.sin(az),
    start[1] + reach * Math.cos(az),
  ]
  return {
    start,
    end,
    height: ray.hit?.ray_m ?? length * Math.sin(el),
    ray: {
      ...ray,
      passed: ray.passed.filter((c) => ray.hit || c.distance_m <= reach),
    },
    color: colorOf(ray),
  }
}

function PlanFill({
  polygons,
  fill,
  stroke,
  width,
  name,
}: {
  polygons: XY[][][]
  fill: string
  stroke?: string
  width: number
  name: string
}) {
  if (!polygons.length) return null
  return (
    <Shape
      name={name}
      fill={fill}
      fillRule="evenodd"
      stroke={stroke}
      strokeWidth={width}
      listening={false}
      sceneFunc={(ctx, s) => {
        ctx.beginPath()
        for (const rings of polygons)
          for (const ring of rings) {
            ring.forEach(([x, y], i) =>
              i ? ctx.lineTo(x, -y) : ctx.moveTo(x, -y),
            )
            ctx.closePath()
          }
        ctx.fillStrokeShape(s)
      }}
    />
  )
}

export function SunPlan({ sun, scale }: { sun: SunOverlay; scale: number }) {
  const { model, study, index, pick } = sun
  const cast = activeRay(sun),
    px = 1 / scale
  const points = cast
    ? [cast.start[0], -cast.start[1], cast.end[0], -cast.end[1]]
    : []
  const where = cast?.ray.hit
  return (
    <Group name="sun-overlay">
      <PlanFill
        name="sun-shadow"
        polygons={model.areas.shadow_polygons}
        fill={shade + '63'}
        width={px}
        stroke={shade + '83'}
      />
      <PlanFill
        name="sun-ground-only"
        polygons={model.areas.only_ground_polygons}
        fill="#ae7bcc44"
        width={1.5 * px}
        stroke="#663f83"
      />
      {model.zones.map((z) => {
        const accent = emphasis(z, cast?.ray)
        if (!accent && model.mode === 'zones') return null
        return (
          <PlanFill
            key={z.entity_id + '/' + z.zone_id}
            name="sun-zone"
            polygons={[z.rings]}
            fill={accent ? accent + '99' : '#f4eedf'}
            stroke={accent ?? '#69685d'}
            width={px * (accent ? 2.6 : 1.2)}
          />
        )
      })}
      {cast && (
        <>
          <Line
            points={points}
            stroke={ink}
            strokeWidth={5.5 * px}
            listening={false}
          />
          <Arrow
            name="sun-ray"
            points={points}
            stroke={cast.color}
            fill={cast.color}
            strokeWidth={3 * px}
            pointerLength={9 * px}
            pointerWidth={10 * px}
            hitStrokeWidth={11 * px}
            onClick={(e) => {
              e.cancelBubble = true
              pick(index)
            }}
            onTap={(e) => {
              e.cancelBubble = true
              pick(index)
            }}
          />
          {cast.ray.passed.map((c, i) => (
            <Group
              key={c.entity_id + '/' + c.zone_id}
              x={c.xy[0]}
              y={-c.xy[1]}
              scaleX={px}
              scaleY={px}
              listening={false}
            >
              <Circle
                radius={4.5}
                fill="white"
                stroke={over}
                strokeWidth={2.5}
              />
              {i === 0 && (
                <Label x={10} y={-11}>
                  <Tag fill="#00637a" cornerRadius={5} />
                  <Text
                    text={'통과 ' + c.ray_m.toFixed(1) + ' m'}
                    fill="white"
                    fontSize={12}
                    fontStyle="bold"
                    padding={5}
                  />
                </Label>
              )}
            </Group>
          ))}
          {where && (
            <Group x={where.xy[0]} y={-where.xy[1]} scaleX={px} scaleY={px}>
              <Circle
                name="sun-contact"
                fill={wall}
                radius={6}
                stroke="white"
                strokeWidth={2}
                onClick={(e) => {
                  e.cancelBubble = true
                  pick(index)
                }}
                onTap={(e) => {
                  e.cancelBubble = true
                  pick(index)
                }}
              />
              <Label x={10} y={-11} listening={false}>
                <Tag fill="#943411" cornerRadius={5} />
                <Text
                  text={'접점 ' + where.ray_m.toFixed(1) + ' m'}
                  fill="white"
                  fontSize={12}
                  fontStyle="bold"
                  padding={5}
                />
              </Label>
            </Group>
          )}
        </>
      )}
      {study.locations.map(({ xy, key }, i) => (
        <Group
          key={key}
          x={xy[0]}
          y={-xy[1]}
          scaleX={px}
          scaleY={px}
          onClick={(e) => {
            e.cancelBubble = true
            pick(i)
          }}
          onTap={(e) => {
            e.cancelBubble = true
            pick(i)
          }}
        >
          <Circle
            id={key}
            name="sun-point"
            radius={i === index ? 8 : 5}
            fill={colorOf(model.rays[i])}
            stroke="white"
            strokeWidth={i === index ? 2.5 : 1.5}
            hitStrokeWidth={9}
          />
          {i === index && <Circle radius={2.5} fill={ink} listening={false} />}
        </Group>
      ))}
    </Group>
  )
}

function outline(rings: XY[][], [ox, oy]: XY) {
  const s = new Shape3()
  for (const [i, ring] of rings.entries()) {
    const loop = i ? new Path() : s
    ring.forEach(([x, y], j) =>
      j ? loop.lineTo(x - ox, y - oy) : loop.moveTo(x - ox, y - oy),
    )
    loop.closePath()
    if (i) s.holes.push(loop)
  }
  return s
}

function Ground({
  polygons,
  origin,
  tint,
}: {
  polygons: XY[][][]
  origin: XY
  tint: string
}) {
  const mesh = useMemo(() => shadowMesh(polygons, origin), [polygons, origin])
  if (!mesh.indices.length) return null
  return (
    <mesh
      name="sun-ground"
      rotation-x={-Math.PI / 2}
      position-y={0.025}
      raycast={() => {}}
    >
      <bufferGeometry>
        <bufferAttribute
          attach="attributes-position"
          args={[mesh.positions, 3]}
        />
        <bufferAttribute attach="index" args={[mesh.indices, 1]} />
      </bufferGeometry>
      <meshBasicMaterial
        color={tint}
        transparent
        opacity={0.48}
        side={DoubleSide}
        depthWrite={false}
      />
    </mesh>
  )
}

function Mass({
  zone,
  origin,
  accent,
  comparison,
}: {
  zone: Zone
  origin: XY
  accent?: string
  comparison: boolean
}) {
  const shape = useMemo(() => outline(zone.rings, origin), [zone, origin])
  const options = useMemo(
    () => ({ depth: zone.roof_m, bevelEnabled: false }),
    [zone.roof_m],
  )
  return (
    <group rotation-x={-Math.PI / 2}>
      {comparison && (
        <mesh name="sun-comparison" raycast={() => {}}>
          <extrudeGeometry args={[shape, options]} />
          <meshLambertMaterial color={accent ? '#ffd2a2' : '#edeee8'} />
        </mesh>
      )}
      {accent && (
        <mesh
          name="sun-roof"
          position-z={zone.roof_m}
          renderOrder={50}
          raycast={() => {}}
        >
          <shapeGeometry args={[shape]} />
          <meshBasicMaterial
            color={accent}
            transparent
            opacity={0.76}
            side={DoubleSide}
            depthTest={false}
            depthWrite={false}
          />
        </mesh>
      )}
    </group>
  )
}

// Match pointer and paint order for screen annotations visible through walls.
// Raycaster still computes each real intersection point and hit shape.
const overlayPick: Mesh['raycast'] = function (this: Mesh, rays, hits) {
  const start = hits.length
  Mesh.prototype.raycast.call(this, rays, hits)
  for (let i = start; i < hits.length; i++)
    hits[i].distance = 1 / this.renderOrder
}

// Analysis glyphs stay at a constant screen size even when the orbit camera
// zooms. Depth is intentionally disabled only for the annotation layer.
function Marker({
  at,
  color,
  size,
  pick,
  name,
}: {
  at: XYZ
  color: string
  size: number
  pick: () => void
  name: string
}) {
  const ref = useRef<Group3>(null)
  useFrame(({ camera }) => {
    if (!ref.current || !(camera instanceof OrthographicCamera)) return
    ref.current.quaternion.copy(camera.quaternion)
    ref.current.scale.setScalar(size / camera.zoom)
  })
  return (
    <group
      name={name}
      ref={ref}
      position={at}
      onClick={(e) => {
        if (e.delta < 5) {
          e.stopPropagation()
          pick()
        }
      }}
    >
      <mesh renderOrder={90} raycast={overlayPick}>
        <circleGeometry args={[1, 24]} />
        <meshBasicMaterial
          color="white"
          transparent
          depthTest={false}
          depthWrite={false}
        />
      </mesh>
      <mesh renderOrder={91} raycast={() => {}}>
        <circleGeometry args={[0.73, 24]} />
        <meshBasicMaterial
          color={color}
          transparent
          depthTest={false}
          depthWrite={false}
        />
      </mesh>
    </group>
  )
}

function Beam({
  from,
  to,
  color,
  select,
}: {
  from: XYZ
  to: XYZ
  color: string
  select?: () => void
}) {
  const ref = useRef<Group3>(null)
  const axis = new Vector3(...to).sub(new Vector3(...from))
  const length = axis.length()
  const center = new Vector3(...from).addScaledVector(axis, 0.5)
  const rotation = new Quaternion().setFromUnitVectors(
    new Vector3(0, 1, 0),
    axis.normalize(),
  )
  useFrame(({ camera }) => {
    if (!ref.current || !(camera instanceof OrthographicCamera)) return
    const unit = (select ? 1 : 0.55) / camera.zoom
    ref.current.scale.set(unit, length, unit)
  })
  const click = (e: ThreeEvent<MouseEvent>) => {
    if (select && e.delta < 5) {
      e.stopPropagation()
      select()
    }
  }
  if (length < 1e-8) return null
  return (
    <group
      ref={ref}
      position={center}
      quaternion={rotation}
      name={select ? 'sun-ray' : 'sun-height'}
      onClick={click}
    >
      {[ink, color].map((t, i) => (
        <mesh
          key={i}
          renderOrder={60 + i}
          raycast={select && !i ? overlayPick : () => {}}
        >
          <cylinderGeometry args={[i ? 1.65 : 2.7, i ? 1.65 : 2.7, 1, 8]} />
          <meshBasicMaterial
            color={t}
            transparent
            depthTest={false}
            depthWrite={false}
          />
        </mesh>
      ))}
    </group>
  )
}

export function SunModel({ sun, origin }: { sun: SunOverlay; origin: XY }) {
  const { index, model, study, pick } = sun
  const cast = activeRay(sun)
  const world = ([x, y]: XY, z: number): XYZ => [
    x - origin[0],
    z,
    origin[1] - y,
  ]
  const contacts = cast
    ? [...cast.ray.passed, ...(cast.ray.hit ? [cast.ray.hit] : [])]
    : []
  const choose = () => pick(index)
  return (
    <group name="sun-overlay">
      <Ground
        key={'shadow/' + study.input_hash + model.mode}
        polygons={model.areas.shadow_polygons}
        origin={origin}
        tint={shade}
      />
      <Ground
        key={'comparison/' + study.input_hash + model.mode}
        polygons={model.areas.only_ground_polygons}
        origin={origin}
        tint="#764491"
      />
      {model.zones.map((z) => {
        const accent = emphasis(z, cast?.ray)
        return accent || model.mode !== 'zones' ? (
          <Mass
            key={z.entity_id + '/' + z.zone_id}
            zone={z}
            comparison={model.mode !== 'zones'}
            origin={origin}
            accent={accent}
          />
        ) : null
      })}
      {cast && (
        <Beam
          from={world(cast.start, 0)}
          to={world(cast.end, cast.height)}
          color={cast.color}
          select={choose}
        />
      )}
      {contacts.map((c) => (
        <group key={c.entity_id + '/' + c.zone_id}>
          <Beam
            from={world(c.xy, c.ray_m)}
            to={world(c.xy, c.roof_m)}
            color={c === cast?.ray.hit ? wall : over}
          />
          <Marker
            at={world(c.xy, c.ray_m)}
            color={c === cast?.ray.hit ? wall : over}
            size={6}
            pick={choose}
            name="sun-contact"
          />
        </group>
      ))}
      {study.locations.map(({ key, xy }, i) => (
        <Marker
          key={key}
          at={world(xy, 0)}
          color={colorOf(model.rays[i])}
          size={i === index ? 8 : 5}
          pick={() => pick(i)}
          name={'sun-point/' + key}
        />
      ))}
    </group>
  )
}
