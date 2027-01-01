import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader, type Studio } from './api'
import { studioFetch } from './auth'

export type Source = Domain['SourceVersion']
export type Result = Domain['ImportResult']
export type Candidate = Domain['ImportCandidate']
export type Job = Domain['Job']
type Locator = { project_id: string }
const uuid = () => crypto.randomUUID()
const extensions: Record<
  string,
  [
    'pdf' | 'dwg' | 'dxf' | 'image' | 'ifc' | 'csv' | 'specialist_result',
    string,
  ]
> = {
  json: ['specialist_result', 'application/json'],
  csv: ['csv', 'text/csv'],
  pdf: ['pdf', 'application/pdf'],
  dwg: ['dwg', 'image/vnd.dwg'],
  dxf: ['dxf', 'image/vnd.dxf'],
  ifc: ['ifc', 'application/x-step'],
  png: ['image', 'image/png'],
  jpg: ['image', 'image/jpeg'],
  jpeg: ['image', 'image/jpeg'],
}
function privateUrl(value: string) {
  const url = new URL(value, location.href)
  if (url.origin !== location.origin)
    throw Error('원본 전송 주소를 확인할 수 없습니다.')
  return url
}
async function binaryError(response: Response) {
  const body = await response.json().catch(() => null)
  throw Error(body?.message ?? `원본 전송 실패 (HTTP ${response.status})`)
}
export async function upload(
  project_id: string,
  file: File,
  synthetic: boolean,
  allowExternalAI?: boolean,
) {
  const ext = file.name.split('.').pop()?.toLowerCase() ?? ''
  const format = extensions[ext]
  if (!format)
    throw Error(
      'PDF, PNG, JPEG, DWG, DXF, IFC, CSV 또는 전문 결과 JSON 파일을 선택하세요.',
    )
  const [kind, mime_type] = format
  const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  const sha256 = Array.from(new Uint8Array(digest), (n) =>
    n.toString(16).padStart(2, '0'),
  ).join('')
  const path = { project_id }
  const session = read(
    await api.POST('/projects/{project_id}/uploads', {
      params: { path, header: uniqueHeader() },
      body: {
        size_bytes: file.size,
        sha256,
        synthetic,
        allow_external_ai: allowExternalAI,
        kind,
        name: file.name,
        mime_type,
      },
    }),
  )
  const saved = await studioFetch(privateUrl(session.upload_url), {
    method: 'PUT',
    headers: { ...uniqueHeader(), 'Content-Type': 'application/octet-stream' },
    body: file,
  })
  if (!saved.ok) await binaryError(saved)
  return read(
    await api.POST('/projects/{project_id}/uploads/finalize', {
      params: { path, header: uniqueHeader() },
      body: { upload_id: session.upload_id, sha256 },
    }),
  )
}
export async function allPages<T>(
  get: (cursor?: string) => Promise<{ items: T[]; next_cursor: string | null }>,
) {
  const items: T[] = [],
    visited = new Set<string>()
  let cursor: string | undefined
  do {
    const page = await get(cursor)
    items.push(...page.items)
    cursor = page.next_cursor ?? undefined
    if (cursor && visited.has(cursor))
      throw Error('중복 페이지 커서를 받았습니다.')
    if (cursor) visited.add(cursor)
  } while (cursor)
  return items
}
export const sources = (path: Locator) =>
  allPages<Source>(async (cursor) =>
    read(
      await api.GET('/projects/{project_id}/sources', {
        params: { path, query: { cursor, limit: 200 } },
      }),
    ),
  )
export const jobs = (path: Locator) =>
  allPages<Job>(async (cursor) =>
    read(
      await api.GET('/projects/{project_id}/jobs', {
        params: { path, query: { cursor, limit: 200 } },
      }),
    ),
  )
export const candidates = (project_id: string, import_result_id: string) =>
  allPages<Candidate>(async (cursor) =>
    read(
      await api.GET(
        '/projects/{project_id}/imports/{import_result_id}/candidates',
        {
          params: {
            path: { project_id, import_result_id },
            query: { cursor, limit: 200 },
          },
        },
      ),
    ),
  )
