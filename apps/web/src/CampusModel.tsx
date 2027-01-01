import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useFrame, useThree, type ThreeEvent } from '@react-three/fiber'
import {
  CanvasTexture,
  Color,
  DoubleSide,
  Group,
  Path,
  Shape,
  SRGBColorSpace,
} from 'three'
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js'
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js'
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js'
import { type XY, type XYZ } from './model'
import type { Campus } from './campusEvidence'
import {
  close,
  ink,
  matchesPick,
  pickPlane,
  type Pick,
  type Grid,
  type Mark,
  type Note,
} from './campusGeometry'

const down: XYZ = [-Math.PI / 2, 0, 0]
const passive = () => {}
const at = (xy: XY, origin: XY, z = 0): XYZ => [
  xy[0] - origin[0],
  z,
  origin[1] - xy[1],
]

function Flat({
  rings,
  origin,
  level,
  color,
  name,
  onPick,
  offset = 1,
}: {
  rings: XY[][]
  origin: XY
  level: number
  color: string
  name: string
  onPick?: () => void
  offset?: number
}) {
  const [x, y] = rings[0][0]
  const shape = useMemo(() => {
    const s = new Shape()
    rings.forEach((r, i) => {
      const p = i ? new Path() : s
      r.forEach(([u, v], j) =>
        j ? p.lineTo(u - x, v - y) : p.moveTo(u - x, v - y),
      )
      p.closePath()
      if (i) s.holes.push(p)
    })
    return s
  }, [rings, x, y])
  return (
    <mesh
      name={name}
      position={at([x, y], origin, level)}
      rotation={down}
      renderOrder={offset}
      onClick={
        onPick
          ? (e) => {
              if (e.delta < 5) {
                e.stopPropagation()
                onPick()
              }
            }
          : undefined
      }
    >
      <shapeGeometry args={[shape]} />
      <meshBasicMaterial
        side={DoubleSide}
        color={color}
        polygonOffset
        polygonOffsetUnits={-offset}
        polygonOffsetFactor={0}
      />
    </mesh>
  )
}
// A sprite is camera-facing. Its intersection belongs to the label, so
// look up the hit on the actual review plane for the candidates underneath.
function pickOverlay(
  e: ThreeEvent<MouseEvent>,
  c: Campus,
  origin: XY,
  id: string,
) {
  if (!c.b || c.study?.mode !== 'plane') return false
  const p = e.intersections.find(
    (hit) => hit.object.name === 'exterior-hit-plane',
  )?.point
  if (!p) return false
  const xy: XY = [p.x + origin[0], origin[1] - p.z]
  c.select(pickPlane(c.b, c.marks, xy, e.camera.zoom, id), 'model')
  return true
}
function Pins({
  note,
  active,
  origin,
  c,
}: {
  note: Note
  active: boolean
  origin: XY
  c: Campus
}) {
  const group = useRef<Group>(null)
  const expanded = !!c.study
  const image = useMemo(() => {
    const canvas = document.createElement('canvas')
    canvas.width = expanded ? 460 : 112
    canvas.height = 112
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = active ? ink.active : '#813662'
    ctx.strokeStyle = '#fff'
    ctx.lineWidth = 7
    ctx.beginPath()
    ctx.roundRect(5, 6, canvas.width - 10, 100, expanded ? 25 : 50)
    ctx.fill()
    ctx.stroke()
    ctx.fillStyle = 'white'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.font = 'bold ' + (expanded ? 44 : 65) + 'px sans-serif'
    ctx.fillText(
      expanded ? note.text : 'i',
      canvas.width / 2,
      57,
      canvas.width - 22,
    )
    const tex = new CanvasTexture(canvas)
    tex.colorSpace = SRGBColorSpace
    return tex
  }, [active, note, expanded])
  useLayoutEffect(() => () => image.dispose(), [image])
  useFrame(({ camera }) => {
    if (group.current)
      group.current.scale.setScalar((expanded ? 27 : 15) / camera.zoom)
  })
  return (
    <group
      ref={group}
      position={at(note.point, origin)}
      userData={{ locationPin: true }}
    >
      <sprite
        name={'plan-note/' + note.id}
        renderOrder={120}
        scale={[image.image.width / 112, 1, 1]}
        onClick={(e) => {
          if (e.delta < 5) {
            e.stopPropagation()
            if (!pickOverlay(e, c, origin, note.id))
              c.showNote(note.id, 'model')
          }
        }}
      >
        <spriteMaterial
          map={image}
          transparent
          depthTest={false}
          depthWrite={false}
        />
      </sprite>
    </group>
  )
}

