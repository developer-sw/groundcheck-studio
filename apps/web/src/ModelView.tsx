import {
  Component,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PropsWithChildren,
} from 'react'
import { Canvas, useFrame, useThree } from '@react-three/fiber'
import {
  Box3,
  DoubleSide,
  Group as ThreeGroup,
  OrthographicCamera,
  Path,
  Shape,
  Vector3,
} from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { ImportedMesh, useImportedMeshes } from './ImportedMesh'
import {
  fromThree,
  kinds,
  numberProperty,
  siteBounds,
  viewportBounds,
  toThree,
  useUI,
  vertices,
  type Entity,
  type XY,
  type XYZ,
} from './model'

type Bounds = ReturnType<typeof siteBounds>
function CameraRig({
  bounds,
  reset,
  bottom,
  top,
}: {
  bounds: Bounds
  reset: number
  bottom: number
  top: number
}) {
  const { camera, gl, size, invalidate } = useThree()
  const { cx, cy, width, height } = bounds
  useLayoutEffect(() => {
    if (!(camera instanceof OrthographicCamera) || size.width < 2) return
    const controls = new OrbitControls(camera, gl.domElement)
    controls.target.set(cx, bottom, -cy)
    camera.position
      .copy(controls.target)
      .add(
        new Vector3(0.64, 0.93, 1).multiplyScalar(
          Math.max(width, height, top - bottom) * 1.5,
        ),
      )
    camera.lookAt(controls.target)
    camera.updateMatrixWorld()
    // Fit the four site corners plus headroom for the building roof.
    const projected = new Box3()
    for (const x of [-width / 2, width / 2])
      for (const y of [-height / 2, height / 2])
        for (const z of [bottom, top]) {
          projected.expandByPoint(
            camera.worldToLocal(new Vector3(cx + x, z, -cy - y)),
          )
        }
    const span = projected.getSize(new Vector3())
    camera.zoom = Math.max(
      0.01,
      Math.min((size.width - 42) / span.x, (size.height - 46) / span.y),
    )
    camera.far = Math.max(4000, 6 * Math.max(width, height, top - bottom))
    camera.updateProjectionMatrix()
    controls.minZoom = camera.zoom * 0.35
    controls.maxZoom = camera.zoom * 8
    controls.maxPolarAngle = Math.PI * 0.48
    const redraw = () => invalidate()
    controls.addEventListener('change', redraw)
    controls.update()
    invalidate()
    return () => {
      controls.removeEventListener('change', redraw)
      controls.dispose()
    }
  }, [
    camera,
    gl,
    size.width,
    size.height,
    invalidate,
    cx,
    cy,
    width,
    height,
    reset,
    bottom,
    top,
  ])
  return null
}

function footprint(rings: XY[][]) {
  const shape = new Shape()
  rings.forEach((ring, i) => {
    const outline = i ? new Path() : shape
    ring.forEach(([x, y], j) =>
      j ? outline.lineTo(x, y) : outline.moveTo(x, y),
    )
    outline.closePath()
    if (i) shape.holes.push(outline)
  })
  return shape
}

function PointMarker({ position, active }: { position: XYZ; active: boolean }) {
  const marker = useRef<ThreeGroup>(null)
  useFrame(({ camera }) => {
    if (!marker.current || !(camera instanceof OrthographicCamera)) return
    marker.current.quaternion.copy(camera.quaternion)
    // This is a screen symbol, so zoom must not imply a measured object size.
    marker.current.scale.setScalar(1 / camera.zoom)
  })
  const ink = active ? '#dcb4ff' : '#c3bace'
  return (
    <group ref={marker} position={position}>
      <mesh rotation={[0, 0, Math.PI / 4]} renderOrder={1}>
        <planeGeometry args={[14, 14]} />
        <meshBasicMaterial color={ink} depthTest={false} depthWrite={false} />
      </mesh>
      <mesh rotation={[0, 0, Math.PI / 4]} renderOrder={2}>
        <planeGeometry args={[active ? 10 : 11.5, active ? 10 : 11.5]} />
        <meshBasicMaterial
          color="#4d4659"
          depthTest={false}
          depthWrite={false}
        />
      </mesh>
      <mesh renderOrder={3}>
        <planeGeometry args={[9, 1.5]} />
        <meshBasicMaterial color={ink} depthTest={false} depthWrite={false} />
      </mesh>
      <mesh renderOrder={3}>
        <planeGeometry args={[1.5, 9]} />
        <meshBasicMaterial color={ink} depthTest={false} depthWrite={false} />
      </mesh>
    </group>
  )
}