export async function exactCandidate(
  project_id: string,
  import_result_id: string,
  candidate_id: string,
) {
  const result = read(
    await api.GET(
      '/projects/{project_id}/imports/{import_result_id}/candidates',
      {
        params: {
          path: { project_id, import_result_id },
          query: { candidate_id, limit: 1 },
        },
      },
    ),
  )
  return result.items.find(
    (candidate) => candidate.candidate_id === candidate_id,
  )
}
export const anchor = (project_id: string, evidence_id: string) =>
  api
    .GET('/projects/{project_id}/evidence/{evidence_id}', {
      params: { path: { project_id, evidence_id } },
    })
    .then(read)
export const report = (project_id: string, import_result_id: string) =>
  api
    .GET('/projects/{project_id}/imports/{import_result_id}', {
      params: { path: { project_id, import_result_id } },
    })
    .then(read)
export const startImport = (
  project_id: string,
  source_version_id: string,
  calibration_version_id: string | null = null,
  mapping_profile_id: string | null = null,
  useInstances = false,
  cadBundleId?: string | null,
) =>
  api
    .POST('/projects/{project_id}/imports', {
      params: { path: { project_id }, header: uniqueHeader() },
      body: {
        source_version_id,
        calibration_version_id,
        mapping_profile_id,
        ...(useInstances && cadBundleId ? { cad_bundle_id: cadBundleId } : {}),
        ...(useInstances ? { cad_mode: 'instances' as const } : {}),
      },
    })
    .then(read)
export const cancelJob = (project_id: string, job_id: string) =>
  api
    .POST('/projects/{project_id}/jobs/{job_id}/cancel', {
      params: { path: { project_id, job_id }, header: uniqueHeader() },
      body: { reason: '사용자 취소' },
    })
    .then(read)
export const retryJob = (project_id: string, job_id: string) =>
  api
    .POST('/projects/{project_id}/jobs/{job_id}/retry', {
      params: { path: { project_id, job_id }, header: uniqueHeader() },
    })
    .then(read)
export async function original(project_id: string, source_version_id: string) {
  const link = read(
    await api.GET(
      '/projects/{project_id}/sources/{source_version_id}/download',
      { params: { path: { project_id, source_version_id } } },
    ),
  )
  const response = await studioFetch(privateUrl(link.download_url))
  if (!response.ok) await binaryError(response)
  return new Uint8Array(await response.arrayBuffer())
}
export const postCalibration = (
  project_id: string,
  body: Domain['Calibration'],
) =>
  api
    .POST('/projects/{project_id}/calibrations', {
      params: { path: { project_id }, header: uniqueHeader() },
      body,
    })
    .then(read)
export const getCalibration = (
  project_id: string,
  calibration_version_id: string,
) =>
  api
    .GET('/projects/{project_id}/calibrations/{calibration_version_id}', {
      params: { path: { project_id, calibration_version_id } },
    })
    .then(read)
export const getMapping = (project_id: string, mapping_profile_id: string) =>
  api
    .GET('/projects/{project_id}/mapping-profiles/{mapping_profile_id}', {
      params: { path: { project_id, mapping_profile_id } },
    })
    .then(read)
