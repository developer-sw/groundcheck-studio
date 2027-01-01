import { useLandscape, type ViewLenses } from './siteModel'
import { Landscape3D } from './SiteModelView'
import { drawingY } from './siteEquipment'
import { orbitGesture } from './orbitGesture'
import { plantingEye } from './siteSight'
import { SunModel } from './SunLayers'
import { useSun, useSunCamera } from './sunContext'
import { Facades, ContactShadows } from './Facades'
import { useCampus } from './campusEvidence'
import { CampusModel } from './CampusModel'
import { useWall } from './wallStudy'
import { WallModel } from './WallModel'
import { useFacade, type FacadeSegment } from './FacadeWorkspace'
import { ZoneBody } from './ZoneViews'
import {
  AlternativeModelOverlay,
  type AlternativeDiff,
} from './AlternativeOverlay'
import {
  Component,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PropsWithChildren,
} from 'react'
import { Canvas, events, useFrame, useThree } from '@react-three/fiber'
import {
  Box3,
  DoubleSide,
  Group as ThreeGroup,
  Matrix4,
  OrthographicCamera,
  Plane,
  Path,
  Shape,
  Vector3,
} from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { CadInstances3D, ReferenceLines3D } from './CadInstances3D'
import { ModelCadBackground } from './CadBackground'
import { ImportedMesh, useImportedMeshes } from './ImportedMesh'
import {
  ModelHighlight,
  highlightedBounds,
  type Highlight,
} from './FindingHighlight'
import { ModelEnvironment } from './EnvironmentOverlay'
import { metres, resolveBuilding, stateLabel } from './buildingHeight'
import {
  displayEntity,
  fromThree,
  kinds,
  locationOnlyFacility,
  numberProperty,
  siteBounds,
  geometryBounds,
  objectName,
  usesCadOrigin,
  type CameraCommand,
  viewportBounds,
  toThree,
  useUI,
  vertices,
  type Entity,
  type XY,
  type XYZ,
} from './model'