function StripLocator({ paths, origin }: { paths: XY[][]; origin: XY }) {
  const focus = useMemo(() => {
    if (!paths.length) return
    const geo = new LineSegmentsGeometry().setPositions(
      paths.flatMap((link) => link.flatMap((p) => at(p, origin))),
    )
    const material = new LineMaterial({
      color: 0xc47a0b,
      linewidth: 2.5,
      toneMapped: false,
      depthWrite: false,
      transparent: true,
    })
    const batch = new LineSegments2(geo, material)
    batch.name = 'grid-locator'
    batch.renderOrder = 7
    batch.raycast = passive
    return batch
  }, [paths, origin])
  useFrame(({ camera }) => {
    if (focus) focus.visible = camera.zoom < 7
  })
  useLayoutEffect(
    () => () => {
      focus?.geometry.dispose()
      focus?.material.dispose()
    },
    [focus],
  )
  return focus ? <primitive object={focus} /> : null
}
function GridLayer({
  grids,
  origin,
  c,
}: {
  grids: Grid[]
  origin: XY
  c: Campus
}) {
  const [near, change] = useState(false)
  useFrame(({ camera }) => {
    if (camera.zoom > (near ? 28 : 33) !== near) change(!near)
  })
  const data = useMemo(() => {
    const frames: number[] = [],
      rims: number[] = [],
      dots: number[] = [],
      ids: string[] = []
    for (const t of grids) {
      const p = t.corners.map((v) => at(v, origin))
      frames.push(...p[0], ...p[1], ...p[2], ...p[0], ...p[2], ...p[3])
      p.forEach((a, i) => rims.push(...a, ...p[(i + 1) % p.length]))
      if (near)
        for (const d of t.dots) {
          ids.push(t.id + '/' + d.handle)
          const [x, y] = d.center,
            r = d.radius_m
          const count = Math.max(
            12,
            Math.min(
              128,
              Math.ceil(Math.PI / Math.acos(1 - Math.min(1, 0.00005 / r))),
            ),
          )
          const arc = (j: number) =>
            at(
              [
                x + r * Math.cos((2 * Math.PI * j) / count),
                y + r * Math.sin((2 * Math.PI * j) / count),
              ],
              origin,
            )
          for (let j = 0; j < count; j++)
            dots.push(...at(d.center, origin), ...arc(j), ...arc(j + 1))
        }
    }
    return {
      frames: new Float32Array(frames),
      rims: new Float32Array(rims),
      dots: new Float32Array(dots),
      ids,
    }
  }, [grids, origin, near])
  if (!grids.length) return null
  return (
    <group name="external-grids">
      <mesh
        name="tactile-placements"
        renderOrder={7}
        userData={{ placements: grids.map((t) => t.id) }}
        onClick={(ev) => {
          if (ev.delta >= 5 || ev.faceIndex == null) return
          const tile = grids[Math.floor(ev.faceIndex / 2)]
          if (tile) {
            ev.stopPropagation()
            if (!pickOverlay(ev, c, origin, tile.id))
              c.findGrid(tile.id, 'model')
          }
        }}
      >
        <bufferGeometry>
          <bufferAttribute
            attach="attributes-position"
            args={[data.frames, 3]}
          />
        </bufferGeometry>
        <meshBasicMaterial
          color={ink.grid}
          side={DoubleSide}
          polygonOffset
          polygonOffsetUnits={-7}
        />
      </mesh>
      {near && (
        <>
          <lineSegments name="grid-rims" raycast={passive} renderOrder={10}>
            <bufferGeometry>
              <bufferAttribute
                attach="attributes-position"
                args={[data.rims, 3]}
              />
            </bufferGeometry>
            <lineBasicMaterial
              color="#775525"
              depthTest={c.study?.mode !== 'plane'}
              depthWrite={false}
              transparent
            />
          </lineSegments>
          <mesh
            name="grid-disks"
            renderOrder={11}
            userData={{ markers: data.ids }}
            raycast={passive}
          >
            <bufferGeometry>
              <bufferAttribute
                attach="attributes-position"
                args={[data.dots, 3]}
              />
            </bufferGeometry>
            <meshBasicMaterial
              color="#62400e"
              side={DoubleSide}
              polygonOffset
              polygonOffsetUnits={-11}
            />
          </mesh>
        </>
      )}
      {c.tile && (
        <Flat
          name={'grid-active/' + c.tile.id}
          rings={[c.tile.corners]}
          origin={origin}
          level={0}
          color="#ff7821"
          offset={9}
        />
      )}
    </group>
  )
}