export async function postMapping(
  project_id: string,
  source: Source,
  result: Result,
  entries: Record<string, string>,
) {
  const id = uuid()
  if (
    source.kind === 'dwg' ||
    source.kind === 'text' ||
    source.kind === 'workshop_note' ||
    source.kind === 'csv' ||
    source.kind === 'specialist_result'
  )
    throw Error('매핑할 수 없는 자료 형식입니다.')
  return read(
    await api.POST('/projects/{project_id}/mapping-profiles', {
      params: { path: { project_id }, header: uniqueHeader() },
      body: {
        mapping_profile_id: id,
        version: id,
        source_kind: source.kind,
        source_version_id: source.source_version_id,
        entries: Object.entries(entries)
          .filter(([, v]) => v)
          .map(([source_path, target_field]) => ({
            source_path,
            target_field,
            source_unit: result.source_unit ?? null,
            target_unit: 'm',
          })),
      },
    }),
  )
}
export async function postCadMapping(
  project_id: string,
  source_version_id: string,
  entries: Domain['MappingProfile']['entries'],
  rows: Domain['MappingProfile']['cad_schedule_rows'],
  decisions?: Domain['HeightZoneDecision'][],
) {
  const id = uuid()
  return read(
    await api.POST('/projects/{project_id}/mapping-profiles', {
      params: { path: { project_id }, header: uniqueHeader() },
      body: {
        source_kind: 'dxf',
        mapping_profile_id: id,
        version: id,
        source_version_id,
        entries,
        cad_schedule_rows: rows,
        height_zone_decisions: decisions,
      },
    }),
  )
}
export const manifest = (
  project_id: string,
  source_manifest_version_id: string,
) =>
  api
    .GET(
      '/projects/{project_id}/source-manifests/{source_manifest_version_id}',
      { params: { path: { project_id, source_manifest_version_id } } },
    )
    .then(read)
export async function pinnedInputs(project_id: string, manifestId: string) {
  const document = await manifest(project_id, manifestId)
  const [calibrations, mappings] = await Promise.all([
    Promise.all(
      document.calibration_version_ids.map((id) =>
        getCalibration(project_id, id),
      ),
    ),
    Promise.all(
      document.mapping_profile_versions
        .filter((id) => id !== 'synthetic_manual_v1')
        .map((id) => getMapping(project_id, id)),
    ),
  ])
  return { document, calibrations, mappings }
}
type PinnedInputs = Awaited<ReturnType<typeof pinnedInputs>>

export function activeCalibration(
  inputs: PinnedInputs | undefined,
  sourceId: string | null,
  page?: number | null,
) {
  const choices = (inputs?.calibrations ?? []).filter(
    (cal) => cal.source_version_id === sourceId,
  )
  if (page != null) return choices.find((cal) => cal.page === page)
  return choices.sort((a, b) => (a.page ?? 0) - (b.page ?? 0))[0]
}

export function isPinned(
  inputs: PinnedInputs | undefined,
  source: Source,
  result: Result | undefined,
) {
  if (
    !inputs ||
    !result ||
    (result.cad_bundle_id &&
      !inputs.document.cad_bundle_ids?.includes(result.cad_bundle_id)) ||
    !inputs.document.source_version_ids.includes(source.source_version_id)
  )
    return false
  const binding = inputs.mappings.find(
    (m) => m.source_version_id === source.source_version_id,
  )
  if (
    (binding?.mapping_profile_id ?? null) !==
    (result.mapping_profile_id ?? null)
  )
    return false
  if (result.calibration_version_id) {
    return inputs.calibrations.some(
      (cal) =>
        cal.source_version_id === source.source_version_id &&
        cal.calibration_version_id === result.calibration_version_id,
    )
  }
  return (
    source.kind === 'pdf' ||
    !activeCalibration(inputs, source.source_version_id)
  )
}