type Bounds = ReturnType<typeof siteBounds>
const angles = {
  단지: [0.38, 2.4, 1],
  식재: plantingEye,
  광선: [-1, 0.78, -0.38],
  사선: [0.64, 0.93, 1],
  정면: [0, 0, 1],
  상부: [0, 1, 0.000001],
  단차: [1, 0.55, 0.3],
  반대편: [-1, 0.6, -0.3],
  북측: [0.3, 0.6, -1],
  측면: [1, 0, 0],
} as const
function displayTop(e: Entity) {
  const model = e.height_zones
  if (model)
    return (
      model.base_m +
      Math.max(...model.zones.map((z) => z.floors * z.floor_height_m))
    )
  const b = resolveBuilding(e)
  return (b.baseM ?? 0) + (b.heightM ?? 0)
}
type StudyView = {
  direction: XYZ
  close?: { center: XY; elevation: number; width: number }
}
function studyView(name: string, s: FacadeSegment): StudyView {
  const [x, y] = s.piece.normal
  const t = name === '외관 후면' ? -1 : 1
  const low = name === '저층 사선'
  const turn = name === '외관 사선' || name === '구간 사선' || low ? 0.58 : 0
  const direction: XYZ = [t * x - turn * y, turn * 0.56, -t * y - turn * x]
  if (!name.startsWith('구간') && !low) return { direction }
  const p = s.piece,
    [a, b] = p.wall
  return {
    direction,
    close: {
      center: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2],
      elevation:
        p.base_m +
        (low ? Math.min(2, p.floors / 2) : p.floors / 2) * p.floor_height_m,
      width: Math.max(4, p.end_m - p.start_m),
    },
  }
}
function CameraRig({
  lenses,
  bounds,
  study,
  angle,
  reset,
  bottom,
  top,
}: {
  lenses?: ViewLenses
  bounds: Bounds
  study?: StudyView
  angle: keyof typeof angles
  reset: number
  bottom: number
  top: number
}) {
  const { camera, gl, size, invalidate } = useThree()
  const { cx, cy, width, height } = bounds
  useLayoutEffect(() => {
    if (!(camera instanceof OrthographicCamera) || size.width < 2) return
    const controls = new OrbitControls(camera, gl.domElement)
    // Centring on the ground clips upper floors even when the zoom is correct.
    controls.target.set(cx, (bottom + top) / 2, -cy)
    camera.position
      .copy(controls.target)
      .add(
        new Vector3(...(study?.direction ?? angles[angle])).multiplyScalar(
          Math.max(width, height, top - bottom, 1) * 1.5,
        ),
      )
    camera.lookAt(controls.target)
    camera.updateMatrixWorld()
    // Fit all eight corners, including roofs and below-grade bases.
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
      1e-7,
      Math.min((size.width - 42) / span.x, (size.height - 76) / span.y),
    )
    camera.far = Math.max(4000, 6 * Math.max(width, height, top - bottom))
    camera.updateProjectionMatrix()
    controls.minZoom = camera.zoom * 0.35
    controls.maxZoom = camera.zoom * 8
    controls.maxPolarAngle = Math.PI * 0.5
    const redraw = () => {
      lenses?.moved?.()
      invalidate()
    }
    if (lenses)
      lenses.orbit = {
        read: () => ({
          position: camera.position.toArray(),
          target: controls.target.toArray(),
          zoom: camera.zoom,
        }),
        write: (pose) => {
          controls.target.fromArray(pose.target)
          camera.position.fromArray(pose.position)
          camera.zoom = pose.zoom
          controls.minZoom = Math.min(controls.minZoom, pose.zoom)
          controls.maxZoom = Math.max(controls.maxZoom, pose.zoom)
          camera.updateProjectionMatrix()
          controls.update()
          invalidate()
        },
      }
    lenses?.moved?.()
    controls.addEventListener('change', redraw)
    controls.update()
    invalidate()
    return () => {
      if (lenses) delete lenses.orbit
      controls.removeEventListener('change', redraw)
      controls.dispose()
    }
  }, [
    camera,
    gl,
    lenses,
    size.width,
    size.height,
    invalidate,
    angle,
    study,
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

export function footprint(rings: XY[][]) {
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

// Screen-space location pins draw above the solids. Give them the same
// priority when picking, retaining ray distance order among all other hits.
const modelEvents: typeof events = (store) => ({
  ...events(store),
  filter: (hits) => {
    const pin = hits.findIndex((hit) => hit.object.parent?.userData.locationPin)
    if (pin > 0) hits.unshift(...hits.splice(pin, 1))
    return hits
  },
})

function PointMarker({
  position,
  active,
  pin = false,
}: {
  position: XYZ
  active: boolean
  pin?: boolean
}) {
  const marker = useRef<ThreeGroup>(null)
  useFrame(({ camera }) => {
    if (!marker.current || !(camera instanceof OrthographicCamera)) return
    marker.current.quaternion.copy(camera.quaternion)
    // This is a screen symbol, so zoom must not imply a measured object size.
    marker.current.scale.setScalar(1 / camera.zoom)
  })
  if (pin) {
    const ink = active ? '#00573d' : '#734526'
    const accent = active ? '#aef2bd' : '#fff0d0'
    return (
      <group ref={marker} position={position} userData={{ locationPin: true }}>
        <mesh position={[0, -6, 0]} renderOrder={1}>
          <planeGeometry args={[2, 12]} />
          <meshBasicMaterial color={ink} depthTest={false} depthWrite={false} />
        </mesh>
        <mesh renderOrder={1}>
          <circleGeometry args={[2.25, 12]} />
          <meshBasicMaterial color={ink} depthTest={false} depthWrite={false} />
        </mesh>
        <mesh
          position={[0, -14, 0]}
          rotation={[0, 0, Math.PI / 4]}
          renderOrder={2}
        >
          <planeGeometry args={[12, 12]} />
          <meshBasicMaterial color={ink} depthTest={false} depthWrite={false} />
        </mesh>
        <mesh
          position={[0, -14, 0]}
          rotation={[0, 0, Math.PI / 4]}
          renderOrder={3}
        >
          <planeGeometry args={[8, 8]} />
          <meshBasicMaterial
            color={accent}
            depthTest={false}
            depthWrite={false}
          />
        </mesh>
        <mesh position={[0, -14, 0]} renderOrder={4}>
          <circleGeometry args={[2, 12]} />
          <meshBasicMaterial color={ink} depthTest={false} depthWrite={false} />
        </mesh>
      </group>
    )
  }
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

function designTreeHeight(e: Entity) {
  const p = e.properties.find((property) => property.key === 'height_m')
  return p &&
    p.unit === 'm' &&
    p.state !== 'unknown' &&
    typeof p.value === 'number' &&
    Number.isFinite(p.value) &&
    p.value > 0
    ? p.value
    : null
}

function pointDisplayHeight(e: Entity, radius: number) {
  const base = e.vertical.z_min_m ?? 0
  return Math.max(0.5, (e.vertical.z_max_m ?? base + radius * 2) - base)
}

function TreeSolid({
  radius,
  referenceHeight,
  designHeight,
  color,
}: {
  radius: number
  referenceHeight: number
  designHeight: number | null
  color: string
}) {
  const crown = useRef<ThreeGroup>(null)
  const { invalidate } = useThree()
  const height = designHeight ?? referenceHeight
  useLayoutEffect(() => {
    const group = crown.current
    if (!group) return
    group.scale.y = 1
    if (designHeight !== null) {
      // Measure the tilted crown before stretching along world-up. Scaling the
      // tilted mesh's own axis would also shift its horizontal silhouette.
      group.updateWorldMatrix(true, true)
      const box = new Box3().setFromObject(group, true)
      const span = box.max.y - box.min.y
      if (span > 0) group.scale.y = (designHeight * 0.72) / span
    }
    group.updateWorldMatrix(false, true)
    invalidate()
  }, [designHeight, referenceHeight, radius, invalidate])
  return (
    <>
      <mesh position={[0, height * 0.27, 0]}>
        <cylinderGeometry
          args={[radius * 0.09, radius * 0.13, height * 0.54, 7]}
        />
        <meshStandardMaterial color="#8e714e" />
      </mesh>
      <group position={[0, height * 0.64, 0]} ref={crown}>
        <mesh
          scale={[radius, referenceHeight * 0.36, radius]}
          rotation={[0.22, 0.6, 0.1]}
        >
          <icosahedronGeometry args={[1, 1]} />
          <meshStandardMaterial color={color} flatShading />
        </mesh>
      </group>
    </>
  )
}

export function Solid({
  clip,
  e,
  color,
  active,
}: {
  e: Entity
  color: string
  active: boolean
  clip?: import('three').Plane[]
}) {
  const g = e.geometry
  // Match the GLB vertex frame before the GPU rounds to Float32. The mesh
  // transform restores the first vertex in the common campus frame.
  const [ax, ay] =
    e.kind === 'building' && g.type === 'polygon' ? g.rings[0][0] : [0, 0]
  const shape = useMemo(
    () =>
      g.type === 'polygon'
        ? footprint(
            ax || ay
              ? g.rings.map((r) => r.map(([x, y]): XY => [x - ax, y - ay]))
              : g.rings,
          )
        : null,
    [g, ax, ay],
  )
  const base = e.vertical.z_min_m ?? 0
  if (g.type === 'point') {
    const pin = locationOnlyFacility(e)
    if (pin || (e.kind !== 'tree' && e.kind !== 'facility'))
      return (
        <PointMarker
          pin={pin}
          position={toThree([...g.coordinates, base])}
          active={active}
        />
      )
    const radius = numberProperty(e, 'canopy_radius_m', 1.4)
    const height = pointDisplayHeight(e, radius)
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
          <TreeSolid
            radius={radius}
            referenceHeight={height}
            designHeight={designTreeHeight(e)}
            color={color}
          />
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
  if (e.kind === 'building') {
    const building = resolveBuilding(e)
    const depth = building.heightM
    return (
      <mesh
        rotation={[-Math.PI / 2, 0, 0]}
        position={[ax, building.baseM ?? 0, -ay]}
      >
        {depth !== null && depth > 0 ? (
          <extrudeGeometry args={[shape, { depth, bevelEnabled: false }]} />
        ) : (
          <shapeGeometry args={[shape]} />
        )}
        <meshStandardMaterial
          color={color}
          side={DoubleSide}
          clippingPlanes={clip ?? null}
          flatShading
          // A slope-dependent depth offset pulls walls through shallow glazing
          // at oblique viewing angles. Keep only the constant base bias.
          polygonOffset
          polygonOffsetFactor={0}
          polygonOffsetUnits={-1}
        />
      </mesh>
    )
  }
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
  if (
    locationOnlyFacility(e) ||
    (e.geometry.type === 'point' && e.kind !== 'tree' && e.kind !== 'facility')
  )
    return toThree([x, y, low])
  if (e.kind === 'tree' && e.geometry.type === 'point')
    return toThree([
      x,
      y,
      low +
        0.64 *
          (designTreeHeight(e) ??
            pointDisplayHeight(e, numberProperty(e, 'canopy_radius_m', 1.4))),
    ])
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
  if (e.kind === 'building') {
    return toThree([box.cx, box.cy, displayTop(e)])
  }
  return toThree([box.cx, box.cy, e.vertical.z_max_m ?? low])
}
function CursorCaption({
  e,
  label,
  rendered,
  revisionId,
  elevation,
  origin,
}: {
  e: Entity
  label: React.RefObject<HTMLSpanElement | null>
  rendered: React.RefObject<ThreeGroup | null>
  revisionId: string
  origin: XY
  elevation?: number
}) {
  const { invalidate } = useThree()
  useEffect(() => {
    invalidate()
  }, [e, elevation, revisionId, invalidate])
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
    const canonical = fromThree(world)
    el.dataset.anchorXyz = [
      canonical[0] + origin[0],
      canonical[1] + origin[1],
      canonical[2],
    ].join(',')
    if ((e.kind === 'tree' || e.kind === 'building') && rendered.current) {
      // Include the final mesh transforms and actual geometry vertices. Bounds
      // are reported in the project's Z-up coordinates for the selected body.
      rendered.current.updateWorldMatrix(true, true)
      const box = new Box3().setFromObject(rendered.current, true)
      if (!box.isEmpty()) {
        el.dataset.meshMinXyz = [
          box.min.x + origin[0],
          -box.max.z + origin[1],
          box.min.y,
        ].join(',')
        el.dataset.meshMaxXyz = [
          box.max.x + origin[0],
          -box.min.z + origin[1],
          box.max.y,
        ].join(',')
        if (e.kind === 'building') {
          // Project all eight corners of the actual mesh bounds into CSS pixels.
          const screen = box
            .clone()
            .applyMatrix4(
              new Matrix4().multiplyMatrices(
                camera.projectionMatrix,
                camera.matrixWorldInverse,
              ),
            )
          el.dataset.screenBounds = [
            ((screen.min.x + 1) * size.width) / 2,
            ((1 - screen.max.y) * size.height) / 2,
            ((screen.max.x + 1) * size.width) / 2,
            ((1 - screen.min.y) * size.height) / 2,
          ].join(',')
        }
        const center = box.getCenter(new Vector3())
        for (const [key, level] of [
          ['baseScreenXy', box.min.y],
          ['topScreenXy', box.max.y],
        ] as const) {
          const screen = new Vector3(center.x, level, center.z).project(camera)
          el.dataset[key] = [
            ((screen.x + 1) * size.width) / 2,
            ((1 - screen.y) * size.height) / 2,
          ].join(',')
        }
        el.dataset.measuredEntity = e.entity_id
        el.dataset.measuredRevision = revisionId
      }
    }
    el.hidden = p.z < -1 || p.z > 1
  })
  return null
}

export class ModelBoundary extends Component<
  PropsWithChildren,
  { failed: boolean }
> {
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
  focus,
  entities,
  projectId,
  bundleIds,
  differences,
  comparisonBounds,
  cameraCommand,
  backgroundVisible,
  onBackground,
  showCaption = true,
  backgroundEntities = entities,
}: {
  revisionId: string
  focus?: Highlight
  entities: Entity[]
  projectId: string
  bundleIds?: string[]
  differences?: AlternativeDiff[]
  cameraCommand?: CameraCommand
  backgroundVisible?: boolean
  onBackground?: (v: boolean) => void
  backgroundEntities?: Entity[]
  showCaption?: boolean
  comparisonBounds?: ReturnType<typeof viewportBounds>
}) {
  const { selected, select, zone, boundary } = useUI()
  const landscape = useLandscape()
  const sun = useSun()
  const solarFocus = useSunCamera()
  const hideBuildings =
    (sun && sun.model.mode !== 'zones') ||
    (landscape?.on && landscape.display.hide)
  const facade = useFacade()
  const campus = useCampus(),
    review = campus?.study,
    evidence = campus?.b
  const walls = useWall(),
    tracking = walls?.study
  const aim = review?.aim ?? walls?.lens
  const inspection = useMemo(
    () => (aim ? { direction: aim.direction } : undefined),
    [aim],
  )
  const clip = useMemo(
    () =>
      review?.mode === 'cut' && evidence
        ? [new Plane(new Vector3(0, -1, 0), evidence.base + review.cut)]
        : undefined,
    [review?.mode, review?.cut, evidence],
  )
  const dressing = !!facade?.active
  const [cameraStudy, focusStudy] = useState<{
    name: string
    entity: string
    revision: string
    target: StudyView
  }>()
  const strip = facade?.current
  const study = useMemo(() => {
    if (
      !cameraStudy ||
      cameraStudy.revision !== revisionId ||
      cameraStudy.entity !== selected
    )
      return undefined
    return strip && cameraStudy.target.close
      ? { ...cameraStudy, target: studyView(cameraStudy.name, strip) }
      : cameraStudy
  }, [cameraStudy, strip, revisionId, selected])
  const section =
    facade?.current ?? facade?.segments.find((s) => s.entity === selected)
  const [angle, setAngle] = useState<keyof typeof angles>('사선')
  const [isolate, setIsolate] = useState(false)
  const fit = useMemo(() => viewportBounds(entities), [entities])
  const origin = useMemo<XY>(
    () => (entities.some(usesCadOrigin) ? [fit.cx, fit.cy] : [0, 0]),
    [entities, fit],
  )
  const [focusId, setFocusId] = useState<string | null>(null)
  const [localBackground, setLocalBackground] = useState(true)
  const [allExtent, setAllExtent] = useState(false)
  const allBounds = useMemo(() => geometryBounds(entities), [entities])
  const background = backgroundVisible ?? localBackground
  const toggleBackground = () =>
    (onBackground ?? setLocalBackground)(!background)
  const local = useMemo(
    () => entities.map((e) => displayEntity(e, origin)),
    [entities, origin],
  )
  const focused = focusId && entities.find((e) => e.entity_id === focusId)
  const worldBounds =
    solarFocus ??
    landscape?.focus ??
    highlightedBounds(focus, entities) ??
    (focused
      ? viewportBounds([focused])
      : allExtent
        ? allBounds
        : (comparisonBounds ?? fit))
  let bounds = {
    ...worldBounds,
    cx: worldBounds.cx - origin[0],
    cy: worldBounds.cy - origin[1],
  }
  const batches = useMemo(() => {
    const instances: Entity[] = [],
      lines: Entity[] = [],
      ordinary: Entity[] = []
    for (const e of local) {
      if (!background && e.cad_class === 'background') continue
      if (e.cad_instance && e.geometry.type === 'point') instances.push(e)
      else if (
        local.length >= 150 &&
        e.kind === 'reference_proxy' &&
        !e.canonical_geometry_asset &&
        e.geometry.type !== 'point'
      )
        lines.push(e)
      else ordinary.push(e)
    }
    return { instances, lines, ordinary }
  }, [local, background])
  const [reset, setReset] = useState(0)
  useLayoutEffect(() => {
    if (!cameraCommand) return
    focusStudy(undefined)
    setIsolate(false)
    setAllExtent(cameraCommand.mode === 'scene')
    setFocusId(
      cameraCommand.mode === 'selection'
        ? (cameraCommand.entityId ?? null)
        : null,
    )
    setReset((n) => n + 1)
  }, [cameraCommand])
  useLayoutEffect(() => {
    if (!landscape?.focus && !solarFocus) return
    setFocusId(null)
    focusStudy(undefined)
    setIsolate(false)
    setAngle(solarFocus ? '광선' : landscape?.near ? '식재' : '단지')
    setReset((n) => n + 1)
  }, [landscape?.focus, solarFocus])
  const e = local.find((obj) => obj.entity_id === selected)
  const isolated =
    !tracking && isolate && e?.kind === 'building' && e.entity_id === focusId
  const region = e?.height_zones?.zones.find((z) => z.zone_id === zone)
  const edge =
    e?.height_zones?.boundaries.findIndex((b) => b.boundary_id === boundary) ??
    -1
  const meshes = useImportedMeshes(projectId, entities)
  const selectedBuilding =
    e?.kind === 'building' && !e.derived_mesh_asset_id
      ? resolveBuilding(e)
      : null
  let bottom = 0,
    top = bounds.height * 0.28
  const focusBuilding =
    focused && focused.kind === 'building' && !focus ? focused : null
  for (const item of focusBuilding ? [focusBuilding] : entities) {
    if (item.kind === 'building' && !item.derived_mesh_asset_id) {
      const building = resolveBuilding(item)
      const low = item.height_zones?.base_m ?? building.baseM ?? 0
      const high = displayTop(item)
      bottom = focusBuilding ? low : Math.min(bottom, low)
      top = focusBuilding ? high : Math.max(top, high)
      continue
    }
    if (item.vertical.z_min_m != null)
      bottom = Math.min(bottom, item.vertical.z_min_m)
    if (item.vertical.z_max_m != null)
      top = Math.max(top, item.vertical.z_max_m)
    if (item.kind === 'tree' && designTreeHeight(item) !== null)
      top = Math.max(
        top,
        (item.vertical.z_min_m ?? 0) + designTreeHeight(item)!,
      )
  }
  for (const [id, data] of meshes.byEntity) {
    if (focusBuilding && focusBuilding.entity_id !== id) continue
    bottom = focusBuilding ? data.bottom : Math.min(bottom, data.bottom)
    top = focusBuilding ? data.top : Math.max(top, data.top)
  }
  if (landscape?.near && !solarFocus) {
    bottom = 0
    // An inspection of a few centimetres of plan ink must target the
    // drawing plane. The vegetation framing range would bury the target
    // below the lens centre and prevent a close oblique inspection.
    top = landscape.focus?.drawing ? 2 * drawingY : 7
  } else if (study?.target.close) {
    const { width, center, elevation } = study.target.close
    bounds = {
      cx: center[0] - origin[0],
      cy: center[1] - origin[1],
      width,
      height: width,
    }
    top = elevation + width * 0.34
    bottom = elevation - width * 0.34
  }
  if (aim) {
    const a = aim
    bounds = {
      cx: a.cx - origin[0],
      cy: a.cy - origin[1],
      width: a.width,
      height: a.height,
    }
    bottom = a.low
    top = a.high
  }
  const label = useRef<HTMLSpanElement>(null)
  const selectedGroup = useRef<ThreeGroup>(null)
  const [gesture] = useState(orbitGesture)
  const selectedTree =
    e?.kind === 'tree' && e.geometry.type === 'point' ? e : null
  return (
    <section className={dressing ? 'view-card facade-on' : 'view-card'}>
      <div className="view-head">
        <h2>
          <span className="view-tag dark">3D</span>입체 모델
        </h2>
        <div className="mini-tools">
          {review && (
            <span className="cv-mini">
              <b>{evidence?.entity.label}</b> ·{' '}
              {review.mode === 'shell'
                ? '승인 본체'
                : review.mode === 'cut'
                  ? '단면 검토 · Z +' + Number(review.cut.toFixed(3)) + ' m'
                  : '원문 평면 · 가림 해제'}
            </span>
          )}
          {tracking && (
            <span className="cv-mini">
              {walls?.building?.entity.label ?? '단지'} ·{' '}
              {walls?.hit?.label ?? '지지면 선택'}
            </span>
          )}
          {!review && !tracking && (
            <>
              {e?.cad_class === 'building' && (
                <button
                  aria-pressed={isolated}
                  onClick={() => {
                    focusStudy(undefined)
                    setIsolate(!isolated)
                    setFocusId(e.entity_id)
                  }}
                >
                  이 동만
                </button>
              )}
              {dressing && section && (
                <select
                  aria-label="외관 시점"
                  value={study?.name ?? ''}
                  onChange={(ev) => {
                    const name = ev.target.value
                    if (!name) {
                      focusStudy(undefined)
                      return
                    }
                    landscape?.remember?.()
                    setIsolate(true)
                    setFocusId(section.entity)
                    focusStudy({
                      name,
                      entity: section.entity,
                      revision: revisionId,
                      target: studyView(name, section),
                    })
                    setReset((n) => n + 1)
                  }}
                >
                  <option value="">외관 시점</option>
                  {[
                    '외관 정면',
                    '외관 사선',
                    '외관 후면',
                    '구간 확대',
                    '구간 사선',
                    '저층 사선',
                  ].map((k) => (
                    <option key={k}>{k}</option>
                  ))}
                </select>
              )}
              {entities.some(
                (item) => item.cad_class === 'building' || item.height_zones,
              ) && (
                <select
                  aria-label="입체 시점"
                  value={study ? '' : angle}
                  onChange={(ev) => (
                    focusStudy(undefined),
                    setAngle(ev.target.value as keyof typeof angles)
                  )}
                >
                  {study && (
                    <option value="" disabled>
                      기본 시점
                    </option>
                  )}
                  {Object.keys(angles)
                    .filter((a) => a !== '광선' || sun || solarFocus)
                    .map((a) => (
                      <option key={a}>{a}</option>
                    ))}
                </select>
              )}
              {walls?.enabled && (
                <button
                  type="button"
                  data-testid="wall-start"
                  title={
                    walls.settling
                      ? '시점 복귀를 위해 도면 연결을 확인 중입니다.'
                      : '저장한 외벽의 원선과 층별 지지 범위 확인'
                  }
                  disabled={walls.settling}
                  onClick={walls.enter}
                >
                  외벽·층 추적{walls.settling ? '…' : ''}
                </button>
              )}
              {facade?.openLines && (
                <button
                  type="button"
                  title="한 동의 평면 원선과 외벽 구간 대조"
                  onClick={facade.openLines}
                >
                  원선 검토
                </button>
              )}
              {(!!bundleIds?.length ||
                entities.some((e) => e.cad_class === 'background')) && (
                <button aria-pressed={background} onClick={toggleBackground}>
                  배경
                </button>
              )}
              {e && (
                <button
                  onClick={() => {
                    focusStudy(undefined)
                    setFocusId(e.entity_id)
                    setReset((n) => n + 1)
                  }}
                >
                  선택 맞춤
                </button>
              )}
              <button
                className="text-tool"
                onClick={() => {
                  setAllExtent(false)
                  focusStudy(undefined)
                  setAngle('사선')
                  setIsolate(false)
                  setFocusId(null)
                  setReset((n) => n + 1)
                }}
              >
                시점 초기화
              </button>
            </>
          )}
        </div>
      </div>
      <div
        className="model viewport"
        {...gesture}
        data-testid="model"
        data-exterior-id={campus?.hit?.id}
        {...walls?.data}
        data-site-id={landscape?.active?.id ?? ''}
        data-band={facade?.focus ?? ''}
        data-mode={dressing ? 'facade' : 'height'}
        data-origin-x={origin[0]}
        data-origin-y={origin[1]}
        data-instance-count={batches.instances.length}
        data-scene-revision-id={revisionId}
        data-finding-id={focus?.finding_id}
        data-feature-id={focus?.feature_id}
        data-overlay-count={
          focus?.feature_id ? focus.overlays?.length : undefined
        }
        data-selected={selected ?? ''}
        data-zone={zone ?? ''}
        data-boundary={boundary ?? ''}
        data-alternative-diffs={differences?.length}
        data-imported-mesh-count={meshes.byEntity.size}
      >
        <ModelBoundary>
          <Canvas
            events={modelEvents}
            orthographic
            frameloop="demand"
            dpr={[1, 2]}
            gl={{ antialias: true, alpha: true }}
            camera={{ position: [130, 130, 140], near: 0.1, far: 4000 }}
            fallback={
              <p className="webgl-fail">
                3D 뷰를 사용하려면 WebGL 2가 필요합니다.
              </p>
            }
          >
            {landscape?.on && !review && !walls?.solo && (
              <Landscape3D state={landscape} origin={origin} />
            )}
            {walls && tracking && <WallModel w={walls} origin={origin} />}
            {!tracking && campus?.available && (
              <CampusModel c={campus} origin={origin} />
            )}
            {sun && <SunModel sun={sun} origin={origin} />}
            {dressing ? (
              <>
                {!review &&
                  !walls?.solo &&
                  !sun &&
                  !solarFocus &&
                  !hideBuildings &&
                  !isolated && (
                    <ContactShadows
                      entities={entities}
                      origin={origin}
                      landscaped={landscape?.on}
                    />
                  )}
                <hemisphereLight args={['#fafdff', '#c6cdcf', 1.78]} />
                <directionalLight
                  position={[-60, 79, 45]}
                  intensity={2.16}
                  color="#fff3db"
                />
                <directionalLight
                  position={[60, 23, -65]}
                  intensity={0.78}
                  color="#d6edff"
                />
                {!tracking?.bare &&
                  !hideBuildings &&
                  (!review || review.mode === 'shell') && (
                    <Facades
                      inspection={facade}
                      origin={origin}
                      passive={!!tracking}
                      solo={
                        walls?.solo ??
                        evidence?.id ??
                        (isolated ? (selected ?? undefined) : undefined)
                      }
                    />
                  )}
              </>
            ) : (
              <>
                <color attach="background" args={['#263d35']} />
                <hemisphereLight args={['#fbfff4', '#b9ab93', 2.35]} />
                <directionalLight position={[-60, 100, 70]} intensity={2.7} />
                <gridHelper
                  args={[600, 60, '#496558', '#355045']}
                  position={[bounds.cx, -2.25, -bounds.cy]}
                />
              </>
            )}
            {!walls?.solo && !isolated && background && !!bundleIds?.length && (
              <ModelCadBackground
                projectId={projectId}
                entities={backgroundEntities}
                bundleIds={bundleIds}
                origin={origin}
              />
            )}
            {!walls?.solo && !isolated && !!batches.instances.length && (
              <CadInstances3D
                entities={batches.instances}
                selected={selected}
                select={select}
              />
            )}
            {!walls?.solo && !isolated && !!batches.lines.length && (
              <ReferenceLines3D
                entities={batches.lines}
                selected={selected}
                select={select}
              />
            )}
            {batches.ordinary.map((item) => {
              if (hideBuildings && item.kind === 'building') return null
              if (
                review &&
                (item.entity_id !== review.entity || review.mode === 'plane')
              )
                return null
              if (walls?.solo && item.entity_id !== walls.solo) return null
              if (!review && isolated && item.entity_id !== selected)
                return null
              const mesh = meshes.byEntity.get(item.entity_id)
              const color = focus?.entity_ids.includes(item.entity_id)
                ? '#f4a064'
                : item.entity_id === selected
                  ? '#99de64'
                  : kinds[item.kind][1]
              return (
                <group
                  key={item.entity_id}
                  name={item.entity_id}
                  ref={item.entity_id === selected ? selectedGroup : undefined}
                  onClick={(event) => {
                    event.stopPropagation()
                    if (walls && tracking)
                      walls.model(event, item.entity_id, origin)
                    else if (!review && event.delta < 5) select(item.entity_id)
                  }}
                >
                  {item.height_zones ? (
                    <ZoneBody
                      cladding={dressing}
                      inspection={!!review || !!tracking}
                      clip={clip}
                      entity={item}
                      origin={origin}
                    />
                  ) : mesh ? (
                    <group position={[-origin[0], 0, origin[1]]}>
                      <ImportedMesh data={mesh} color={color} />
                    </group>
                  ) : (
                    <Solid
                      e={item}
                      color={
                        dressing && item.cad_class === 'building'
                          ? !tracking && item.entity_id === selected
                            ? '#e4d7ba'
                            : '#dedbd2'
                          : color
                      }
                      active={
                        !tracking && !review && item.entity_id === selected
                      }
                      clip={clip}
                    />
                  )}
                </group>
              )
            })}
            <group position={[-origin[0], 0, origin[1]]}>
              {focus?.feature_id ? (
                <ModelEnvironment focus={focus} />
              ) : (
                focus?.geometry && <ModelHighlight geometry={focus.geometry} />
              )}
            </group>
            {differences && (
              <AlternativeModelOverlay diff={differences} origin={origin} />
            )}
            <CameraRig
              lenses={landscape?.lenses ?? walls?.lenses}
              study={inspection ?? study?.target}
              bounds={bounds}
              angle={angle}
              reset={reset}
              bottom={bottom}
              top={top}
            />
            {e && !review && !tracking && (
              <CursorCaption
                e={e}
                origin={origin}
                label={label}
                rendered={selectedGroup}
                revisionId={revisionId}
                elevation={meshes.byEntity.get(e.entity_id)?.top}
              />
            )}
          </Canvas>
        </ModelBoundary>
        {e && !review && !tracking && (
          <span
            key={e.entity_id}
            ref={label}
            className="map-caption"
            style={{
              visibility: showCaption && !dressing ? 'visible' : 'hidden',
            }}
          >
            {objectName(e)}
            {region &&
              ' · ' +
                region.floors +
                '층 ' +
                metres(region.floor_height_m * region.floors) +
                ' 가정'}
            {edge >= 0 && ' · 경계 ' + (edge + 1)}
          </span>
        )}
        <span className="axis-legend" aria-label="모델 좌표계">
          XYZ <b>·</b> Z-UP
        </span>
      </div>
      <footer className="view-foot">
        {review ? (
          <span>
            {review.mode === 'plane'
              ? '원문 위치 확인 · 건물과 식재 가림 해제'
              : '임시 단면·원선 강조는 저장본에 반영되지 않습니다.'}{' '}
            ·{' '}
          </span>
        ) : e?.height_zones ? (
          <span data-testid="stepped-height-note">
            구역별 가정 ·{' '}
            {e.height_zones.zones
              .map((z) => metres(z.floor_height_m * z.floors))
              .join(' / ')}{' '}
            · 실제 표고 미확인 ·{' '}
          </span>
        ) : (
          selectedBuilding && (
            <span data-testid="building-height-note">
              {selectedBuilding.conflict
                ? '높이 근거 충돌 · 평면만 표시'
                : selectedBuilding.heightM === null
                  ? '높이 미확인 · 평면만 표시'
                  : `높이 ${metres(selectedBuilding.heightM)} (${stateLabel[selectedBuilding.heightState]})`}
              {' · '}
              {selectedBuilding.baseM === null
                ? '하단 표고 미확인 · 화면 기준면 사용'
                : `하단 표고 ${metres(selectedBuilding.baseM)} (${stateLabel[selectedBuilding.baseState]})`}
              {' · '}
            </span>
          )
        )}
        {batches.instances.length > 0 && <span>CAD 개념 입체 · </span>}
        {selectedTree && (
          <span data-testid="tree-height-note">
            설계 수고{' '}
            {designTreeHeight(selectedTree) === null
              ? '미확인'
              : designTreeHeight(selectedTree) + ' m'}{' '}
            · 현장 표고{' '}
            {selectedTree.vertical.z_min_m === null
              ? '미확인 · 화면 기준면에 표시'
              : selectedTree.vertical.status === 'assumed'
                ? '가정'
                : selectedTree.vertical.z_min_m + ' m'}{' '}
            ·{' '}
          </span>
        )}
        {e && locationOnlyFacility(e) && (
          <span>시설 위치 기호 · 실제 형상 미확인 · </span>
        )}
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
