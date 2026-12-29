import {
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from 'react'
import { Canvas, useFrame, useThree } from '@react-three/fiber'
import {
  Box3,
  Color,
  DoubleSide,
  Group,
  OrthographicCamera,
  Plane,
  Raycaster,
  Vector2,
  Vector3,
} from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js'
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js'
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js'
import { displayEntity, type XY, type XYZ } from './model'
import { ZoneBody } from './ZoneViews'
import { footprint, Solid, ModelBoundary } from './ModelView'
import { Facades } from './Facades'
import { useFacade } from './FacadeWorkspace'
import {
  candidates,
  color,
  distance,
  traces,
  type Frame,
  type Segment,
  type Selection,
  type Stroke,
  type Target,
  type Mode,
  type Support,
} from './buildingLines'

export type View = 'opposite' | 'side' | 'front' | 'top' | 'linked' | 'close'
export type Lens = { view: View; link?: Support; point?: XY }
type Props = {
  frame: Frame
  mode: Mode
  cut: number
  items: Segment[]
  visible: Stroke[]
  selected?: Target
  pick: Selection
  lens: Lens
  finish: boolean
  mark: boolean
}
const vertex = (origin: XY, [x, y]: XY, z: number): XYZ => [
  x - origin[0],
  z,
  origin[1] - y,
]

// Map the drawing axes to screen directions. Camera yaw must not silently
// turn drawing +Y into geographic north, or invert the label over a rear wall.
function Orientation({
  overlay,
}: {
  overlay: RefObject<SVGSVGElement | null>
}) {
  useFrame(({ camera }) => {
    const svg = overlay.current
    if (!svg) return
    camera.updateMatrixWorld()
    const m = camera.matrixWorld.elements
    const directions = [
      [m[0], -m[4]],
      [-m[2], m[6]],
      [m[1], -m[5]],
    ]
    directions.forEach(([x, y], i) => {
      const mark = svg.children[i]
      const line = mark.children[0],
        label = mark.children[1]
      mark.setAttribute(
        'visibility',
        Math.hypot(x, y) < 0.28 ? 'hidden' : 'visible',
      )
      line.setAttribute('x2', String(23 * x))
      line.setAttribute('y2', String(23 * y))
      label.setAttribute('x', String(33 * x))
      label.setAttribute('y', String(33 * y))
    })
  })
  return null
}

function Camera({
  frame,
  mode,
  cut,
  lens,
}: {
  frame: Frame
  mode: Mode
  cut: number
  lens: Lens
}) {
  const { gl, camera, size, invalidate } = useThree()
  const plane = mode === 'plane'
  const section = mode === 'section'
  const extent = section ? cut : plane ? 0 : frame.height
  const latest = useRef(extent)
  latest.current = extent
  useLayoutEffect(() => {
    if (
      !(camera instanceof OrthographicCamera) ||
      size.width < 2 ||
      size.height < 2
    )
      return
    const { center, width, depth, origin, base, direction } = frame
    const controls = new OrbitControls(camera, gl.domElement)
    const height = latest.current
    const info = lens.link
    const focus = lens.view === 'close' && lens.point
    const middle = focus || center
    const h = focus ? Math.min(height / 2, 4) : height / 2
    const target = controls.target.set(...vertex(origin, middle, base + h))
    const [u, v] = direction ?? [0, -1]
    const [nx, ny] =
      lens.view === 'front'
        ? [u, v]
        : lens.view === 'side'
          ? [-v, u]
          : lens.view === 'opposite'
            ? [-u, -v]
            : (info?.normal ?? [-u, -v])
    const tilt = plane || section ? 0.055 : focus ? 0.45 : 0.29
    const vector =
      lens.view === 'top'
        ? new Vector3(0, 1, 1e-6)
        : new Vector3(
            nx - tilt * ny,
            plane || section ? 1.96 : focus ? 0.64 : 0.38,
            -ny - tilt * nx,
          )
    const extent = Math.max(width, depth, frame.height, 2)
    camera.position
      .copy(target)
      .addScaledVector(vector.normalize(), extent * 2.4)
    camera.near = 0.01
    camera.far = Math.max(4000, extent * 10)
    camera.lookAt(target)
    camera.updateMatrixWorld()
    const bounds = new Box3()
    const dx = focus ? Math.max(4, info?.length_m ?? 5) : width / 2
    const dy = focus ? dx : depth / 2
    const dz = focus ? Math.min(height / 2, 5) : height / 2
    for (const x of [-dx, dx])
      for (const y of [-dy, dy])
        for (const z of [-dz, dz])
          bounds.expandByPoint(
            camera.worldToLocal(target.clone().add(new Vector3(x, z, -y))),
          )
    const span = bounds.getSize(new Vector3())
    camera.zoom = Math.max(
      0.00001,
      Math.min(
        (size.width - 58) / Math.max(0.1, span.x),
        (size.height - 80) / Math.max(0.1, span.y),
      ),
    )
    controls.minZoom = camera.zoom * 0.12
    controls.maxZoom = camera.zoom * 60
    controls.maxPolarAngle = Math.PI * 0.5
    camera.updateProjectionMatrix()
    const draw = () => invalidate()
    controls.addEventListener('change', draw)
    controls.update()
    invalidate()
    return () => {
      controls.removeEventListener('change', draw)
      controls.dispose()
    }
  }, [
    frame,
    lens,
    plane,
    section,
    camera,
    gl,
    size.width,
    size.height,
    invalidate,
  ])
  return null
}

// Raycast the actual approved wall first. Plan traces are picked by screen
// distance only when the shell is hidden or there is no intervening wall.
function Picker({
  frame,
  mode,
  cut,
  items,
  visible,
  pick,
  body,
}: Pick<Props, 'frame' | 'mode' | 'cut' | 'items' | 'visible' | 'pick'> & {
  body: RefObject<Group | null>
}) {
  const { camera, gl } = useThree()
  useLayoutEffect(() => {
    const canvas = gl.domElement
    const cast = new Raycaster()
    let down: XY | null = null
    function start(e: PointerEvent) {
      down = e.button === 0 ? [e.clientX, e.clientY] : null
    }
    function move(e: PointerEvent) {
      if (down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) >= 5)
        down = null
    }
    function end(e: PointerEvent) {
      if (!down || !(camera instanceof OrthographicCamera)) return
      down = null
      const rect = canvas.getBoundingClientRect()
      const pixel: XY = [e.clientX - rect.left, e.clientY - rect.top]
      const project = (p: XY): XY => {
        const q = new Vector3(...vertex(frame.origin, p, frame.base)).project(
          camera,
        )
        return [(1 + q.x) * 0.5 * rect.width, (1 - q.y) * 0.5 * rect.height]
      }
      cast.setFromCamera(
        new Vector2(
          (2 * pixel[0]) / rect.width - 1,
          1 - (2 * pixel[1]) / rect.height,
        ),
        camera,
      )
      const hit =
        mode !== 'plane' &&
        body.current &&
        cast
          .intersectObject(body.current, true)
          .find(
            (h) => mode !== 'section' || h.point.y <= frame.base + cut + 1e-6,
          )
      if (hit) {
        const { x, y, z } = hit.point
        if (
          !hit.face ||
          Math.abs(
            hit.face.normal.clone().transformDirection(hit.object.matrixWorld)
              .y,
          ) > 0.01
        ) {
          pick([], true)
          return
        }
        const point: XY = [x + frame.origin[0], frame.origin[1] - z]
        const hits: Target[] = []
        for (const path of visible)
          for (const link of path.supports) {
            if (y < link.base_m - 1e-5 || y > link.top_m + 1e-5) continue
            if (distance(point, link.wall[0], link.wall[1]) > 1e-4) continue
            if (
              link.normal[0] * cast.ray.direction.x -
                link.normal[1] * cast.ray.direction.z >=
              0
            )
              continue
            hits.push({ path, edge: link.edge, link })
          }
        pick(
          hits.sort(
            (a, b) =>
              Number(a.path.role === 'interior') -
              Number(b.path.role === 'interior'),
          ),
          true,
        )
      } else pick(candidates(items, pixel, project), true)
    }
    canvas.addEventListener('pointerdown', start)
    canvas.addEventListener('pointermove', move)
    canvas.addEventListener('pointerup', end)
    return () => {
      canvas.removeEventListener('pointerdown', start)
      canvas.removeEventListener('pointermove', move)
      canvas.removeEventListener('pointerup', end)
    }
  }, [camera, gl, frame, mode, cut, items, visible, pick, body])
  return null
}

