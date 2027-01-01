import { useMemo, useLayoutEffect, useState, useRef } from 'react'
import { canvasPoint } from './sitePicking'
import { useFrame, useThree, type ThreeEvent } from '@react-three/fiber'
import { Line as Segment, LineBasicMaterial } from 'three'
import {
  CanvasTexture,
  Frustum,
  Group,
  Color,
  Matrix4,
  InstancedMesh,
  Object3D,
  SRGBColorSpace,
  MeshLambertMaterial,
  CylinderGeometry,
  BoxGeometry,
  IcosahedronGeometry,
  BufferGeometry,
  Float32BufferAttribute,
  DoubleSide,
} from 'three'
import {
  keyOf,
  contains,
  limits,
  targets,
  radius,
  type Item,
  type Landscape,
} from './siteModel'
import { edgeOnly } from './siteInk'
import { canopyOf, memberTop } from './siteCanopy'
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js'
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js'
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js'
import { AnnexModel } from './AnnexModel'
import { EquipmentModel } from './EquipmentModel'
import { RouteModel } from './RouteView'
import { SurfaceModel } from './SurfaceEvidence'
import { StreetModel } from './StreetModel'
import { drawingY } from './siteEquipment'
import { groundDepth } from './issuedDetail'
import { useSurface } from './siteSurface'
import { DistantTrees } from './DistantTrees'
import { TreeMoveModel } from './TreeGraphics'
import type { XY } from './model'
function Leader({ points }: { points: number[][] }) {
  const line = useMemo(
    () =>
      new Segment(
        new BufferGeometry().setAttribute(
          'position',
          new Float32BufferAttribute(points.flat(), 3),
        ),
        new LineBasicMaterial({ color: '#731348' }),
      ),
    [points],
  )
  useLayoutEffect(
    () => () => {
      line.geometry.dispose()
      line.material.dispose()
    },
    [line],
  )
  return <primitive object={line} raycast={() => {}} />
}
type Shape = 'crown' | 'pine' | 'stump' | 'timber' | 'round'
type Part = { item: Item; matrix: Matrix4; color: string }
function geometry(shape: Shape, detail: boolean): BufferGeometry {
  if (shape === 'timber') return new BoxGeometry()
  if (shape === 'stump' || shape === 'round')
    return new CylinderGeometry(
      shape === 'round' ? 0.5 : 0.3,
      0.5,
      1,
      shape === 'round' ? 14 : 6,
    )
  const g =
    shape === 'pine'
      ? new CylinderGeometry(0.012, 0.5, 1, detail ? 10 : 6, detail ? 2 : 1)
      : new IcosahedronGeometry(0.5, detail ? 1 : 0)
  const pos = g.attributes.position,
    colors = []
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i),
      y = pos.getY(i),
      z = pos.getZ(i)
    const noise = Math.sin(17 * x + 7 * y) * Math.sin(15 * z - 2 * y)
    const f = 1 + noise * (detail ? 0.16 : 0.07)
    pos.setXYZ(i, x * f, y, z * f)
    const v = 0.89 + 0.3 * y + 0.1 * noise
    colors.push(v, v, v * 0.93)
  }
  g.setAttribute('color', new Float32BufferAttribute(colors, 3))
  g.computeVertexNormals()
  return g
}
function Batch({
  kind,
  parts,
  detail,
  pick,
}: {
  kind: Shape
  parts: Part[]
  detail: boolean
  pick: (item: Item, ev: ThreeEvent<MouseEvent>) => void
}) {
  const mesh = useMemo(() => {
    const g = geometry(kind, detail)
    const mat = new MeshLambertMaterial({
      vertexColors: !!g.attributes.color,
      flatShading: true,
    })
    const mesh = new InstancedMesh(g, mat, parts.length)
    const shade = new Color()
    parts.forEach((q, i) => {
      mesh.setMatrixAt(i, q.matrix)
      mesh.setColorAt(i, shade.set(q.color))
    })
    mesh.computeBoundingSphere()
    mesh.computeBoundingBox()
    mesh.userData.siteIds = parts.map((q) => q.item.id)
    mesh.name = 'landscape-' + kind
    return mesh
  }, [kind, parts, detail])
  useLayoutEffect(
    () => () => {
      mesh.dispose()
      mesh.geometry.dispose()
      ;(mesh.material as MeshLambertMaterial).dispose()
    },
    [mesh],
  )
  return (
    <primitive
      object={mesh}
      onClick={(ev: ThreeEvent<MouseEvent>) => {
        if (ev.delta < 5 && ev.instanceId !== undefined) {
          ev.stopPropagation()
          pick(parts[ev.instanceId].item, ev)
        }
      }}
    />
  )
}
function compose(items: Item[], level: number, origin: XY) {
  const detail = level === 2
  const obj = new Object3D(),
    groups = new Map<string, { kind: Shape; parts: Part[] }>()
  for (const it of items) {
    const [x, y] = it.xy,
      seed = keyOf(it.id)
    const add = (
      kind: Shape,
      u: number,
      v: number,
      mid: number,
      w: number,
      h: number,
      d: number,
      color: string,
      rot = 0,
    ) => {
      if (!(w > 0 && h > 0 && d > 0)) return
      obj.position.set(u - origin[0], mid, origin[1] - v)
      obj.rotation.y = rot
      obj.scale.set(w, h, d)
      obj.updateMatrix()
      const name =
        kind +
        (detail ? ':' + Math.floor(u / 26) + ':' + Math.floor(v / 26) : '')
      if (!groups.has(name)) groups.set(name, { kind, parts: [] })
      groups
        .get(name)!
        .parts.push({ item: it, matrix: obj.matrix.clone(), color })
    }
    const t = it.tree
    if (t) {
      if (!detail) continue
      const h = t.height_m,
        w = 2 * radius(t)
      if (!h || !w) continue
      const pine = t.habit === 'evergreen'
      const bark = ['#846d53', '#70583d', '#584c39'][seed % 3]
      add(
        'stump',
        x,
        y,
        h * 0.24,
        Math.min(0.24, w * 0.125),
        h * 0.48,
        Math.min(0.24, w * 0.125),
        bark,
      )
      const tone = (
        pine
          ? ['#28624c', '#346843', '#25584d', '#426f44']
          : ['#62944b', '#63944f', '#739844', '#8aab56', '#487c40', '#95ad56']
      )[seed % (pine ? 4 : 6)]
      if (pine) {
        for (let k = 0; k < 3; k++) {
          const width = w * (1 - k * 0.22)
          add(
            'pine',
            x,
            y,
            h * (0.42 + 0.195 * k),
            width,
            h * (k === 2 ? 0.38 : 0.45),
            width,
            [tone, '#386844', '#4c7851'][k],
            seed + k,
          )
        }
      } else {
        const ratio = 0.83
        add('crown', x, y, h * 0.68, w * ratio, h * 0.64, w * ratio, tone, seed)
        for (let j = 0; j < 5; j++) {
          const a = seed + (2 * Math.PI * j) / 5,
            u = x + Math.sin(a) * w * 0.245,
            v = y + Math.cos(a) * w * 0.245
          add(
            'crown',
            u,
            v,
            h * (0.59 + ((seed + j) % 4) * 0.049),
            w * 0.5,
            h * 0.39,
            w * 0.5,
            j % 2 ? tone : '#88a953',
            a,
          )
        }
      }
    } else if (it.fixture) {
      const f = it.fixture,
        { width_m: w, depth_m: d } = f,
        rot = (f.angle_deg * Math.PI) / 180
      if (
        f.kind === 'parking' ||
        f.kind === 'other' ||
        f.kind === 'play' ||
        f.kind === 'exercise' ||
        (level === 0 && f.kind !== 'pergola')
      )
        continue
      const block = (
        u: number,
        v: number,
        z: number,
        width: number,
        height: number,
        depth: number,
        color: string,
        shape: Shape = 'timber',
      ) => {
        const r = f.reflected ? -v : v
        add(
          shape,
          x + Math.cos(rot) * u - Math.sin(rot) * r,
          y + Math.sin(rot) * u + Math.cos(rot) * r,
          z,
          width,
          height,
          depth,
          color,
          rot,
        )
      }
      const wood = '#ba8153',
        metal = '#424f50'
      if (f.kind === 'pergola') {
        const c = canopyOf(f)
        if (!c) continue
        for (const {
          role,
          centre: [u, v, mid],
          size: [length, span, height],
        } of c.members)
          block(u, v, mid, length, height, span, role === 'roof' ? wood : metal)
      } else if (f.kind === 'table') {
        block(0, 0, 0.4, 0.18, 0.8, 0.18, metal, 'round')
        block(0, 0, 0.82, w * 0.52, 0.1, d * 0.52, wood, 'round')
        for (let i = 0; i < 4; i++) {
          const a = (i * Math.PI) / 2
          block(
            w * 0.4 * Math.sin(a),
            d * 0.4 * Math.cos(a),
            0.41,
            w * 0.19,
            0.12,
            d * 0.19,
            wood,
            'round',
          )
          if (detail)
            block(
              w * 0.4 * Math.sin(a),
              d * 0.4 * Math.cos(a),
              0.19,
              0.1,
              0.38,
              0.1,
              metal,
            )
        }
      } else if (f.kind === 'bench') {
        block(0, 0, 0.46, w, 0.11, d, wood)
        block(0, d * 0.43, 0.68, w, 0.41, 0.08, wood)
        for (const i of [-1, 1])
          block(i * w * 0.37, 0, 0.21, 0.09, 0.42, d * 0.8, metal)
      } else if (f.kind === 'recycle') {
        for (const i of [-1, 1])
          for (const j of [-1, 1])
            block(i * w * 0.41, j * d * 0.41, 1.22, 0.13, 2.44, 0.13, metal)
        block(0, 0, 2.5, w, 0.12, d, '#78878a')
        block(0, 0, 0.6, w * 0.82, 1.2, d * 0.7, '#9da5a2')
      }
    } else if (detail && it.area?.kind === 'shrub' && it.area.height_m) {
      const h = it.area.height_m
      for (const [index, poly] of it.area.polygons.entries()) {
        const b = limits(poly[0]),
          step = Math.max(
            0.56,
            b.width / 256,
            b.height / 256,
            Math.sqrt((b.width * b.height) / 1350),
          )
        let count = 0
        // A clipped, deterministic foliage texture, never a count of individual shrubs.
        for (
          let u = b.cx - b.width / 2 + step * 0.35;
          u < b.cx + b.width / 2 && count < 1300;
          u += step
        ) {
          for (
            let v = b.cy - b.height / 2 + step * 0.4;
            v < b.cy + b.height / 2 && count < 1300;
            v += step
          ) {
            const q: XY = [
              u + 0.11 * Math.sin(v * 2 + seed),
              v + 0.13 * Math.cos(u * 4 + seed),
            ]
            if (
              !contains(q, poly[0]) ||
              poly.slice(1).some((r) => contains(q, r))
            )
              continue
            const w = step * 1.21
            add(
              'crown',
              q[0],
              q[1],
              h * 0.47,
              w,
              h * 0.94,
              w,
              (count + index) % 3 ? '#60853a' : '#86a34c',
              count++,
            )
          }
        }
      }
    }
  }
  return groups
}
// Preserve GPU uploads as well as the shared canvas. Each viewport owns
// two base styles and at most one labelled snapshot. A style change with
// labels replaces that snapshot; moving the tile retires its entire pool.
function useGroundTexture(
  view: Landscape['ground'],
  canvas: HTMLCanvasElement,
  annotated: boolean,
) {
  const pool = useMemo(
    () => new Map<HTMLCanvasElement | 'labels', CanvasTexture>(),
    [view],
  )
  const key = annotated ? 'labels' : canvas
  const texture = useMemo(() => {
    const cached = pool.get(key)
    if (cached?.image === canvas) return cached
    const t = new CanvasTexture(canvas)
    t.colorSpace = SRGBColorSpace
    return t
  }, [pool, key, canvas])
  useLayoutEffect(
    () => () => {
      pool.forEach((item) => item.dispose())
      pool.clear()
    },
    [pool],
  )
  useLayoutEffect(() => {
    const old = pool.get(key)
    if (old !== texture) {
      old?.dispose()
      pool.set(key, texture)
    }
  }, [pool, key, texture])
  return texture
}
// Keep the pointer above the procedural bench or roof. These clearances
// are display dimensions only, never surveyed heights or analysis inputs.
function markerBase(item: Item) {
  if (item.tree) return item.tree.height_m ?? 0
  switch (item.fixture?.kind) {
    case undefined:
    case 'parking':
    case 'other':
      return 0
    case 'pergola':
      return memberTop(item.fixture)
    case 'table':
    case 'bench':
      return 0.9
    case 'recycle':
      return 2.6
    default:
      return 0
  }
}
const pointerRadius = 0.33
// The world-sized pointer can contribute just one pixel at campus scale.
// Keep its centre, depth and pick behaviour. The thin screen-space surround
// is only a locator, independent of the measured footprint and scene geometry.
function DistanceRing({
  height,
  color,
  compact = false,
}: {
  height: number
  color: string
  compact?: boolean
}) {
  const ring = useRef<Group>(null)
  useFrame(({ camera }) => {
    const node = ring.current
    if (!node) return
    // In the orthographic studio one world metre spans zoom CSS pixels.
    node.visible =
      camera.zoom > 0 && (compact || camera.zoom * 2 * pointerRadius < 10)
    if (!node.visible) return
    node.quaternion.copy(camera.quaternion)
    node.scale.setScalar((compact ? 1.42 : 1) / camera.zoom)
  })
  return (
    <group ref={ring} name="site-distance-ring" position-y={height}>
      <mesh raycast={() => {}} renderOrder={4}>
        <ringGeometry args={[3, 7, 40]} />
        <meshBasicMaterial color="#fff" depthWrite={false} toneMapped={false} />
      </mesh>
      <mesh raycast={() => {}} renderOrder={5}>
        <ringGeometry args={[4, 6, 40]} />
        <meshBasicMaterial
          color={color}
          depthWrite={false}
          toneMapped={false}
        />
      </mesh>
    </group>
  )
}
// Only the two currently inspected strokes get screen-space line width.
// Keep depth testing and disable picking: the highlight is not a new facility.
function InkModel({
  state,
  origin,
  paired = false,
}: {
  state: Landscape
  origin: XY
  paired?: boolean
}) {
  const { ink, active } = state
  const mesh = useMemo(() => {
    const coords: number[] = []
    if (!active) return
    const z =
      active.surface || active.route
        ? 0
        : active.street
          ? drawingY
          : (active.area?.height_m ?? 0) + (paired ? 0.075 : 0.07)
    const add = ([x, y]: XY) => coords.push(x - origin[0], z, origin[1] - y)
    for (const path of ink) {
      if (path.paired !== paired) continue
      const q = path.points
      for (let j = 1; j < q.length; j++) {
        if (Math.hypot(q[j][0] - q[j - 1][0], q[j][1] - q[j - 1][1]) <= 1e-10)
          continue
        add(q[j - 1])
        add(q[j])
      }
    }
    // Keep the source strokes on the ground. Only the measured outline is
    // repeated at roof level, so internal symbols do not become beams.
    const frame = canopyOf(active.fixture)?.frame
    if (frame && !paired) {
      const top = memberTop(active.fixture) + 0.018
      frame.corners.forEach(([x, y], i) => {
        const [u, v] = frame.corners[(i + 1) % frame.corners.length]
        coords.push(
          x - origin[0],
          top,
          origin[1] - y,
          u - origin[0],
          top,
          origin[1] - v,
        )
      })
    }
    if (!coords.length) return
    const geo = new LineSegmentsGeometry().setPositions(coords)
    const mat = new LineMaterial({
      color: paired ? 0x0968a6 : edgeOnly(active) ? 0xb73574 : 0xc94907,
      linewidth: paired ? 2.6 : 3,
      toneMapped: false,
      depthWrite: false,
      transparent: true,
      dashed: paired,
      dashSize: 0.13,
      gapSize: 0.13,
    })
    const line = new LineSegments2(geo, mat)
    if (paired) line.computeLineDistances()
    line.raycast = () => {}
    line.name = (paired ? 'site-companion/' : 'site-outline/') + active.id
    line.renderOrder = paired ? 10 : 9
    return line
  }, [active, ink, origin, paired])
  useLayoutEffect(
    () => () => {
      mesh?.geometry.dispose()
      mesh?.material.dispose()
    },
    [mesh],
  )
  return mesh ? <primitive object={mesh} /> : null
}

