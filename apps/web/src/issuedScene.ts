import {
  Box3,
  BufferGeometry,
  Color,
  DirectionalLight,
  HemisphereLight,
  LineBasicMaterial,
  LineSegments,
  LoadingManager,
  Material,
  Matrix4,
  Mesh,
  MeshStandardMaterial,
  Object3D,
  OrthographicCamera,
  Scene,
  Texture,
  Vector3,
  WebGLRenderer,
} from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { groundDepth } from './issuedDetail'

const titles = new Map([
  ['play', '놀이기구'],
  ['exercise', '운동기구'],
  ['seat_wall', '앉음벽'],
  ['radial_canopy', '곡선형 파고라'],
])

// A GLB issued by this service contains no external buffers or images. Work
// solely from the verified bytes. Blob URLs here are created by GLTFLoader.
export async function readScene(bytes: ArrayBuffer) {
  const manager = new LoadingManager().setURLModifier((u) => {
    if (!u.startsWith('blob:')) throw Error('외부 리소스를 열 수 없습니다.')
    return u
  })
  return (await new GLTFLoader(manager).parseAsync(bytes, '')).scene
}

type Layer = Mesh<BufferGeometry, Material | Material[]>
function each(root: Object3D, visit: (o: Layer) => void) {
  root.traverse((node) => {
    const o = node as Layer
    if (o.geometry && o.material) visit(o)
  })
}
export function releaseScene(root: Object3D) {
  const geometries = new Set<BufferGeometry>(),
    materials = new Set<Material>(),
    maps = new Set<Texture>()
  each(root, (o) => {
    geometries.add(o.geometry)
    for (const m of [o.material].flat()) {
      materials.add(m)
      const texture = (m as MeshStandardMaterial).map
      if (texture) maps.add(texture)
    }
  })
  geometries.forEach((g) => g.dispose())
  materials.forEach((m) => m.dispose())
  maps.forEach((t) => {
    t.dispose()
    t.image?.close?.()
  })
}

// In isolation a neighbour, a street feature or a building may own the
// visible line. Use the unmatched edges of the issued triangles, including
// interior rings. Do not rebuild a contour from metadata or weld vertices.
function isolatedRim(face: Layer) {
  const { index, attributes } = face.geometry
  const pos = attributes.position
  if (!index || !pos) return
  const edges = new Set<number>()
  for (let i = 0; i < index.count; i += 3) {
    for (let j = 0; j < 3; j++) {
      const a = index.getX(i + j)
      const b = index.getX(i + ((j + 1) % 3))
      const key = Math.min(a, b) * pos.count + Math.max(a, b)
      if (!edges.delete(key)) edges.add(key)
    }
  }
  const pairs: number[] = []
  for (const key of edges)
    pairs.push(Math.floor(key / pos.count), key % pos.count)
  const geometry = new BufferGeometry()
  geometry.setAttribute('position', pos)
  geometry.setIndex(pairs)
  const rim = new LineSegments(
    geometry,
    new LineBasicMaterial({ color: '#593c25', toneMapped: false }),
  )
  face.add(rim)
  return rim
}

// The atlas material is shared with elevated planting. Clone only the
// ground instance so the bias never leaks into canopies and real structures.
export function prepareScene(root: Object3D) {
  const targets = new Map<string, { label: string; node: Object3D }>()
  const views: { o: Layer; plan?: string; ground: boolean }[] = []
  const owners = new Map<string, Set<string>>()
  const caps = new Map<string, Layer>()
  const rims = new Map<string, NonNullable<ReturnType<typeof isolatedRim>>>()
  const biases = new Map<Material, Material>()
  root.updateMatrixWorld(true)
  each(root, (o) => {
    let plan: string | undefined,
      ground = false
    for (let p: Object3D | null = o; p; p = p.parent) {
      const { kind, site_id, fixture_kind } = p.userData
      if (kind === 'ground') ground = true
      if (kind === 'surface' && site_id) {
        plan = site_id
        targets.set(site_id, {
          label:
            (p.userData.surface_kind === 'water' ? '수경' : '포장') +
            ' · ' +
            site_id,
          node: p,
        })
      }
      if ((kind === 'equipment' || kind === 'street') && site_id) {
        plan = site_id
        targets.set(site_id, {
          label: (titles.get(fixture_kind) ?? '평면 근거') + ' · ' + site_id,
          node: p,
        })
      }
    }
    if (plan) {
      // In an antialiased view some drivers merge the transparent cap
      // and the coincident line draw differently between frames. Submit
      // this small set of cap draws separately without waiting for the GPU.
      if (o.geometry.userData.kind === 'street_face')
        o.onAfterRender = (renderer) => renderer.getContext().flush()
      for (const { target } of o.geometry.userData.shared_ink ?? []) {
        if (!owners.has(target)) owners.set(target, new Set())
        owners.get(target)!.add(plan)
      }
    }
    // Every cap replaces a real cutout in the underlying terrain. Hiding
    // a neighbour's fill would introduce a hole through the entire ground.
    if (plan && o.geometry.userData.kind === 'surface_face') {
      ground = true
      caps.set(plan, o)
    }
    views.push({ o, plan, ground })
    if (ground) {
      const original = o.material
      const clone = (m: Material) => {
        if (!biases.has(m)) biases.set(m, m.clone())
        return biases.get(m)!
      }
      o.material = Array.isArray(original)
        ? original.map(clone)
        : clone(original)
    }
  })
  // An adjoining path may have been issued once in a different batch.
  // In isolation show just that source range, including its continuation.
  // Never overlay the range and its original batch at the same time.
  const shared: { range: Layer; ids: Set<string> }[] = []
  for (const { o } of views) {
    const g = o.geometry
    if (g.userData.kind !== 'annex_lines') continue
    for (const { id, start, count } of g.userData.segments) {
      const ids = owners.get(id)
      if (!ids) continue
      const range = o.clone(false)
      range.geometry = new BufferGeometry()
      range.geometry.setAttribute('position', g.getAttribute('position'))
      range.geometry.setIndex(g.index)
      range.geometry.setDrawRange(2 * start, 2 * count)
      range.visible = false
      o.parent!.add(range)
      shared.push({ range, ids })
    }
  }
  return {
    targets,
    update(registered: boolean, only: boolean, id: string) {
      const cap = only && caps.get(id)
      if (cap && !rims.has(id)) {
        const rim = isolatedRim(cap)
        if (rim) rims.set(id, rim)
      }
      for (const [owner, rim] of rims) rim.visible = only && owner === id
      for (const { o, plan, ground } of views) {
        const kind = o.geometry.userData.kind
        const replaced =
          only &&
          plan === id &&
          rims.has(id) &&
          (kind === 'shoreline' || kind === 'paving_edge')
        o.visible =
          !only || ground || (!!plan && (!id || id === plan) && !replaced)
      }
      for (const m of biases.values())
        Object.assign(m, groundDepth, { polygonOffset: registered })
      for (const { range, ids } of shared)
        range.visible = only && (!id || ids.has(id))
    },
    release() {
      for (const rim of rims.values()) {
        rim.removeFromParent()
        rim.geometry.dispose()
        rim.material.dispose()
      }
      rims.clear()
      for (const { range } of shared) {
        range.removeFromParent()
        range.geometry.dispose()
      }
      biases.forEach((_, m) => m.dispose())
    },
  }
}