function Solid({
  e,
  color,
  active,
}: {
  e: Entity
  color: string
  active: boolean
}) {
  const g = e.geometry
  const shape = useMemo(
    () => (g.type === 'polygon' ? footprint(g.rings) : null),
    [g],
  )
  const base = e.vertical.z_min_m ?? 0
  if (g.type === 'point') {
    if (e.kind !== 'tree' && e.kind !== 'facility')
      return (
        <PointMarker
          position={toThree([...g.coordinates, base])}
          active={active}
        />
      )
    const radius = numberProperty(e, 'canopy_radius_m', 1.4)
    const height = Math.max(
      0.5,
      (e.vertical.z_max_m ?? base + radius * 2) - base,
    )
    return (
      <group
        position={toThree([...g.coordinates, base])}
        rotation={[
          0,
          (numberProperty(e, 'rotation_deg', 0) * Math.PI) / 180,
          0,
        ]}
      >
        {e.kind === 'facility' ? (
          <mesh position={[0, height / 2, 0]}>
            <boxGeometry args={[2 * radius, height, radius]} />
            <meshStandardMaterial color={color} />
          </mesh>
        ) : (
          <>
            <mesh position={[0, height * 0.27, 0]}>
              <cylinderGeometry
                args={[radius * 0.09, radius * 0.13, height * 0.54, 7]}
              />
              <meshStandardMaterial color="#8e714e" />
            </mesh>
            <mesh
              position={[0, height * 0.64, 0]}
              scale={[radius, height * 0.36, radius]}
              rotation={[0.22, 0.6, 0.1]}
            >
              <icosahedronGeometry args={[1, 1]} />
              <meshStandardMaterial color={color} flatShading />
            </mesh>
          </>
        )}
      </group>
    )
  }
  if (g.type === 'polyline') {
    const width = numberProperty(
      e,
      'width_m',
      numberProperty(e, 'diameter_m', 0.6),
    )
    return (
      <group>
        {g.coordinates.slice(1).map(([x2, y2], i) => {
          const [x1, y1] = g.coordinates[i]
          const length = Math.hypot(x2 - x1, y2 - y1)
          return (
            <mesh
              key={i}
              position={toThree([(x1 + x2) / 2, (y1 + y2) / 2, base + 0.24])}
              rotation={[0, Math.atan2(y2 - y1, x2 - x1), 0]}
            >
              <boxGeometry args={[length, 0.22, Math.max(width, 0.45)]} />
              <meshStandardMaterial color={color} />
            </mesh>
          )
        })}
      </group>
    )
  }
  if (!shape) return null
  const site = e.kind === 'site_boundary'
  const depth = site ? 2.2 : Math.max(0.15, (e.vertical.z_max_m ?? base) - base)
  return (
    <mesh
      rotation={[-Math.PI / 2, 0, 0]}
      position={[0, site ? base - depth : base + 0.015, 0]}
    >
      <extrudeGeometry args={[shape, { depth, bevelEnabled: false }]} />
      <meshStandardMaterial color={color} side={DoubleSide} flatShading />
    </mesh>
  )
}

function captionPoint(e: Entity): XYZ {
  const points = vertices(e)
  const [x, y] = points[0]
  const low = e.vertical.z_min_m ?? 0
  if (e.geometry.type === 'point' && e.kind !== 'tree' && e.kind !== 'facility')
    return toThree([x, y, low])
  if (e.geometry.type === 'point')
    return toThree([
      x,
      y,
      low +
        ((e.vertical.z_max_m ??
          low + numberProperty(e, 'canopy_radius_m', 1.4) * 2) -
          low) *
          0.64,
    ])
  if (e.geometry.type === 'polyline')
    return toThree([(x + points[1][0]) / 2, (y + points[1][1]) / 2, low + 0.25])
  const box = siteBounds([e])
  return toThree([box.cx, box.cy, e.vertical.z_max_m ?? low])
}
function CursorCaption({
  e,
  label,
  elevation,
}: {
  e: Entity
  label: React.RefObject<HTMLSpanElement | null>
  elevation?: number
}) {
  const { invalidate } = useThree()
  useEffect(() => {
    invalidate()
  }, [e, elevation, invalidate])
  useFrame(({ camera, size }) => {
    if (!label.current) return
    const world = captionPoint(e)
    if (elevation !== undefined) world[1] = elevation
    const p = new Vector3(...world).project(camera)
    const x = ((p.x + 1) * size.width) / 2,
      y = ((1 - p.y) * size.height) / 2
    const el = label.current
    el.style.left = x + 'px'
    el.style.top = y + 'px'
    el.dataset.screenX = String(x)
    el.dataset.screenY = String(y)
    el.dataset.anchorXyz = fromThree(world).join(',')
    el.hidden = p.z < -1 || p.z > 1
  })
  return null
}

