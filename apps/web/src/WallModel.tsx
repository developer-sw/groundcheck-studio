import { useMemo } from 'react'
import { Color } from 'three'
import type { XY } from './model'
import type { WallStudy } from './wallStudy'
import type { Panel } from './wallCatalog'

const passive = () => {}

// Only datum overlays. Pointer hits come from the adopted mesh behind them.
// Keep the depth test and outward winding so an opposite wall cannot show
// through a corner, even in a very shallow oblique view.
function project(items: Panel[], origin: XY, selected?: string, floor = 0) {
  const xyz: number[] = [],
    rgb: number[] = [],
    ids: string[] = []
  function quad(p: Panel, base: number, top: number, tone: string) {
    const [a, b] = p.wall,
      [x, y] = p.normal
    const forward = (b[1] - a[1]) * x - (b[0] - a[0]) * y > 0
    const tint = new Color(tone).toArray()
    const pt = ([u, v]: XY, z: number) => [u - origin[0], z, origin[1] - v]
    const corners = [pt(a, base), pt(b, base), pt(b, top), pt(a, top)]
    for (const i of forward ? [0, 1, 2, 0, 2, 3] : [0, 2, 1, 0, 3, 2]) {
      xyz.push(...corners[i])
      rgb.push(...tint)
    }
    ids.push(p.id)
  }
  for (const p of items) {
    if (p.id === selected) {
      if (floor && p.kind === 'wall') {
        const z = p.low + (floor - 1) * p.part.storey_m
        quad(p, z, z + p.part.storey_m, '#ff4808')
      } else quad(p, p.low, p.high, '#fd620e')
    } else if (!selected) quad(p, p.low, p.high, p.tone)
  }
  return { xyz: new Float32Array(xyz), rgb: new Float32Array(rgb), ids }
}
type Pack = ReturnType<typeof project>
function Paint({
  pack,
  depth,
  opacity,
  name,
}: {
  pack: Pack
  depth: number
  opacity: number
  name: string
}) {
  if (!pack.ids.length) return null
  return (
    <mesh
      name={name}
      userData={{ links: pack.ids }}
      raycast={passive}
      renderOrder={depth}
    >
      <bufferGeometry onUpdate={(g) => g.computeBoundingSphere()}>
        <bufferAttribute args={[pack.xyz, 3]} attach="attributes-position" />
        <bufferAttribute args={[pack.rgb, 3]} attach="attributes-color" />
      </bufferGeometry>
      <meshBasicMaterial
        polygonOffset
        polygonOffsetFactor={0}
        polygonOffsetUnits={-depth}
        transparent
        opacity={opacity}
        depthWrite={false}
        vertexColors
        toneMapped={false}
      />
    </mesh>
  )
}

export function WallModel({ w, origin }: { w: WallStudy; origin: XY }) {
  const { panels, hit, floor } = w
  const links = useMemo(() => project(panels, origin), [origin, panels])
  const chosen = useMemo(
    () => hit && project([hit], origin, hit.id),
    [origin, hit],
  )
  const slice = useMemo(
    () => hit && floor && project([hit], origin, hit.id, floor),
    [origin, hit, floor],
  )
  return (
    <group name="wall-study">
      <Paint pack={links} depth={3} opacity={0.21} name="wall-links" />
      {chosen && (
        <Paint
          pack={chosen}
          depth={5}
          opacity={floor ? 0.48 : 0.82}
          name="wall-selected"
        />
      )}
      {slice ? (
        <Paint pack={slice} depth={7} opacity={0.94} name="wall-storey" />
      ) : null}
    </group>
  )
}