function Ink({
  frame,
  items,
  selected,
  width,
  plane,
}: {
  frame: Frame
  items: Segment[]
  selected?: Target
  width: number
  plane: boolean
}) {
  const lines = useMemo(() => {
    const outline = selected
      ? items.filter((s) => s.path === selected.path)
      : traces(items)
    if (!outline.length) return null
    const points: number[] = [],
      colors: number[] = []
    for (const { a, b, path, edge } of outline) {
      const ink = new Color(
        selected
          ? edge === selected.edge
            ? '#a8240a'
            : color.focus
          : color[path.role],
      )
      for (const p of [a, b]) {
        points.push(...vertex(frame.origin, p, frame.base))
        colors.push(...ink.toArray())
      }
    }
    const geo = new LineSegmentsGeometry()
    geo.setPositions(points)
    geo.setColors(colors)
    const material = new LineMaterial({
      linewidth: width,
      vertexColors: true,
      depthWrite: false,
      depthTest: !plane,
      toneMapped: false,
    })
    const batch = new LineSegments2(geo, material)
    batch.name = selected ? 'active-cad-line' : 'cad-plan-lines'
    batch.userData = {
      entity_id: frame.entity.entity_id,
      path_id: selected?.path.id,
    }
    batch.renderOrder = selected ? 6 : 5
    return batch
  }, [frame, items, selected, width, plane])
  useLayoutEffect(
    () => () => {
      lines?.geometry.dispose()
      lines?.material.dispose()
    },
    [lines],
  )
  return lines ? <primitive object={lines} /> : null
}

