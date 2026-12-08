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
type Placement = { source: string; transform: number[]; primary: boolean }
type Bundle = Domain['CadBundle']
type DefinitionSet = Domain['CadDefinitionSet']

export const fetchCadBundle = (project_id: string, bundle_id: string) =>
  api
    .GET('/projects/{project_id}/cad/bundles/{bundle_id}', {
      params: { path: { project_id, bundle_id } },
    })
    .then(read)

function compose(a: number[], b: number[]) {
  return [
    a[0] * b[0] + a[1] * b[3],
    a[0] * b[1] + a[1] * b[4],
    a[0] * b[2] + a[1] * b[5] + a[2],
    a[3] * b[0] + a[4] * b[3],
    a[3] * b[1] + a[4] * b[4],
    a[3] * b[2] + a[4] * b[5] + a[5],
  ]
}

function placements(bundles: Bundle[]) {
  const result = new Map<string, Placement>()
  let limited = false
  let pendingRegistration = false
  for (const bundle of bundles) {
    const model = bundle.placements.filter((p) => p.space === 'model')
    pendingRegistration ||= model.some((p) => p.status !== 'resolved')
    const children = new Set(model.map((p) => p.target_source_version_id))
    const roots = bundle.drawings.filter(
      (d) => !children.has(d.source_version_id),
    )
    let visits = 0
    const edges = new Map<string, typeof model>()
    for (const ref of model) {
      const key = ref.owner_source_version_id
      if (!edges.has(key)) edges.set(key, [])
      edges.get(key)!.push(ref)
    }
    function visit(owner: string, ancestors: Set<string>, parent?: Placement) {
      if (ancestors.has(owner) || ancestors.size >= 16 || visits >= 30000) {
        limited = true
        return
      }
      const path = new Set(ancestors).add(owner)
      for (const ref of edges.get(owner) ?? []) {
        if (
          ref.status !== 'resolved' ||
          !ref.target_source_version_id ||
          !ref.display_transform ||
          (parent && ref.xref_mode === 'overlay')
        )
          continue
        if (++visits > 30000) {
          limited = true
          return
        }
        const source = ref.target_source_version_id,
          m = ref.transform
        const t = parent
          ? compose(parent.transform, [m[0], m[4], m[12], m[1], m[5], m[13]])
          : ref.display_transform
        // Independent fits of the same common background can differ by floating point
        // roundoff. Keep different native placements, including separate translations.
        const displayKey = t.map((x, i) => {
          const precision = i === 2 || i === 5 ? 1e-10 : 1e-15
          return Math.round(x / precision) * precision
        })
        const key = JSON.stringify([source, m, displayKey])
        const placement = {
          source,
          transform: t,
          primary: (parent?.primary ?? true) && !ref.calibration_version_id,
        }
        if (!result.has(key) || placement.primary) result.set(key, placement)
        visit(source, path, placement)
      }
    }
    for (const r of roots) visit(r.source_version_id, new Set())
  }
  return { items: [...result.values()], limited, pendingRegistration }
}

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
      if (!bySource.has(ref.source_version_id))
        bySource.set(ref.source_version_id, new Set())
      bySource
        .get(ref.source_version_id)!
        .add(JSON.stringify([ref.insert_handle, ref.transform]))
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
  const ids = [...new Set(placementsToDraw.items.map((p) => p.source))]
  const assets = useQueries({
    queries: ids.map((source_id) => ({
      queryKey: ['cad-definitions', projectId, source_id],
      queryFn: () =>
        api
          .GET('/projects/{project_id}/sources/{source_id}/cad-definitions', {
            params: { path: { project_id: projectId, source_id } },
          })
          .then(read),
      staleTime: Infinity,
    })),
  })
  const assetVersion = assets.map((q) => q.dataUpdatedAt).join(',')
  const error = [...bundles, ...assets].some((q) => q.isError)
  return useMemo(() => {
    const paths: XY[][] = []
    const layers = new Map(
      assets.flatMap((q) =>
        q.data ? [[q.data.source_version_id, q.data] as const] : [],
      ),
    )
    let limited = placementsToDraw.limited
    let points = 0
    for (const p of placementsToDraw.items) {
      const definitions = layers.get(p.source)
      if (!definitions) continue
      const layer = drawing(
        definitions,
        p.primary ? promoted.get(p.source) : undefined,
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
