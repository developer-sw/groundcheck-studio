import { memo, useLayoutEffect, useMemo } from 'react'
import {
  CanvasTexture,
  Color,
  DoubleSide,
  SRGBColorSpace,
  ShapeUtils,
  Vector2,
} from 'three'
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js'
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js'
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js'
import { captionBox, inkWidth, shade, type Caption } from './annexDrawing'
import type { XY } from './model'
import type { Item } from './siteModel'

function CaptionPlane({ note, origin }: { note: Caption; origin: XY }) {
  const title = useMemo(() => {
    const box = captionBox(note)
    if (!box) return
    const canvas = document.createElement('canvas')
    canvas.width = Math.min(
      1536,
      Math.max(64, Math.round((160 * box.width) / box.height)),
    )
    canvas.height = 160
    const c = canvas.getContext('2d')!
    c.font = 'bold 140px "Malgun Gothic",sans-serif'
    c.textBaseline = 'middle'
    c.textAlign = 'center'
    c.strokeStyle = '#fff5df'
    c.fillStyle = shade.label
    c.lineWidth = 16
    c.lineJoin = 'round'
    const args = [
      note.text.trim(),
      canvas.width / 2,
      84,
      canvas.width - 10,
    ] as const
    c.strokeText(...args)
    c.fillText(...args)
    const map = new CanvasTexture(canvas)
    map.colorSpace = SRGBColorSpace
    map.anisotropy = 4
    return { map, box }
  }, [note])
  useLayoutEffect(() => () => title?.map.dispose(), [title])
  if (!title) return null
  const { map, box } = title
  return (
    <mesh
      name="annex-text"
      raycast={() => {}}
      renderOrder={3}
      rotation={[-Math.PI / 2, 0, box.angle]}
      position={[box.center[0] - origin[0], 0.012, origin[1] - box.center[1]]}
    >
      <planeGeometry args={[box.width, box.height]} />
      <meshBasicMaterial
        map={map}
        transparent
        depthWrite={false}
        toneMapped={false}
      />
    </mesh>
  )
}

type Batch = { coords: number[]; colors: number[] }
function bundle(items: Item[], origin: XY) {
  const caps: number[] = []
  const widths: number[] = [],
    tints: number[] = []
  const groups: Batch[] = Array.from({ length: 3 }, () => ({
    coords: [],
    colors: [],
  }))
  const local = ([x, y]: XY, z: number) => [x - origin[0], z, origin[1] - y]
  // Millimetre display offsets belong only to this canvas. Keep depth testing
  // against the buildings. Picking uses the common ground ray, not these lines.
  for (const { annex: a } of items) {
    if (!a || a.label) continue
    if (a.hatch && a.area_m2 && a.source.closed) {
      // Avoid an implicit near-zero edge in the triangulated surface.
      // Retain every endpoint for the actual strokes and pointer proof.
      const last = a.points.at(-1)!
      const closedEnd =
        a.points.length >= 4 &&
        Math.hypot(last[0] - a.points[0][0], last[1] - a.points[0][1]) <= 1e-10
      const ring = (closedEnd ? a.points.slice(0, -1) : a.points).map(
        ([x, y]) => new Vector2(x, y),
      )
      for (const face of ShapeUtils.triangulateShape(ring, []))
        for (const j of face) caps.push(...local(a.points[j], 0))
    }
    const batch = groups[inkWidth(a) > 1.5 ? 0 : a.category === 'axis' ? 1 : 2]
    const color = new Color(shade[a.category]).toArray()
    if (a.ribbon) {
      const ring = a.ribbon.ring
      const faces = ShapeUtils.triangulateShape(
        ring.map(([x, y]) => new Vector2(x, y)),
        [],
      )
      for (const face of faces)
        for (const j of face) {
          widths.push(...local(ring[j], 0.002))
          tints.push(...color)
        }
    }
    const add = (p: XY, q: XY) => {
      if (p[0] === q[0] && p[1] === q[1]) return
      batch.coords.push(...local(p, 0.004), ...local(q, 0.004))
      batch.colors.push(...color, ...color)
    }
    for (let i = 1; i < a.points.length; i++) add(a.points[i - 1], a.points[i])
    a.hatch?.strokes.forEach(([p, q]) => add(p, q))
  }
  const meshes = groups.flatMap(({ coords, colors }, j) => {
    if (!coords.length) return []
    const geo = new LineSegmentsGeometry()
      .setPositions(coords)
      .setColors(colors)
    const material = new LineMaterial({
      vertexColors: true,
      linewidth: j === 0 ? 1.9 : 1.05,
      transparent: true,
      depthWrite: false,
      toneMapped: false,
      dashed: j === 1,
      dashSize: 0.3,
      gapSize: 0.1,
    })
    const lines = new LineSegments2(geo, material)
    if (j === 1) lines.computeLineDistances()
    lines.raycast = () => {}
    lines.name = 'annex-source/' + j
    lines.renderOrder = j === 0 ? 2 : 1
    return [lines]
  })
  return {
    caps: new Float32Array(caps),
    widths: new Float32Array(widths),
    tints: new Float32Array(tints),
    meshes,
  }
}

export const AnnexModel = memo(function AnnexModel({
  items,
  origin,
}: {
  items: Item[]
  origin: XY
}) {
  const { caps, widths, tints, meshes } = useMemo(
    () => bundle(items, origin),
    [items, origin],
  )
  useLayoutEffect(
    () => () => {
      for (const line of meshes) {
        line.geometry.dispose()
        line.material.dispose()
      }
    },
    [meshes],
  )
  return (
    <group name="annex-review">
      {caps.length > 0 && (
        <mesh name="annex-fill" raycast={() => {}}>
          <bufferGeometry>
            <bufferAttribute attach="attributes-position" args={[caps, 3]} />
          </bufferGeometry>
          <meshBasicMaterial
            color="#f4d5a1"
            side={DoubleSide}
            toneMapped={false}
          />
        </mesh>
      )}
      {widths.length > 0 && (
        <mesh name="annex-ink" raycast={() => {}}>
          <bufferGeometry>
            <bufferAttribute attach="attributes-position" args={[widths, 3]} />
            <bufferAttribute attach="attributes-color" args={[tints, 3]} />
          </bufferGeometry>
          <meshBasicMaterial
            vertexColors
            side={DoubleSide}
            toneMapped={false}
          />
        </mesh>
      )}
      {meshes.map((m) => (
        <primitive key={m.name} object={m} />
      ))}
      {items.map((i) =>
        i.annex?.label ? (
          <CaptionPlane key={i.id} origin={origin} note={i.annex.label} />
        ) : null,
      )}
    </group>
  )
})
