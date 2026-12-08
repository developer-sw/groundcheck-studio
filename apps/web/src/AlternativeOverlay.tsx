import { useEffect, useMemo } from 'react'
import { Line as PlanLine } from 'react-konva'
import { BufferAttribute, BufferGeometry, Color } from 'three'
import { type Entity, type XY } from './model'

export type AlternativeDiff = { before?: Entity; after?: Entity }
type Line = { points: XY[]; color: string }
function outlines(diff: AlternativeDiff[], origin: XY): Line[] {
  const lines: Line[] = []
  function add(e: Entity, color: string) {
    const g = e.geometry
    const paths: XY[][] =
      g.type === 'polygon'
        ? g.rings
        : g.type === 'polyline'
          ? [g.coordinates]
          : [
              Array.from(
                { length: 17 },
                (_, i) =>
                  [
                    g.coordinates[0] + 1.35 * Math.cos((Math.PI * i) / 8),
                    g.coordinates[1] + 1.35 * Math.sin((Math.PI * i) / 8),
                  ] as XY,
              ),
            ]
    for (const path of paths)
      lines.push({
        color,
        points: path.map((p) => [p[0] - origin[0], p[1] - origin[1]]),
      })
  }
  for (const { before, after } of diff) {
    if (
      before &&
      (!after ||
        JSON.stringify(before.geometry) !== JSON.stringify(after.geometry))
    )
      add(before, '#c46e35')
    if (after) add(after, '#16888d')
    if (before?.geometry.type === 'point' && after?.geometry.type === 'point') {
      const a = before.geometry.coordinates,
        b = after.geometry.coordinates
      if (a[0] !== b[0] || a[1] !== b[1])
        lines.push({
          color: '#995ca8',
          points: [
            [a[0] - origin[0], a[1] - origin[1]],
            [b[0] - origin[0], b[1] - origin[1]],
          ],
        })
    }
  }
  return lines
}
export function AlternativePlanOverlay({
  diff,
  origin,
  scale,
}: {
  diff: AlternativeDiff[]
  origin: XY
  scale: number
}) {
  const lines = useMemo(() => outlines(diff, origin), [diff, origin])
  return lines.map((line, i) => (
    <PlanLine
      key={i}
      points={line.points.flatMap(([x, y]) => [x, -y])}
      stroke={line.color}
      strokeWidth={2 / scale}
      listening={false}
    />
  ))
}
export function AlternativeModelOverlay({
  diff,
  origin,
}: {
  diff: AlternativeDiff[]
  origin: XY
}) {
  const geometry = useMemo(() => {
    const positions: number[] = [],
      colors: number[] = []
    for (const line of outlines(diff, origin)) {
      const ink = new Color(line.color)
      for (let i = 1; i < line.points.length; i++)
        for (const point of [line.points[i - 1], line.points[i]]) {
          positions.push(point[0], 0.3, -point[1])
          colors.push(ink.r, ink.g, ink.b)
        }
    }
    const g = new BufferGeometry()
    g.setAttribute(
      'position',
      new BufferAttribute(new Float32Array(positions), 3),
    )
    g.setAttribute('color', new BufferAttribute(new Float32Array(colors), 3))
    return g
  }, [diff, origin])
  useEffect(() => () => geometry.dispose(), [geometry])
  return (
    <lineSegments geometry={geometry} raycast={() => {}} renderOrder={100}>
      <lineBasicMaterial vertexColors depthTest={false} depthWrite={false} />
    </lineSegments>
  )
}
