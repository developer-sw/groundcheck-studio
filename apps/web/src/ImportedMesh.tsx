import { useEffect, useMemo } from 'react'
import { queryOptions, useQueries } from '@tanstack/react-query'
import { BufferAttribute, BufferGeometry, DoubleSide } from 'three'
import { studioFetch } from './auth'
import { toThree, type Entity, type XYZ } from './model'

interface NativeMesh {
  vertices: XYZ[]
  triangles: XYZ[]
}
interface RenderMesh {
  origin: XYZ
  positions: Float32Array
  indices: Uint32Array
  bottom: number
  top: number
}

function triplets(rows: unknown): rows is XYZ[] {
  return (
    Array.isArray(rows) &&
    rows.length > 0 &&
    rows.every(
      (row) =>
        Array.isArray(row) && row.length === 3 && row.every(Number.isFinite),
    )
  )
}

async function readMesh(
  projectId: string,
  assetId: string,
  signal: AbortSignal,
): Promise<NativeMesh> {
  const response = await studioFetch(
    `/api/v1/projects/${encodeURIComponent(projectId)}/geometry-assets/${encodeURIComponent(assetId)}/content`,
    { signal },
  )
  if (!response.ok) throw new Error('IFC 표시 메시를 불러올 수 없습니다.')
  const data = await response.json()
  if (
    !triplets(data?.vertices) ||
    !triplets(data?.triangles) ||
    !data.triangles.every((triangle: XYZ) =>
      triangle.every(
        (index) =>
          Number.isInteger(index) && index >= 0 && index < data.vertices.length,
      ),
    )
  ) {
    throw new Error('IFC 표시 메시의 좌표 또는 인덱스가 올바르지 않습니다.')
  }
  return data
}

function transformMesh(mesh: NativeMesh, matrix: number[]): RenderMesh {
  if (
    matrix.length !== 16 ||
    !matrix.every(Number.isFinite) ||
    matrix[12] !== 0 ||
    matrix[13] !== 0 ||
    matrix[14] !== 0 ||
    matrix[15] !== 1
  ) {
    throw new Error('IFC 좌표 변환을 적용할 수 없습니다.')
  }
  const projectPoint = ([x, y, z]: XYZ): XYZ =>
    toThree([
      matrix[0] * x + matrix[1] * y + matrix[2] * z + matrix[3],
      matrix[4] * x + matrix[5] * y + matrix[6] * z + matrix[7],
      matrix[8] * x + matrix[9] * y + matrix[10] * z + matrix[11],
    ])
  // Keep GPU vertex buffers local to this object to preserve short edges on large grids.
  const origin = projectPoint(mesh.vertices[0])
  const positions = new Float32Array(mesh.vertices.length * 3)
  let bottom = Infinity,
    top = -Infinity
  mesh.vertices.forEach((vertex, index) => {
    const point = projectPoint(vertex)
    if (!point.every(Number.isFinite))
      throw new Error('IFC 좌표가 화면 범위를 벗어났습니다.')
    for (let axis = 0; axis < 3; axis++)
      positions[3 * index + axis] = point[axis] - origin[axis]
    bottom = Math.min(bottom, point[1])
    top = Math.max(top, point[1])
  })
  return {
    origin,
    positions,
    indices: Uint32Array.from(mesh.triangles.flat()),
    bottom,
    top,
  }
}

export function useImportedMeshes(projectId: string, entities: Entity[]) {
  const targets = useMemo(
    () =>
      entities.flatMap((entity) => {
        const asset = entity.canonical_geometry_asset
        return asset && entity.derived_mesh_asset_id
          ? [
              {
                id: entity.entity_id,
                asset: entity.derived_mesh_asset_id,
                matrix: asset.native_to_local_matrix_row_major,
              },
            ]
          : []
      }),
    [entities],
  )
  const queries = useMemo(
    () =>
      targets.map((target) =>
        queryOptions({
          queryKey: ['geometry-asset', projectId, target.asset],
          queryFn: ({ signal }) => readMesh(projectId, target.asset, signal),
          select: (mesh: NativeMesh) => transformMesh(mesh, target.matrix),
          staleTime: Infinity,
          retry: 1,
        }),
      ),
    [projectId, targets],
  )
  const results = useQueries({ queries })
  const byEntity = new Map<string, RenderMesh>()
  let failed = 0,
    waiting = 0
  results.forEach((result, index) => {
    if (result.isError) failed++
    else if (result.data) byEntity.set(targets[index].id, result.data)
    else waiting++
  })
  return { byEntity, failed, waiting }
}

export function ImportedMesh({
  data,
  color,
}: {
  data: RenderMesh
  color: string
}) {
  const geometry = useMemo(() => {
    const result = new BufferGeometry()
    result.setAttribute('position', new BufferAttribute(data.positions, 3))
    result.setIndex(new BufferAttribute(data.indices, 1))
    result.computeVertexNormals()
    return result
  }, [data])
  useEffect(() => () => geometry.dispose(), [geometry])
  return (
    <mesh geometry={geometry} position={data.origin}>
      <meshStandardMaterial color={color} side={DoubleSide} />
    </mesh>
  )
}
