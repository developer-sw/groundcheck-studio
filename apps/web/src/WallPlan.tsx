import { useMemo } from 'react'
import { Circle, Group, Layer, Line, Rect } from 'react-konva'
import type { KonvaEventObject } from 'konva/lib/Node'
import type { XY } from './model'
import type { WallStudy } from './wallStudy'
import { ink, seamRefs, type Panel } from './wallCatalog'

type Props = {
  w: WallStudy
  x: number
  y: number
  pan: XY
  width: number
  height: number
  scale: number
  listen: boolean
}
const points = (v: XY[]) => v.flatMap(([x, y]) => [x, -y])

function Mark({
  panel,
  scale,
  active,
}: {
  panel: Panel
  scale: number
  active: boolean
}) {
  return (
    <Line
      name={active ? 'wall-active' : 'wall-link'}
      id={panel.id}
      points={points(panel.wall)}
      stroke={active ? ink.focus : panel.tone}
      strokeWidth={(active ? 5 : panel.kind === 'seam' ? 3.5 : 2.5) / scale}
      perfectDrawEnabled={false}
      opacity={active ? 1 : 0.85}
    />
  )
}
export function WallPlan({
  w,
  x,
  y,
  width,
  height,
  pan,
  scale,
  listen,
}: Props) {
  const { hit, building } = w
  const ref = useMemo(() => {
    if (!hit || !building) return []
    if (hit.kind === 'seam') {
      return seamRefs(hit).flatMap((v) => {
        const pts = building.byId.get(v.path_id)?.edges[v.edge]?.points
        return pts ? [pts] : []
      })
    }
    const related =
      hit.corner?.fronts.flatMap(
        (v) => building.byId.get(v.path_id)?.edges.map((e) => e.points) ?? [],
      ) ?? []
    return [...related, ...hit.path.edges.map((e) => e.points)]
  }, [hit, building])
  const pick = (e: KonvaEventObject<Event>) => {
    const p = e.target.getStage()?.getRelativePointerPosition()
    e.cancelBubble = true
    if (p) w.plan([(p.x - x) / scale, (y - p.y) / scale], scale)
  }
  const vertices =
    hit?.kind === 'wall' && hit.corner
      ? building?.drawing.wall_review?.outline?.points
      : undefined
  const raw =
    vertices && hit?.kind === 'wall'
      ? hit.corner?.indices.map((i) => vertices[i])
      : undefined
  return (
    <Layer name="wall-traces" listening={listen}>
      <Group x={x} y={y} scaleX={scale} scaleY={scale} listening={false}>
        {w.panels.map((p) =>
          p.id === hit?.id ? null : (
            <Mark key={p.id} panel={p} scale={scale} active={false} />
          ),
        )}
        {hit && (
          <>
            {ref.map((v, i) => (
              <Line
                key={i}
                name="wall-original"
                points={points(v)}
                stroke="#582872"
                dash={[5 / scale, 3 / scale]}
                strokeWidth={1.7 / scale}
              />
            ))}
            <Line
              points={points(hit.wall)}
              stroke="#fffdf1"
              strokeWidth={7 / scale}
            />
            <Mark active panel={hit} scale={scale} />
            {hit.kind === 'wall' && (
              <>
                <Line
                  name="wall-source"
                  points={points(hit.path.edges[hit.part.edge].points)}
                  stroke="#502866"
                  strokeWidth={1.7 / scale}
                  dash={[5 / scale, 3 / scale]}
                />
                {raw && (
                  <Line
                    name="wall-control"
                    points={points(raw)}
                    stroke="#052f33"
                    strokeWidth={1.6 / scale}
                  />
                )}
              </>
            )}
            {hit.wall.map(([x, y], i) => (
              <Circle
                key={i}
                x={x}
                y={-y}
                radius={3.5 / scale}
                strokeWidth={1.2 / scale}
                stroke="#943614"
                fill="#fffefa"
              />
            ))}
            {hit.kind === 'wall' &&
              hit.stack &&
              building?.drawing.floor_labels
                .filter((v) => v.handle === hit.stack?.label_handle)
                .map((v) => (
                  <Circle
                    key={v.evidence_id}
                    name="wall-letter"
                    x={v.point[0]}
                    y={-v.point[1]}
                    strokeWidth={2 / scale}
                    stroke="#532375"
                    fill="#f5c8fa"
                    radius={4 / scale}
                  />
                ))}
          </>
        )}
      </Group>
      <Rect
        x={-pan[0]}
        y={-pan[1]}
        width={width}
        height={height}
        fill="transparent"
        onClick={pick}
        onTap={pick}
      />
    </Layer>
  )
}