function Tile({ state, origin }: { state: Landscape; origin: XY }) {
  const { canvas, span, left, top, annotated } = useSurface(
    state.tile!,
    state.display.raw,
    state.display.elevation,
  )
  const texture = useGroundTexture(state.tile!, canvas, annotated)
  return (
    <mesh
      rotation-x={-Math.PI / 2}
      position={[
        left + span / 2 - origin[0],
        -0.008,
        origin[1] - top + span / 2,
      ]}
      raycast={() => {}}
    >
      <planeGeometry args={[span, span]} />
      <meshBasicMaterial map={texture} alphaTest={0.12} {...groundDepth} />
    </mesh>
  )
}
export function Landscape3D({
  state,
  origin,
}: {
  state: Landscape
  origin: XY
}) {
  const { items, display, active, pointAt } = state
  const canvasElement = useThree((s) => s.gl.domElement)
  const [level, set] = useState(0),
    previous = useRef(0)
  const detail = level === 2
  const vegetation = useRef<Group>(null)
  const clip = useMemo(() => new Frustum(), [])
  const projection = useMemo(() => new Matrix4(), [])
  useFrame(({ camera }) => {
    // Three's sphere includes empty space above each wide, low ground tile.
    // Use its actual bounds for elevated facade views. The parent transforms
    // are identity and instance matrices already use the shared render origin.
    if (detail && vegetation.current) {
      camera.updateMatrixWorld()
      clip.setFromProjectionMatrix(
        projection.multiplyMatrices(
          camera.projectionMatrix,
          camera.matrixWorldInverse,
        ),
      )
      for (const tile of vegetation.current.children) {
        if (tile instanceof InstancedMesh && tile.boundingBox)
          tile.visible = clip.intersectsBox(tile.boundingBox)
      }
    }
    const next =
      camera.zoom > (previous.current === 2 ? 8 : 10)
        ? 2
        : camera.zoom > (previous.current > 0 ? 3.8 : 4.5)
          ? 1
          : 0
    if (next !== previous.current) {
      set(next)
      previous.current = next
    }
  })
  const { canvas, span, left, top, annotated } = useSurface(
    state.ground,
    display.raw,
    display.elevation,
  )
  const texture = useGroundTexture(state.ground, canvas, annotated)
  const visible = display.compare,
    solo = display.solo,
    layer = display.layer
  const shown = useMemo(
    () => targets(items, { compare: visible, solo, layer }),
    [items, visible, solo, layer],
  )
  const batches = useMemo(
    () => compose(shown, level, origin),
    [shown, level, origin],
  )
  const point = ([x, y]: XY, z: number): [number, number, number] => [
    x - origin[0],
    z,
    origin[1] - y,
  ]
  function pick(front: Item | undefined, ev: ThreeEvent<MouseEvent>) {
    if (ev.delta >= 5) return
    // Use the real sorted event ray. Once a building or an edit handle
    // intervenes, no ground behind it can enter the candidates.
    let xy: XY | undefined
    for (const hit of ev.intersections) {
      if (hit.object.name === 'site-plan') {
        let pt = hit.point
        if (state.near) {
          const near = ev.ray.direction.y
          if (near < -1e-6) {
            const t = (-0.008 - ev.ray.origin.y) / near
            const tile = state.tile?.(display.raw)
            const w = ev.ray.at(t, pt.clone())
            const x = w.x + origin[0],
              y = origin[1] - w.z
            if (
              tile &&
              t >= 0 &&
              x >= tile.left &&
              x <= tile.left + tile.span &&
              y <= tile.top &&
              y >= tile.top - tile.span
            )
              pt = w
          }
        }
        xy = [pt.x + origin[0], origin[1] - pt.z]
        break
      }
      const name = hit.eventObject.name
      if (!name.startsWith('landscape-') && !name.startsWith('site-mark/'))
        break
    }
    const density =
      ev.camera.zoom * Math.max(0.02, Math.abs(ev.ray.direction.y))
    // Only test plan ink after establishing a clear ray to the site.
    // Its displacement from the ground is visible on inclined views.
    let drawing: XY | undefined
    let datum: XY | undefined
    if (xy && ev.ray.direction.y < -1e-6) {
      const intercept = ev.ray.at(
        -ev.ray.origin.y / ev.ray.direction.y,
        ev.ray.origin.clone(),
      )
      datum = [intercept.x + origin[0], origin[1] - intercept.z]
      const distance = (drawingY - ev.ray.origin.y) / ev.ray.direction.y
      if (distance >= 0) {
        const ink = ev.ray.at(distance, ev.ray.origin.clone())
        drawing = [ink.x + origin[0], origin[1] - ink.z]
      }
    }
    if (
      pointAt({
        view: 'model',
        cursor: canvasPoint(ev, canvasElement.getBoundingClientRect()),
        ground: xy,
        datum,
        drawing,
        pixelsPerMetre: density,
        front,
      })
    ) {
      ev.stopPropagation()
    }
  }
  return (
    <group name="site-study" userData={{ detail }}>
      <TreeMoveModel point={point} />
      {!detail && <DistantTrees items={shown} origin={origin} pick={pick} />}
      {state.near && <Tile state={state} origin={origin} />}
      <mesh
        name="site-plan"
        rotation-x={-Math.PI / 2}
        position={point([left + span / 2, top - span / 2], -0.018)}
        onClick={(ev) => pick(undefined, ev)}
      >
        <planeGeometry args={[span, span]} />
        <meshBasicMaterial
          map={texture}
          alphaTest={0.12}
          side={DoubleSide}
          {...groundDepth}
        />
      </mesh>
      <SurfaceModel state={state} items={shown} origin={origin} />
      <RouteModel
        items={shown}
        display={display}
        origin={origin}
        compare={state.proposalVisible ? active : undefined}
      />
      <AnnexModel items={shown} origin={origin} />
      <StreetModel state={state} items={shown} origin={origin} />
      <EquipmentModel
        state={state}
        items={shown}
        origin={origin}
        detail={detail}
      />
      <group ref={vegetation}>
        {Array.from(batches, ([name, g]) => (
          <Batch key={name} {...g} detail={detail} pick={pick} />
        ))}
      </group>
      {display.compare &&
        active?.diff?.leaders.map((l) => (
          <Leader key={l.path} points={l.points.map((p) => point(p, 0.1))} />
        ))}
      <InkModel state={state} origin={origin} />
      {state.overlay && <InkModel state={state} origin={origin} paired />}
      {shown
        .filter((i) => i === active || (i.diff && display.compare))
        .map((i) => {
          const right = i.side === 'right',
            chosen = active === i,
            pointerY = markerBase(i) + 0.72
          // The measured ink may be much smaller than a tree marker. Keep a
          // depth-tested screen-space ring with a hollow centre at every zoom.
          if (i.annex || i.equipment || i.street || i.route)
            return (
              <group
                key={i.id}
                name={'site-mark/' + i.id}
                position={point(i.xy, 0)}
              >
                <DistanceRing height={0.044} color="#005dcd" compact />
              </group>
            )
          return (
            <group
              key={i.id}
              name={'site-mark/' + i.id}
              position={point(i.xy, 0)}
              onClick={(ev) => {
                if (ev.delta < 5) {
                  ev.stopPropagation()
                  pick(i, ev)
                }
              }}
            >
              <mesh
                raycast={() => {}}
                rotation-x={-Math.PI / 2}
                position-y={0.13}
              >
                <ringGeometry args={[0.64, 0.75, 36]} />
                <meshBasicMaterial
                  color={right ? '#ec5519' : '#005dcd'}
                  side={DoubleSide}
                />
              </mesh>
              {right && (
                <>
                  <mesh position-y={1.1}>
                    <cylinderGeometry args={[0.035, 0.035, 2.2, 6]} />
                    <meshBasicMaterial color="#cb5216" />
                  </mesh>
                  <mesh position-y={2.3}>
                    <octahedronGeometry args={[0.4]} />
                    <meshBasicMaterial color="#fe651f" />
                  </mesh>
                </>
              )}
              {chosen && (
                <mesh
                  position-y={pointerY}
                  rotation-x={Math.PI}
                  raycast={() => {}}
                >
                  <coneGeometry args={[pointerRadius, 0.63, 6]} />
                  <meshBasicMaterial color={right ? '#ff7519' : '#0363b3'} />
                </mesh>
              )}
              {chosen && (
                <DistanceRing
                  height={pointerY}
                  color={right ? '#b74308' : '#0053ac'}
                />
              )}
            </group>
          )
        })}
    </group>
  )
}
