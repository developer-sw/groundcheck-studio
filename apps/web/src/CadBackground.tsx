import { definitionKey, definitionQueries, definitions } from './cadEdition'
import { placements } from './cadPlacements'
import { useEffect, useMemo } from 'react'
import { useQueries } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { Shape } from 'react-konva'
import { BufferAttribute, BufferGeometry } from 'three'
import { api, read } from './api'
import { visitCadPaths } from './cadDisplayPaths'
import type { Entity, XY } from './model'

type Props = {
  projectId: string
  bundleIds: string[]
  origin: XY
  entities: Entity[]
}
type DefinitionSet = Domain['CadDefinitionSet']

export const fetchCadBundle = (project_id: string, bundle_id: string) =>
  api
    .GET('/projects/{project_id}/cad/bundles/{bundle_id}', {
      params: { path: { project_id, bundle_id } },
    })
    .then(read)

type Paths = { paths: XY[][]; limited: boolean; filterKey: string }
const cache = new WeakMap<
  DefinitionSet,
  { complete?: Paths; filtered?: Paths }
>()
function drawing(set: DefinitionSet, promoted?: Set<string>) {
  const filterKey = promoted ? [...promoted].sort().join('|') : ''
  const entry = cache.get(set) ?? {}
  const slot = filterKey ? 'filtered' : 'complete'
  const cached = entry[slot]
  if (cached?.filterKey === filterKey) return cached
  const defs = new Map(set.definitions.map((d) => [d.definition_id, d]))
  const model = defs.get(set.model_definition_id ?? 'model'),
    paths: XY[][] = []
  const stats =
    model &&
    visitCadPaths(
      defs,
      promoted
        ? {
            ...model,
            placements: model.placements.filter(
              (ref) =>
                !promoted.has(JSON.stringify([ref.handle, ref.transform])),
            ),
          }
        : model,
      (points) => {
        if (points.length > 1) paths.push(points.map(([x, y]) => [x, y]))
      },
      { placements: 30000, points: 1000000 },
    )
  const data = { paths, limited: !!stats?.limited, filterKey }
  entry[slot] = data
  cache.set(set, entry)
  return data
}

function useBackground({ projectId, bundleIds, origin, entities }: Props) {
  const promoted = useMemo(() => {
    const bySource = new Map<string, Set<string>>()
    for (const e of entities) {
      const ref = e.cad_instance
      if (!ref) continue
      const key = definitionKey(ref)
      if (!bySource.has(key)) bySource.set(key, new Set())
      bySource.get(key)!.add(JSON.stringify([ref.insert_handle, ref.transform]))
    }
    return bySource
  }, [entities])
  const bundles = useQueries({
    queries: bundleIds.map((id) => ({
      queryKey: ['cad-bundle', projectId, id],
      queryFn: () => fetchCadBundle(projectId, id),
      staleTime: Infinity,
    })),
  })
  const bundleVersion = bundles.map((q) => q.dataUpdatedAt).join(',')
  const placementsToDraw = useMemo(
    () => placements(bundles.flatMap((q) => (q.data ? [q.data] : []))),
    [projectId, bundleIds.join(','), bundleVersion],
  )
  const ids = definitionQueries(
    placementsToDraw.items.map((p) => ({
      source_version_id: p.source,
      reader_version: p.reader,
    })),
  )
  const assets = useQueries({
    queries: ids.map((ref) => definitions(projectId, ref)),
  })
  const assetVersion = assets.map((q) => q.dataUpdatedAt).join(',')
  const error = [...bundles, ...assets].some((q) => q.isError)
  return useMemo(() => {
    const paths: XY[][] = []
    const layers = new Map(
      assets.flatMap((q, i) =>
        q.data ? [[definitionKey(ids[i]), q.data] as const] : [],
      ),
    )
    let limited = placementsToDraw.limited
    let points = 0
    for (const p of placementsToDraw.items) {
      const key = definitionKey({
        source_version_id: p.source,
        reader_version: p.reader,
      })
      const definitions = layers.get(key)
      if (!definitions) continue
      const layer = drawing(
        definitions,
        p.primary ? promoted.get(key) : undefined,
      )
      limited ||= layer.limited
      const [a, b, c, d, e, f] = p.transform
      for (const line of layer.paths) {
        points += line.length
        if (points > 1500000) {
          limited = true
          break
        }
        paths.push(
          line.map(([x, y]) => [
            a * x + b * y + c - origin[0],
            d * x + e * y + f - origin[1],
          ]),
        )
      }
    }
    const message = error
      ? '도면 배경을 읽지 못했습니다.'
      : placementsToDraw.editionConflict
        ? '같은 위치의 참조에 서로 다른 판독 판본이 연결되어 해당 배경을 보류했습니다.'
        : limited
          ? '표시 한도에 도달해 도면 배경의 일부만 표시합니다.'
          : placementsToDraw.pendingRegistration
            ? '정합을 확인한 외부참조만 배경에 표시합니다.'
            : ''
    return { paths, limited, message }
  }, [assetVersion, placementsToDraw, promoted, origin[0], origin[1], error])
}

export function PlanCadBackground(
  props: Props & { scale: number; onStatus: (message: string) => void },
) {
  const { paths, limited, message } = useBackground(props)
  useEffect(() => props.onStatus(message), [props.onStatus, message])
  const shape = useMemo(() => {
    const ink = new Path2D()
    for (const line of paths) {
      ink.moveTo(line[0][0], -line[0][1])
      for (let i = 1; i < line.length; i++) ink.lineTo(line[i][0], -line[i][1])
    }
    return ink
  }, [paths])
  return (
    <Shape
      listening={false}
      sceneFunc={(context) => {
        const ctx = context._context
        ctx.save()
        ctx.lineWidth = 0.7 / props.scale
        ctx.strokeStyle = '#a1a9b0'
        ctx.stroke(shape)
        ctx.restore()
      }}
      name={limited ? 'cad-background-partial' : 'cad-background'}
    />
  )
}

export function ModelCadBackground(props: Props) {
  const { paths } = useBackground(props)
  const geometry = useMemo(() => {
    const lineCount = paths.reduce(
      (n, line) => n + Math.max(0, line.length - 1),
      0,
    )
    const data = new Float32Array(lineCount * 6)
    let pos = 0
    for (const line of paths)
      for (let i = 1; i < line.length; i++) {
        const a = line[i - 1],
          b = line[i]
        data[pos++] = a[0]
        data[pos++] = 0
        data[pos++] = -a[1]
        data[pos++] = b[0]
        data[pos++] = 0
        data[pos++] = -b[1]
      }
    const g = new BufferGeometry()
    g.setAttribute('position', new BufferAttribute(data, 3))
    return g
  }, [paths])
  useEffect(() => () => geometry.dispose(), [geometry])
  return paths.length ? (
    <lineSegments geometry={geometry} raycast={() => {}}>
      <lineBasicMaterial color="#a1a9b0" depthWrite={false} />
    </lineSegments>
  ) : null
}