export async function activateManifest(
  snapshot: Studio,
  result: Result,
  kind: Source['kind'],
) {
  const { project_id, branch_id } = snapshot.branch,
    path = { project_id }
  const {
    document: old,
    calibrations,
    mappings,
  } = await pinnedInputs(
    project_id,
    snapshot.context.source_manifest_version_id,
  )
  if (
    result.cad_bundle_id &&
    !old.cad_bundle_ids?.includes(result.cad_bundle_id)
  ) {
    throw Error(
      'CAD 원본·변환 기록에서 이 반입 결과가 참조하는 도면 묶음을 확인하고 활성화하세요.',
    )
  }
  const selected = result.calibration_version_id
    ? (calibrations.find(
        (c) => c.calibration_version_id === result.calibration_version_id,
      ) ?? (await getCalibration(project_id, result.calibration_version_id)))
    : undefined
  const calibration_version_ids = calibrations
    .filter((cal) => {
      if (cal.source_version_id !== result.source_version_id) return true
      // Each PDF sheet has its own drawing frame. Raw evidence carries no sheet transform.
      return kind === 'pdf' && (!selected || cal.page !== selected.page)
    })
    .map((cal) => cal.calibration_version_id)
  if (selected) calibration_version_ids.push(selected.calibration_version_id)
  const previousMappings = new Set(
    mappings
      .filter((m) => m.source_version_id === result.source_version_id)
      .map((m) => m.mapping_profile_id),
  )
  const mapping_profile_versions = old.mapping_profile_versions.filter(
    (id) => !previousMappings.has(id),
  )
  if (
    result.mapping_profile_id &&
    !mapping_profile_versions.includes(result.mapping_profile_id)
  )
    mapping_profile_versions.push(result.mapping_profile_id)
  const manifestDoc = read(
    await api.POST('/projects/{project_id}/source-manifests', {
      params: { path, header: uniqueHeader() },
      body: {
        ...old,
        source_manifest_version_id: uuid(),
        source_version_ids: [
          ...new Set([...old.source_version_ids, result.source_version_id]),
        ],
        calibration_version_ids,
        mapping_profile_versions,
      },
    }),
  )
  const { context } = snapshot
  return read(
    await api.PUT('/projects/{project_id}/branches/{branch_id}/context', {
      params: {
        path: { project_id, branch_id },
        header: { ...uniqueHeader(), 'If-Match': snapshot.etag },
      },
      body: {
        base_review_context_id: context.review_context_id,
        scene_revision_id: context.scene_revision_id,
        requirement_set_version_id: context.requirement_set_version_id,
        rule_pack_version_id: context.rule_pack_version_id,
        catalog_version_id: context.catalog_version_id,
        analysis_profile_version_id: context.analysis_profile_version_id,
        source_manifest_version_id: manifestDoc.source_manifest_version_id,
      },
    }),
  )
}
export async function prepareImport(
  snapshot: Studio,
  import_result_id: string,
  selected_candidate_ids: string[],
) {
  const { project_id, branch_id } = snapshot.branch
  const change = read(
    await api.POST(
      '/projects/{project_id}/imports/{import_result_id}/change-sets',
      {
        params: {
          path: { project_id, import_result_id },
          header: uniqueHeader(),
        },
        body: {
          import_result_id,
          base_review_context_id: snapshot.context.review_context_id,
          selected_candidate_ids,
        },
      },
    ),
  )
  const path = { project_id, branch_id, change_set_id: change.change_set_id }
  const preview = read(
    await api.POST(
      '/projects/{project_id}/change-sets/{change_set_id}/preview',
      { params: { path, header: uniqueHeader() } },
    ),
  )
  if (preview.blocking_errors.length)
    throw Error(preview.blocking_errors.join(' · '))
  const scene = read(
    await api.GET('/projects/{project_id}/scenes/{scene_revision_id}', {
      params: {
        path: {
          project_id,
          scene_revision_id: preview.candidate_scene_revision_id,
        },
      },
    }),
  )
  const changed = new Set(preview.changed_entity_ids)
  return {
    preview,
    proposed: scene.entities.filter((e) => changed.has(e.entity_id)),
    path,
    etag: snapshot.etag,
    applyKey: uniqueHeader(),
    change,
  }
}
export type Prepared = Awaited<ReturnType<typeof prepareImport>>
export async function applyImport({ path, preview, etag, applyKey }: Prepared) {
  const apply = () =>
    api.POST(
      '/projects/{project_id}/branches/{branch_id}/change-sets/{change_set_id}/apply',
      {
        params: { path, header: { ...applyKey, 'If-Match': etag } },
        body: {
          preview_id: preview.preview_id,
          base_review_context_id: preview.base_review_context_id,
          payload_sha256: preview.payload_sha256,
          candidate_sha256: preview.candidate_sha256,
          acknowledged_finding_ids: [],
        },
      },
    )
  return read(
    await apply().catch((error) => {
      if (error instanceof TypeError) return apply()
      throw error
    }),
  )
}