function Projection({
  frame,
  part,
  focused,
}: {
  frame: Frame
  part: Support
  focused: boolean
}) {
  const points = useMemo(() => {
    const v = (i: number, z: number) => vertex(frame.origin, part.wall[i], z)
    const a = v(0, part.base_m),
      b = v(1, part.base_m),
      c = v(1, part.top_m),
      d = v(0, part.top_m)
    return new Float32Array([...a, ...b, ...c, ...a, ...c, ...d])
  }, [frame, part])
  return (
    <mesh name="wall-support" userData={part} renderOrder={focused ? 4 : 3}>
      <bufferGeometry>
        <bufferAttribute attach="attributes-position" args={[points, 3]} />
      </bufferGeometry>
      <meshBasicMaterial
        color={focused ? '#fa6a22' : '#ffbb56'}
        side={DoubleSide}
        transparent
        opacity={focused ? 0.87 : 0.55}
        depthWrite={false}
        toneMapped={false}
        polygonOffset
        polygonOffsetFactor={-1}
        polygonOffsetUnits={-4}
      />
    </mesh>
  )
}

function Caps({ frame, cut }: { frame: Frame; cut: number }) {
  const caps = useMemo(
    () =>
      (
        frame.zones ?? [
          { rings: frame.rings, floors: 1, floor_height_m: frame.height },
        ]
      ).map((z) => ({
        shape: footprint(
          z.rings.map((ring) =>
            ring.map(
              ([x, y]): XY => [x - frame.origin[0], y - frame.origin[1]],
            ),
          ),
        ),
        top: z.floors * z.floor_height_m,
      })),
    [frame],
  )
  return (
    <>
      {caps.map(
        ({ shape, top }, i) =>
          cut < top && (
            <mesh
              key={i}
              name="temporary-cut"
              rotation={[-Math.PI / 2, 0, 0]}
              position={[0, frame.base + cut, 0]}
            >
              <shapeGeometry args={[shape]} />
              <meshBasicMaterial
                color={i % 2 ? '#a4c8c0' : '#88b4b2'}
                side={DoubleSide}
              />
            </mesh>
          ),
      )}
    </>
  )
}