export function mount(canvas: HTMLCanvasElement, root: Object3D) {
  const scene = new Scene()
  scene.background = new Color('#eff3f1')
  const sun = new DirectionalLight('#fff3df', 1.95)
  sun.position.set(-8, 17, 8)
  scene.add(root, new HemisphereLight('#f8fbff', '#ffeed4', 1.95), sun)
  const camera = new OrthographicCamera(-1, 1, 1, -1, 0.1, 4000)
  const renderer = new WebGLRenderer({ canvas, antialias: true })
  renderer.setPixelRatio(window.devicePixelRatio)
  const controls = new OrbitControls(camera, canvas)
  controls.maxPolarAngle = Math.PI * 0.5 - 0.015
  controls.maxZoom = 8000
  const model = prepareScene(root)
  const site = new Box3().setFromObject(root)
  function paint() {
    renderer.render(scene, camera)
  }
  function resize() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight
    if (!w || !h) return
    renderer.setSize(w, h, false)
    Object.assign(camera, {
      left: -w / 2,
      right: w / 2,
      top: h / 2,
      bottom: -h / 2,
    })
    camera.updateProjectionMatrix()
    paint()
  }
  function fit(id: string, top: boolean) {
    const node = model.targets.get(id)?.node
    const box = node ? new Box3().setFromObject(node, true) : site
    box.getCenter(controls.target)
    camera.position
      .set(top ? 0 : 0.48, top ? 1 : 0.9, top ? 0.00001 : 1)
      .normalize()
      .multiplyScalar(Math.max(300, site.getSize(new Vector3()).length()))
      .add(controls.target)
    camera.far = Math.max(4000, 4 * camera.position.distanceTo(controls.target))
    controls.update()
    camera.updateMatrixWorld()
    const screen = new Box3(),
      transform = new Matrix4(),
      point = new Vector3()
    each(node ?? root, (o) => {
      const pos = o.geometry.getAttribute('position')
      transform.multiplyMatrices(camera.matrixWorldInverse, o.matrixWorld)
      for (let i = 0; i < pos.count; i++)
        screen.expandByPoint(
          point.fromBufferAttribute(pos, i).applyMatrix4(transform),
        )
    })
    const span = screen.getSize(new Vector3())
    const offset = screen.getCenter(new Vector3())
    offset.z = 0
    offset.applyQuaternion(camera.quaternion)
    camera.position.add(offset)
    controls.target.add(offset)
    camera.zoom =
      0.89 *
      Math.min(
        canvas.clientWidth / Math.max(0.5, span.x),
        canvas.clientHeight / Math.max(0.5, span.y),
      )
    camera.updateProjectionMatrix()
    controls.update()
    paint()
  }
  controls.addEventListener('change', paint)
  const size = new ResizeObserver(resize)
  size.observe(canvas)
  model.update(true, false, '')
  resize()
  fit('', false)
  return {
    targets: [...model.targets].map(([id, x]) => ({ id, label: x.label })),
    fit,
    layers(bias: boolean, only: boolean, id: string) {
      model.update(bias, only, id)
      paint()
    },
    dispose() {
      size.disconnect()
      controls.removeEventListener('change', paint)
      controls.dispose()
      model.release()
      renderer.dispose()
      renderer.forceContextLoss()
    },
  }
}