function Ink({
  marks,
  origin,
  level,
  active,
  obscured,
}: {
  marks: Mark[]
  origin: XY
  level: number
  active?: Pick
  obscured: boolean
}) {
  const geometry = useMemo(() => {
    const points: number[] = [],
      colors: number[] = [],
      refs: (Pick & { start: number; end: number })[] = []
    for (const m of marks) {
      const selected = matchesPick(m, active)
      if (!m.ink && !selected) continue
      const tint = new Color(selected ? ink.active : m.ink)
      const start = points.length / 6
      for (let j = 1; j < m.points.length; j++) {
        points.push(
          ...at(m.points[j - 1], origin, level),
          ...at(m.points[j], origin, level),
        )
        colors.push(tint.r, tint.g, tint.b, tint.r, tint.g, tint.b)
      }
      refs.push({
        id: m.id,
        start,
        end: points.length / 6,
        edge: m.edge,
        overlap: m.overlap,
      })
    }
    return { p: new Float32Array(points), c: new Float32Array(colors), refs }
  }, [marks, active, origin, level])
  // Keep ground coordinates exact. On a section/plan only, draw the ink
  // after the temporary fill and add a separate pixel-width focus stroke.
  const accent = useMemo(() => {
    const vertices: number[] = []
    for (const r of geometry.refs)
      if (matchesPick(r, active))
        for (let i = 6 * r.start; i < 6 * r.end; i++)
          vertices.push(geometry.p[i])
    if (!vertices.length) return
    const buffers = new LineSegmentsGeometry().setPositions(vertices)
    const mat = new LineMaterial({
      linewidth: 3,
      color: ink.active,
      depthWrite: false,
      depthTest: obscured,
      toneMapped: false,
      transparent: true,
    })
    const result = new LineSegments2(buffers, mat)
    result.renderOrder = 8
    result.name = 'selected-exterior-stroke'
    result.raycast = passive
    return result
  }, [geometry, active, obscured])
  useLayoutEffect(
    () => () => {
      accent?.geometry.dispose()
      accent?.material.dispose()
    },
    [accent],
  )
  if (!geometry.p.length) return null
  return (
    <>
      <lineSegments
        name="exterior-traces"
        raycast={passive}
        renderOrder={6}
        userData={{ sources: geometry.refs }}
      >
        <bufferGeometry>
          <bufferAttribute
            attach="attributes-position"
            args={[geometry.p, 3]}
          />
          <bufferAttribute attach="attributes-color" args={[geometry.c, 3]} />
        </bufferGeometry>
        <lineBasicMaterial
          vertexColors
          depthWrite={false}
          depthTest={obscured}
          transparent
        />
      </lineSegments>
      {accent && <primitive object={accent} />}
    </>
  )
}

