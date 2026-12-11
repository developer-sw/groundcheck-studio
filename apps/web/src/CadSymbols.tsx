import { memo, useMemo } from 'react'
import { useQueries } from '@tanstack/react-query'
import { Shape } from 'react-konva'
import { api, read } from './api'
import { tiltedCadPlacement, visitCadPaths } from './cadDisplayPaths'
import { numberProperty, type Entity } from './model'

type Definition = Awaited<
  ReturnType<typeof fetchDefinitions>
>['definitions'][number]
export function fetchDefinitions(project_id: string, source_id: string) {
  return api
    .GET('/projects/{project_id}/sources/{source_id}/cad-definitions', {
      params: { path: { project_id, source_id } },
    })
    .then(read)
}

type SymbolOutline = {
  path: Path2D
  radius: number
  limited: boolean
  count: number
}
function outline(
  definitions: Map<string, Definition>,
  root: Definition,
): SymbolOutline {
  const path = new Path2D()
  let radius = 0
  const status = visitCadPaths(
    definitions,
    root,
    (points) => {
      points.forEach(([x, y], i) => {
        radius = Math.max(
          radius,
          Math.hypot(x - root.base_point[0], y - root.base_point[1]),
        )
        if (i === 0) path.moveTo(x, y)
        else path.lineTo(x, y)
      })
    },
    { placements: 4096, points: 32000 },
  )
  return { path, radius, ...status }
}

export function useCadSymbols(projectId: string, entities: Entity[]) {
  const sources = useMemo(
    () =>
      [
        ...new Set(
          entities.flatMap((e) =>
            e.cad_instance ? [e.cad_instance.source_version_id] : [],
          ),
        ),
      ].sort(),
    [entities],
  )
  const queries = useQueries({
    queries: sources.map((id) => ({
      queryKey: ['cad-definitions', projectId, id],
      queryFn: () => fetchDefinitions(projectId, id),
      staleTime: Infinity,
      select: compileSymbols,
    })),
  })
  return {
    bySource: new Map(queries.map((q, i) => [sources[i], q.data])),
    failed: queries.some((q) => q.isError),
    limited: queries.some(
      (q) => q.data && [...q.data.values()].some((item) => item.limited),
    ),
  }
}

function compileSymbols(result: Awaited<ReturnType<typeof fetchDefinitions>>) {
  const defs = new Map(result.definitions.map((d) => [d.definition_id, d]))
  return new Map(
    [...defs]
      .filter(([key]) => key !== result.model_definition_id)
      .map(([key, def]) => [key, outline(defs, def)]),
  )
}

export const CadSymbol = memo(function CadSymbol({
  entity,
  outline,
  scale,
  active,
}: {
  entity: Entity
  outline: SymbolOutline | undefined
  scale: number
  active: boolean
}) {
  const cad = entity.cad_instance
  if (!cad || entity.geometry.type !== 'point') return null
  const [x, y] = entity.geometry.coordinates
  const t = tiltedCadPlacement(cad.transform)
    ? undefined
    : cad.display_transform
  const linearScale = t
    ? Math.max(Math.hypot(t[0], t[3]), Math.hypot(t[1], t[4]))
    : 0
  const radius = outline && t ? outline.radius * linearScale : 0
  const stroke = active
    ? '#045945'
    : entity.kind === 'tree'
      ? '#47775c'
      : entity.kind === 'facility'
        ? '#806248'
        : '#687884'
  const pinRadius = Math.max(3 / scale, Math.min(radius || 0.65, 7 / scale))
  return (
    <Shape
      x={x}
      y={-y}
      rotation={-numberProperty(entity, 'rotation_deg', 0)}
      sceneFunc={(context) => {
        const ctx = context._context
        ctx.save()
        // Below a few pixels a filled screen symbol stays visible and pickable.
        if (
          outline &&
          t &&
          outline.count > 1 &&
          !outline.limited &&
          radius * scale >= 5
        ) {
          ctx.save()
          ctx.transform(t[0], -t[3], t[1], -t[4], t[2], -t[5])
          ctx.strokeStyle = stroke
          ctx.lineWidth =
            (active ? 1.6 : 1) / (scale * Math.max(linearScale, 1e-12))
          ctx.stroke(outline.path)
          ctx.restore()
        } else {
          ctx.beginPath()
          ctx.arc(0, 0, pinRadius, 0, 2 * Math.PI)
          ctx.fillStyle = stroke
          ctx.fill()
        }
        if (active) {
          ctx.beginPath()
          ctx.arc(0, 0, Math.max(7 / scale, radius) + 2 / scale, 0, 2 * Math.PI)
          ctx.lineWidth = 2 / scale
          ctx.strokeStyle = '#007856'
          ctx.stroke()
        }
        ctx.restore()
      }}
      hitFunc={(ctx, s) => {
        ctx.beginPath()
        ctx.arc(0, 0, Math.max(radius, 5 / scale), 0, 2 * Math.PI)
        ctx.closePath()
        ctx.fillStrokeShape(s)
      }}
      fill={stroke}
    />
  )
})