class ModelBoundary extends Component<PropsWithChildren, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    return this.state.failed ? (
      <p className="webgl-fail">
        3D 뷰를 열 수 없습니다. 브라우저의 WebGL 2 설정을 확인하세요.
      </p>
    ) : (
      this.props.children
    )
  }
}

export function Model({
  revisionId,
  entities,
  projectId,
}: {
  revisionId: string
  entities: Entity[]
  projectId: string
}) {
  const { selected, select } = useUI()
  const bounds = viewportBounds(entities)
  const [reset, setReset] = useState(0)
  const e = entities.find((obj) => obj.entity_id === selected)
  const meshes = useImportedMeshes(projectId, entities)
  let bottom = 0,
    top = bounds.height * 0.28
  for (const data of meshes.byEntity.values()) {
    bottom = Math.min(bottom, data.bottom)
    top = Math.max(top, data.top)
  }
  const label = useRef<HTMLSpanElement>(null)
  return (
    <section className="view-card">
      <div className="view-head">
        <h2>
          <span className="view-tag dark">3D</span>입체 모델
        </h2>
        <button className="text-tool" onClick={() => setReset((n) => n + 1)}>
          시점 초기화
        </button>
      </div>
      <div
        className="model viewport"
        data-testid="model"
        data-scene-revision-id={revisionId}
        data-selected={selected ?? ''}
        data-imported-mesh-count={meshes.byEntity.size}
      >
        <ModelBoundary>
          <Canvas
            orthographic
            frameloop="demand"
            dpr={[1, 2]}
            gl={{ antialias: true }}
            camera={{ position: [130, 130, 140], near: 0.1, far: 4000 }}
            fallback={
              <p className="webgl-fail">
                3D 뷰를 사용하려면 WebGL 2가 필요합니다.
              </p>
            }
          >
            <color attach="background" args={['#263d35']} />
            <hemisphereLight args={['#fbfff4', '#b9ab93', 2.35]} />
            <directionalLight position={[-60, 100, 70]} intensity={2.7} />
            <gridHelper
              args={[600, 60, '#496558', '#355045']}
              position={[bounds.cx, -2.25, -bounds.cy]}
            />
            {entities.map((item) => {
              const mesh = meshes.byEntity.get(item.entity_id)
              const color =
                item.entity_id === selected ? '#99de64' : kinds[item.kind][1]
              return (
                <group
                  key={item.entity_id}
                  onClick={(event) => {
                    event.stopPropagation()
                    if (event.delta < 5) select(item.entity_id)
                  }}
                >
                  {mesh ? (
                    <ImportedMesh data={mesh} color={color} />
                  ) : (
                    <Solid
                      e={item}
                      color={color}
                      active={item.entity_id === selected}
                    />
                  )}
                </group>
              )
            })}
            <CameraRig
              bounds={bounds}
              reset={reset}
              bottom={bottom}
              top={top}
            />
            {e && (
              <CursorCaption
                e={e}
                label={label}
                elevation={meshes.byEntity.get(e.entity_id)?.top}
              />
            )}
          </Canvas>
        </ModelBoundary>
        {e && (
          <span ref={label} className="map-caption">
            {e.label}
          </span>
        )}
        <span className="axis-legend" aria-label="모델 좌표계">
          XYZ <b>·</b> Z-UP
        </span>
      </div>
      <footer className="view-foot">
        {e?.geometry.type === 'point' &&
          e.kind !== 'tree' &&
          e.kind !== 'facility' &&
          e.vertical.z_min_m === null && (
            <span>참조점 높이 미확인 · 화면 기준면에 표시 · </span>
          )}
        {meshes.failed > 0 && (
          <span role="alert">
            IFC 메시 {meshes.failed}개를 불러오지 못해 평면 형상을
            표시합니다.{' '}
          </span>
        )}
        {meshes.waiting > 0 && (
          <span role="status">IFC 메시 불러오는 중 · </span>
        )}
        {meshes.byEntity.size > 0 && (
          <span>IFC 표시 메시 {meshes.byEntity.size}개 · </span>
        )}
        드래그로 회전 · 우클릭 드래그로 이동 · 휠로 확대
      </footer>
    </section>
  )
}