function Review({ c, origin }: { c: Campus; origin: XY }) {
  const b = c.b!,
    s = c.study!
  const { gl, camera, invalidate } = useThree()
  const clipped = s.mode === 'cut',
    plane = s.mode === 'plane'
  useLayoutEffect(() => {
    if (!clipped) return
    const initial = gl.localClippingEnabled
    gl.localClippingEnabled = true
    invalidate()
    return () => {
      gl.localClippingEnabled = initial
      invalidate()
    }
  }, [clipped, gl, invalidate])
  const level = b.base + (clipped ? s.cut : 0)
  const marks = useMemo(() => {
    const list: Mark[] = []
    for (const r of b.shape)
      list.push({ id: 'approved', ink: ink.shell, points: close(r) })
    for (const part of b.parts)
      for (const ring of part.rings)
        list.push({ id: part.id, ink: ink.shell, points: close(ring) })
    if (!clipped) list.push(...c.marks)
    if (c.ruler?.valid && !clipped)
      list.push({
        id: 'measure',
        points: c.ruler.range.map((p) => p[0].point),
        ink: ink.axis,
      })
    return list
  }, [b, clipped, c.marks, c.ruler])
  const zones = b.entity.height_zones?.zones ?? [
    {
      rings: b.shape,
      zone_id: 'single',
      floors: 1,
      floor_height_m: b.height ?? 0,
    },
  ]
  const pointer = (e: ThreeEvent<MouseEvent>) => {
    if (e.delta >= 5) return
    e.stopPropagation()
    const q: XY = [e.point.x + origin[0], origin[1] - e.point.z]
    c.select(pickPlane(b, clipped ? [] : c.marks, q, camera.zoom), 'model')
  }
  return (
    <>
      {plane && (
        <Flat
          name="datum-outline"
          rings={b.shape}
          level={b.base}
          color="#cfdfdc"
          origin={origin}
        />
      )}
      {clipped &&
        zones.map(
          (zone, i) =>
            s.cut < zone.floors * zone.floor_height_m && (
              <Flat
                key={zone.zone_id}
                name={'temporary-section/' + zone.zone_id}
                rings={zone.rings}
                level={level}
                color={i % 2 ? '#ffe0b3' : '#f4cf91'}
                origin={origin}
              />
            ),
        )}
      {(plane || clipped) &&
        b.parts.map(
          (p) =>
            (plane || s.cut < p.zone.floors * p.zone.floor_height_m) && (
              <Flat
                key={p.id}
                name={p.id}
                level={level}
                rings={p.rings}
                offset={2}
                color={c.hit?.id === p.id ? '#f7782b' : p.color}
                origin={origin}
              />
            ),
        )}
      <Ink
        obscured={!plane && !clipped}
        marks={marks}
        origin={origin}
        level={level}
        active={c.hit}
      />
      <mesh
        name="exterior-hit-plane"
        rotation={down}
        position={at(b.origin, origin, level)}
        onClick={pointer}
      >
        <planeGeometry
          args={[
            Math.max(500, s.aim.width * 8),
            Math.max(500, s.aim.height * 8),
          ]}
        />
        <meshBasicMaterial
          colorWrite={false}
          depthWrite={false}
          side={DoubleSide}
        />
      </mesh>
    </>
  )
}
export function CampusModel({ c, origin }: { c: Campus; origin: XY }) {
  const grids = useMemo(
    () =>
      c.b ? c.b.grids.flatMap((x) => x.items) : (c.library?.data.tiles ?? []),
    [c.b, c.library],
  )
  if (!c.available || !c.library) return null
  return (
    <group name="exterior-evidence">
      {c.study && c.b && <Review c={c} origin={origin} />}
      {!c.study && <StripLocator paths={c.library.strips} origin={origin} />}
      <GridLayer grids={grids} origin={origin} c={c} />
      {(c.b
        ? [...new Set([...c.b.pilotis, ...(c.note ? [c.note] : [])])]
        : c.markers
      ).map((note) => (
        <Pins
          key={note.id}
          note={note}
          active={c.hit?.id === note.id}
          origin={origin}
          c={c}
        />
      ))}
    </group>
  )
}
