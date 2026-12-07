import { useMemo } from 'react'
import { Shape as PlanShape } from 'react-konva'
import { Shape, Path, DoubleSide } from 'three'
import type { Domain } from '@groundcheck/contracts'
import type { Feature } from './environmentApi'
import {
  PlanHighlight,
  ModelHighlight,
  type Highlight,
} from './FindingHighlight'

type Geometry = Domain['SceneGeometry']
export const primaryColor = '#cc4a22'
export const detailColor = '#196e95'
export function environmentHighlight(feature: Feature): Highlight {
  return {
    finding_id: feature.feature_id,
    feature_id: feature.feature_id,
    label: feature.label,
    observed_at: feature.observed_at,
    geometry: feature.geometry,
    overlays: feature.overlays,
    entity_ids: feature.entity_ids,
  }
}
export function featureLayers(focus: Highlight) {
  return [
    ...(focus.geometry
      ? [{ geometry: focus.geometry, ink: primaryColor }]
      : []),
    ...(focus.overlays ?? []).map((geometry) => ({
      geometry,
      ink: detailColor,
    })),
  ]
}
export function OverlayLegend({ focus }: { focus: Highlight }) {
  return (
    <span className="environment-legend" aria-label="분석 범례">
      <strong>{focus.label}</strong>
      {focus.observed_at && <time>{focus.observed_at}</time>}
      {focus.geometry && (
        <span>
          <i style={{ background: primaryColor }} />
          분석 위치
        </span>
      )}
      {!!focus.overlays?.length && (
        <span>
          <i style={{ background: detailColor }} />
          참조 형상 {focus.overlays.length}
        </span>
      )}
    </span>
  )
}
function PlanLayer({
  geometry,
  ink,
  scale,
}: {
  geometry: Geometry
  ink: string
  scale: number
}) {
  if (geometry.type !== 'polygon')
    return <PlanHighlight geometry={geometry} ink={ink} scale={scale} />
  return (
    <PlanShape
      listening={false}
      sceneFunc={(ctx) => {
        ctx.save()
        ctx.beginPath()
        for (const ring of geometry.rings) {
          if (!ring.length) continue
          ctx.moveTo(ring[0][0], -ring[0][1])
          for (const [x, y] of ring.slice(1)) ctx.lineTo(x, -y)
          ctx.closePath()
        }
        ctx.fillStyle = ink
        ctx.globalAlpha = 0.15
        ctx.fill('evenodd')
        ctx.globalAlpha = 1
        ctx.lineWidth = 2.5 / scale
        ctx.strokeStyle = ink
        ctx.stroke()
        ctx.restore()
      }}
    />
  )
}
function ModelLayer({ geometry, ink }: { geometry: Geometry; ink: string }) {
  const shape = useMemo(() => {
    if (geometry.type !== 'polygon' || !geometry.rings[0]?.length) return null
    const shape = new Shape()
    for (const [i, ring] of geometry.rings.entries()) {
      if (!ring.length) continue
      const path = i === 0 ? shape : new Path()
      path.moveTo(ring[0][0], ring[0][1])
      for (const [x, y] of ring.slice(1)) path.lineTo(x, y)
      path.closePath()
      if (i > 0) shape.holes.push(path)
    }
    return shape
  }, [geometry])
  // Analysis locations use local XY only. Place them on the displayed reference plane.
  return (
    <>
      <ModelHighlight geometry={geometry} ink={ink} />
      {shape && (
        <mesh
          rotation={[-Math.PI / 2, 0, 0]}
          renderOrder={19}
          raycast={() => {}}
        >
          <shapeGeometry args={[shape]} />
          <meshBasicMaterial
            color={ink}
            side={DoubleSide}
            transparent
            opacity={0.15}
            depthTest={false}
            depthWrite={false}
          />
        </mesh>
      )}
    </>
  )
}
export function PlanEnvironment({
  focus,
  scale,
}: {
  focus: Highlight
  scale: number
}) {
  return (
    <>
      {featureLayers(focus).map((layer, i) => (
        <PlanLayer key={i} {...layer} scale={scale} />
      ))}
    </>
  )
}
export function ModelEnvironment({ focus }: { focus: Highlight }) {
  return (
    <>
      {featureLayers(focus).map((layer, i) => (
        <ModelLayer key={i} {...layer} />
      ))}
    </>
  )
}