function StageModel(props: Props) {
  const { frame, mode, cut, items, selected, lens, finish, mark } = props
  const { entity, origin, base } = frame
  const facade = useFacade()
  const body = useRef<Group>(null)
  const local = useMemo(() => displayEntity(entity, origin), [entity, origin])
  const clipping = useMemo(
    () =>
      mode === 'section'
        ? [new Plane(new Vector3(0, -1, 0), base + cut)]
        : undefined,
    [mode, base, cut],
  )
  const plane = mode === 'plane'
  const span = Math.max(frame.width, frame.depth, 1)
  const spacing = 10 ** Math.floor(Math.log10(span / 4))
  const grid = Math.min(300, Math.ceil((span * 3) / spacing) * 2)
  const shadows = useMemo(
    () =>
      frame.rings.map((r) =>
        r.map(([x, y]): XY => [x - origin[0], y - origin[1]]),
      ),
    [frame, origin],
  )
  return (
    <>
      <hemisphereLight intensity={1.75} color="#fffef7" groundColor="#e1e8e7" />
      <directionalLight position={[4, 8, 6]} intensity={1.42} />
      <directionalLight position={[-6, 4, -3]} intensity={0.7} />
      <gridHelper
        args={[spacing * grid, grid, '#b6c8c5', '#cedbd9']}
        position={[0, base - 0.15, 0]}
      />
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, base - 0.13, 0]}>
        <shapeGeometry args={[footprint(shadows)]} />
        <meshBasicMaterial
          color="#6d9698"
          transparent
          opacity={plane ? 0.085 : 0.18}
          depthWrite={false}
        />
      </mesh>
      {!plane && (
        <group
          ref={body}
          name="adopted-shell"
          userData={{ entity_id: entity.entity_id }}
        >
          {entity.height_zones ? (
            <ZoneBody
              entity={entity}
              origin={origin}
              inspection
              clip={clipping}
            />
          ) : (
            <Solid e={local} color="#d6ddd9" active={false} clip={clipping} />
          )}
          {mode === 'section' && <Caps frame={frame} cut={cut} />}
        </group>
      )}
      {finish && mode === 'shell' && facade?.active && (
        <Facades
          origin={origin}
          solo={entity.entity_id}
          // Only the first visible approved surface can own a line selection.
          // Decorative instancing could otherwise pick windows through the shell.
          passive
          inspection={{ ...facade, current: undefined }}
        />
      )}
      {mark &&
        mode === 'shell' &&
        selected?.path.supports.map((part, i) => (
          <Projection
            key={i}
            frame={frame}
            part={part}
            focused={selected.link === part}
          />
        ))}
      <Ink frame={frame} items={items} width={1.6} plane={plane} />
      {selected && (
        <Ink
          frame={frame}
          items={items}
          width={3.5}
          selected={selected}
          plane={plane}
        />
      )}
      <Camera frame={frame} mode={mode} cut={cut} lens={lens} />
      <Picker {...props} body={body} />
    </>
  )
}

export function BuildingLineModel(props: Props) {
  const { frame, selected, mode } = props
  const [lost, setLost] = useState(false)
  const overlay = useRef<SVGSVGElement>(null)
  return (
    <div
      className="bl-model"
      data-testid="line-model"
      data-mode={mode}
      data-selected={selected?.path.id}
      data-origin-x={frame.origin[0]}
      data-origin-y={frame.origin[1]}
    >
      <ModelBoundary>
        <Canvas
          orthographic
          frameloop="demand"
          dpr={[1, 2]}
          camera={{ position: [120, 150, 200], near: 0.01, far: 4000 }}
          gl={{ antialias: true, alpha: true }}
          onCreated={({ gl }) => {
            gl.localClippingEnabled = true
            gl.domElement.addEventListener('webglcontextlost', () =>
              setLost(true),
            )
            gl.domElement.addEventListener('webglcontextrestored', () =>
              setLost(false),
            )
          }}
          fallback={<p role="alert">3D 원선 검토에 WebGL 2가 필요합니다.</p>}
        >
          <StageModel {...props} />
          <Orientation overlay={overlay} />
        </Canvas>
      </ModelBoundary>
      <svg
        ref={overlay}
        viewBox="-44 -44 88 88"
        className="bl-orientation"
        aria-label="회전된 도면 좌표축"
      >
        {['+X', '+Y', '+Z'].map((label, i) => (
          <g key={label} fill={['#993526', '#116253', '#2b4c9e'][i]}>
            <line
              stroke={['#993526', '#116253', '#2b4c9e'][i]}
              strokeWidth={1.8}
              strokeLinecap="round"
            />
            <text
              fontSize={11}
              fontWeight={700}
              textAnchor="middle"
              dominantBaseline="central"
            >
              {label}
            </text>
          </g>
        ))}
        <circle r={2.5} fill="#334a49" />
      </svg>
      {lost && <p role="alert">3D 연결이 끊어졌습니다. 복구 중입니다.</p>}
    </div>
  )
}
