import { instanceReader } from './cadEdition'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { loadStudio, type Studio } from './api'
import * as sourceApi from './sourceApi'
import { isActive, nextStatus } from './jobStatus'
import { Brand, projectURL, roles } from './Projects'
import { CadMappingPanel, CadSchedule } from './CadMappingPanel'
import {
  CadBuildingReview,
  CandidateLabel,
  candidateReason,
} from './CadBuildingReview'
import { CadBundlePanel } from './CadBundlePanel'
import { ArchivedClosure, BuildingBatch } from './BuildingBatch'
import { CalibrationForm } from './CalibrationForm'
import { GeometryPreview } from './CalibrationPreview'
import { sceneURL } from './SceneArchive'
import { DrawingSource } from './DrawingSource'
import { DocumentSource } from './DocumentSource'
import { kinds, type XY } from './model'
import './sources.css'
import { SpecialistDocument } from './SpecialistDocument'

export function sourcesURL(
  project: string,
  source?: string | null,
  evidence?: string | null,
  job?: string | null,
) {
  const params = new URLSearchParams({ project, view: 'sources' })
  if (source) params.set('source', source)
  if (evidence) params.set('evidence', evidence)
  if (job) params.set('job', job)
  return '?' + params
}
const stateLabels = {
  queued: '대기',
  running: '처리 중',
  succeeded: '완료',
  failed: '실패',
  cancelled: '취소',
}
const reportLabels = {
  ready: '검수 가능',
  needs_review: '검수 필요',
  partial: '부분 성공',
  failed: '실패',
}
const sourcePolicies = {
  synthetic_only: '합성 자료만 허용',
  external_ai_disabled: '외부 AI 사용 안 함',
  external_ai_allowed: '외부 AI 사용 허용',
}
type Task = (work: () => Promise<void>) => void
type Source = sourceApi.Source
type Result = sourceApi.Result
type Candidate = sourceApi.Candidate
function jobURL(p: string, j: sourceApi.Job, s: string) {
  return sourcesURL(p, s, null, j.job_id)
}
function downloadable(bytes: Uint8Array, source: Source) {
  const url = URL.createObjectURL(
    new Blob([new Uint8Array(bytes)], { type: source.mime_type }),
  )
  const link = document.createElement('a')
  link.href = url
  link.download = source.name
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}

export function SourcesScreen({ projectId }: { projectId: string }) {
  const params = new URLSearchParams(location.search),
    path = { project_id: projectId }
  const requested = params.get('source'),
    requestedJob = params.get('job'),
    requestedEvidence = params.get('evidence')
  const client = useQueryClient()
  const studio = useQuery({
    queryKey: ['studio', projectId, 'branch_main'],
    queryFn: () => loadStudio(projectId),
    retry: false,
  })
  const library = useQuery({
    queryKey: ['sources', projectId],
    queryFn: () => sourceApi.sources(path),
    retry: false,
  })
  const jobList = useQuery({
    queryKey: ['import-jobs', projectId],
    queryFn: () => sourceApi.jobs(path),
    retry: false,
    refetchInterval: (q) =>
      q.state.data && q.state.data.filter(isActive).length > 1
        ? 900
        : false,
  })
  // Avoid re-reading every page while watching a single import. A manual
  // refresh, retry or cancellation supersedes any pending response.
  const pendingJobs = jobList.data?.filter(isActive)
  const pending = pendingJobs?.length === 1 ? pendingJobs[0] : undefined
  const status = useQuery({
    queryKey: ['import-status', projectId, pending?.job_id, pending?.attempt],
    enabled: !!pending,
    gcTime: 0,
    queryFn: ({ signal }) => nextStatus(projectId, pending!.job_id, signal),
    refetchInterval: 150,
  })
  useEffect(() => {
    const latest = status.data
    if (!pending || !latest || latest.attempt < pending.attempt) return
    client.setQueryData<sourceApi.Job[]>(['import-jobs', projectId], (items) =>
      items?.map((item) => (item === pending ? latest : item)),
    )
  }, [client, projectId, pending, status.data])
  const opening = useQuery({
    queryKey: ['evidence-anchor', projectId, requestedEvidence],
    queryFn: () => sourceApi.anchor(projectId, requestedEvidence!),
    enabled: !!requestedEvidence,
    retry: false,
  })
  const sourceId = opening.data?.source_version_id ?? requested
  const source = library.data?.find((s) => s.source_version_id === sourceId)
  const manifestId = studio.data?.context.source_manifest_version_id
  const inputs = useQuery({
    queryKey: ['manifest-inputs', projectId, manifestId],
    queryFn: () => sourceApi.pinnedInputs(projectId, manifestId!),
    enabled: !!manifestId,
    retry: false,
  })
  const activeCal =
    sourceApi.activeCalibration(
      inputs.data,
      sourceId,
      source?.kind === 'pdf' ? opening.data?.page : undefined,
    )?.calibration_version_id ?? null
  const activeMapping =
    inputs.data?.mappings.find((v) => v.source_version_id === sourceId)
      ?.mapping_profile_id ?? null
  const history = (jobList.data ?? [])
    .filter((j) => j.source_version_id === sourceId)
    .sort((a, b) => (b.adapter_version ?? 1) - (a.adapter_version ?? 1))
  const job =
    history.find(
      (j) => j.job_id === (requestedJob ?? opening.data?.import_result_id),
    ) ??
    (requestedJob || opening.data?.import_result_id
      ? undefined
      : (history.find(
          (j) =>
            (j.calibration_version_id ?? null) === activeCal &&
            (j.mapping_profile_id ?? null) === activeMapping,
        ) ?? history[0]))
  const resultId =
    opening.data?.import_result_id ??
    (job?.status === 'succeeded' ? job.result_id : null)
  const parsed = useQuery({
    queryKey: ['import', projectId, resultId],
    queryFn: () => sourceApi.report(projectId, resultId!),
    enabled: !!resultId,
    retry: false,
  })
  const [loadCadSiblings, setLoadCadSiblings] = useState(false)
  const anchorCandidate = opening.data?.candidate_id
  const cadFocus =
    !!anchorCandidate && instanceReader(parsed.data?.adapter_version)
  const exact = useQuery({
    queryKey: ['evidence-candidate', projectId, resultId, anchorCandidate],
    queryFn: () =>
      sourceApi.exactCandidate(projectId, resultId!, anchorCandidate!),
    enabled: !!resultId && cadFocus,
    retry: false,
    staleTime: Infinity,
  })
  const items = useQuery({
    queryKey: ['candidates', projectId, resultId],
    queryFn: () => sourceApi.candidates(projectId, resultId!),
    enabled:
      !!resultId &&
      (!!parsed.data || !requestedEvidence) &&
      (!cadFocus || loadCadSiblings),
    retry: false,
  })
  const active = useRef(false)
  const [synthetic, setSynthetic] = useState(false),
    [allowExternalAI, setAllowExternalAI] = useState(false),
    [file, setFile] = useState<File | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('')
  const [instanceMode, setInstanceMode] = useState(false)
  const [sourceModeOverride, setSourceModeOverride] = useState<boolean | null>(
    null,
  )
  const [newBundle, setNewBundle] = useState<string | null>(null)
  const resolvedBundle = newBundle ?? parsed.data?.cad_bundle_id ?? ''
  const sourceUsesInstances =
    sourceModeOverride ?? instanceReader(job?.adapter_version)
  const privateCadFile =
    !!file &&
    (file.name.toLowerCase().endsWith('.dwg') ||
      (file.name.toLowerCase().endsWith('.dxf') && instanceMode))
  const canWrite =
    !!studio.data &&
    !studio.data.project.archived &&
    ['owner', 'editor'].includes(studio.data.membership.role)
  const task: Task = async (work) => {
    if (active.current) return
    active.current = true
    setBusy(true)
    setError('')
    try {
      await work()
    } catch (e) {
      setError(e instanceof Error ? e.message : '자료 작업 실패')
      await Promise.all([
        studio.refetch(),
        library.refetch(),
        jobList.refetch(),
      ])
    } finally {
      active.current = false
      setBusy(false)
    }
  }
  const queryError =
    studio.error ??
    library.error ??
    jobList.error ??
    status.error ??
    opening.error ??
    inputs.error ??
    parsed.error ??
    items.error ??
    exact.error
  const openJob = (j: sourceApi.Job, id: string) => {
    location.assign(jobURL(projectId, j, id))
  }
  return (
    <>
      <Brand>
        <a className="back-projects" href={projectURL(projectId)}>
          배치 스튜디오
        </a>
      </Brand>
      <main className="sources-screen">
        <div className="project-heading">
          <div>
            <div className="project-path">
              프로젝트 <span>/</span> {studio.data?.project.name ?? projectId}
            </div>
            <h1>자료 반입 및 검수</h1>
          </div>
          {studio.data && (
            <span className="branch">
              {roles[studio.data.membership.role]} ·{' '}
              {sourcePolicies[studio.data.project.data_policy]}
            </span>
          )}
        </div>
        {(error || queryError) && (
          <div role="alert" className="alert">
            {error || queryError?.message}
            <button
              onClick={() => {
                setError('')
                void client.invalidateQueries()
              }}
            >
              다시 조회
            </button>
          </div>
        )}
        <div className="source-layout">
          <aside className="source-bank">
            <h2>프로젝트 원본</h2>
            {canWrite && (
              <form
                className="source-upload"
                onSubmit={(e) => {
                  e.preventDefault()
                  if (file)
                    task(async () => {
                      const saved = await sourceApi.upload(
                        projectId,
                        file,
                        synthetic,
                        studio.data?.project.data_policy ===
                          'external_ai_allowed'
                          ? !privateCadFile && allowExternalAI
                          : undefined,
                      )
                      await library.refetch()
                      if (
                        saved.kind === 'specialist_result' ||
                        saved.kind === 'dwg'
                      ) {
                        location.assign(
                          sourcesURL(projectId, saved.source_version_id),
                        )
                        return
                      }
                      const j = await sourceApi.startImport(
                        projectId,
                        saved.source_version_id,
                        sourceApi.activeCalibration(
                          inputs.data,
                          saved.source_version_id,
                        )?.calibration_version_id ?? null,
                        inputs.data?.mappings.find(
                          (v) =>
                            v.source_version_id === saved.source_version_id,
                        )?.mapping_profile_id ?? null,
                        saved.kind === 'dxf' && instanceMode,
                      )
                      openJob(j, saved.source_version_id)
                    })
                }}
              >
                <label>
                  원본 파일
                  <input
                    aria-label="원본 파일"
                    type="file"
                    accept=".pdf,.png,.jpg,.jpeg,.dwg,.dxf,.ifc,.json,.csv"
                    onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                  />
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={synthetic}
                    onChange={(e) => setSynthetic(e.target.checked)}
                  />{' '}
                  합성 시연 자료
                </label>
                {studio.data?.project.data_policy === 'external_ai_allowed' &&
                  !privateCadFile && (
                    <label>
                      <input
                        type="checkbox"
                        checked={allowExternalAI}
                        onChange={(e) => setAllowExternalAI(e.target.checked)}
                      />{' '}
                      이 원본 버전의 외부 AI 전송 허용
                    </label>
                  )}
                {file?.name.toLowerCase().endsWith('.dxf') && (
                  <label>
                    <input
                      type="checkbox"
                      checked={instanceMode}
                      onChange={(e) => setInstanceMode(e.target.checked)}
                    />
                    반복 CAD 블록을 인스턴스로 반입
                  </label>
                )}
                {file?.name.toLowerCase().endsWith('.dwg') && (
                  <small>
                    DWG 원본을 보관한 후 로컬 변환한 DXF 버전을 연결하세요.
                  </small>
                )}
                <button className="action primary" disabled={busy || !file}>
                  {file?.name.toLowerCase().endsWith('.dwg')
                    ? 'DWG 원본 보관'
                    : '업로드 및 반입'}
                </button>
              </form>
            )}
            <nav aria-label="원본 버전 목록">
              {(library.data ?? []).map((s) => (
                <a
                  href={sourcesURL(projectId, s.source_version_id)}
                  key={s.source_version_id}
                  aria-current={
                    s.source_version_id === sourceId ? 'page' : undefined
                  }
                >
                  <strong>{s.name}</strong>
                  <small>
                    {s.kind.toUpperCase()} · {s.revision_label} ·{' '}
                    {s.synthetic ? '합성' : '업로드 자료'}
                  </small>
                </a>
              ))}
            </nav>
          </aside>
          <div className="source-content">
            <CadBundlePanel projectId={projectId} canWrite={canWrite} />
            {!source && (
              <section>
                <h2>
                  {library.isLoading || opening.isLoading
                    ? '원본을 불러오는 중'
                    : sourceId
                      ? '이 프로젝트에서 해당 원본 버전을 찾을 수 없습니다'
                      : '원본을 선택하세요'}
                </h2>
              </section>
            )}
            {source && (
              <section className="source-card">
                <div className="source-toolbar">
                  <div>
                    <h2>{source.name}</h2>
                    <small>
                      {source.kind.toUpperCase()} · {source.revision_label} ·{' '}
                      {source.synthetic ? '합성 자료' : '업로드 자료'}
                    </small>
                  </div>
                  <button
                    className="action"
                    onClick={() =>
                      task(async () => {
                        downloadable(
                          await sourceApi.original(projectId, sourceId!),
                          source,
                        )
                      })
                    }
                  >
                    원본 다운로드
                  </button>
                </div>
                <details>
                  <summary>파일 버전과 무결성</summary>
                  <dl>
                    <dt>원본 버전</dt>
                    <dd>{source.source_version_id}</dd>
                    <dt>SHA-256</dt>
                    <dd>{source.sha256}</dd>
                    <dt>사용 정책</dt>
                    <dd>
                      {source.data_policy
                        ? sourcePolicies[source.data_policy]
                        : '초기 합성 자료'}
                    </dd>
                    <dt>크기</dt>
                    <dd>{source.size_bytes ?? '미기록'} B</dd>
                  </dl>
                </details>
                {canWrite && source.kind === 'dxf' && (
                  <label>
                    <input
                      type="checkbox"
                      checked={sourceUsesInstances}
                      onChange={(e) => setSourceModeOverride(e.target.checked)}
                    />
                    다시 반입할 때 CAD 인스턴스 사용
                  </label>
                )}
                {canWrite &&
                  source.kind === 'dxf' &&
                  sourceUsesInstances &&
                  !!inputs.data?.document.cad_bundle_ids?.length && (
                    <label>
                      반입에 사용할 도면 묶음
                      <select
                        value={resolvedBundle}
                        onChange={(e) => setNewBundle(e.target.value)}
                      >
                        <option value="">단일 원본</option>
                        {Array.from(
                          new Set([
                            ...(inputs.data.document.cad_bundle_ids ?? []),
                            ...(parsed.data?.cad_bundle_id
                              ? [parsed.data.cad_bundle_id]
                              : []),
                          ]),
                        ).map((id) => (
                          <option value={id} key={id}>
                            {id}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                {canWrite &&
                  ['pdf', 'dxf', 'ifc', 'image', 'csv'].includes(
                    source.kind,
                  ) && (
                    <button
                      className="action"
                      disabled={
                        busy ||
                        job?.status === 'queued' ||
                        job?.status === 'running'
                      }
                      onClick={() =>
                        task(async () =>
                          openJob(
                            await sourceApi.startImport(
                              projectId,
                              source.source_version_id,
                              activeCal,
                              activeMapping,
                              source.kind === 'dxf' && sourceUsesInstances,
                              resolvedBundle,
                            ),
                            source.source_version_id,
                          ),
                        )
                      }
                    >
                      새 반입 작업
                    </button>
                  )}
                {!!history.length && (
                  <label>
                    반입 작업
                    <select
                      aria-label="반입 작업 선택"
                      value={job?.job_id ?? ''}
                      onChange={(e) =>
                        location.assign(
                          sourcesURL(
                            projectId,
                            source.source_version_id,
                            null,
                            e.target.value,
                          ),
                        )
                      }
                    >
                      {history.map((j) => (
                        <option key={j.job_id} value={j.job_id}>
                          {stateLabels[j.status]} · 파서 v
                          {j.adapter_version ?? 1} · {j.job_id}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {job && (
                  <div
                    className="source-job"
                    role="status"
                    data-testid="import-job"
                    data-status={job.status}
                  >
                    <b>{stateLabels[job.status]}</b> {job.progress_stage} · 시도{' '}
                    {job.attempt} {job.error_code}
                    {canWrite && ['queued', 'running'].includes(job.status) && (
                      <button
                        disabled={busy}
                        onClick={() =>
                          task(async () => {
                            await sourceApi.cancelJob(projectId, job.job_id)
                            await jobList.refetch()
                          })
                        }
                      >
                        작업 취소
                      </button>
                    )}
                    {canWrite &&
                      ['cancelled', 'failed'].includes(job.status) && (
                        <button
                          disabled={busy}
                          onClick={() =>
                            task(async () => {
                              await sourceApi.retryJob(projectId, job.job_id)
                              await jobList.refetch()
                            })
                          }
                        >
                          재시도
                        </button>
                      )}
                  </div>
                )}
              </section>
            )}
            {source && studio.data && (
              <Review
                key={source.source_version_id + ':' + (resultId ?? '')}
                source={source}
                result={parsed.data}
                candidates={items.data ?? (exact.data ? [exact.data] : [])}
                singleEvidence={cadFocus && !items.data}
                onLoadRelated={() => setLoadCadSiblings(true)}
                relatedLoading={items.isFetching}
                snapshot={studio.data}
                canWrite={canWrite}
                initialAnchor={opening.data}
                task={task}
                busy={busy}
                openJob={(j) => openJob(j, source.source_version_id)}
                refresh={async () => {
                  await studio.refetch()
                }}
              />
            )}
          </div>
        </div>
      </main>
    </>
  )
}

function ScenePropertyExcerpt({
  bytes,
  entityId,
  propertyKey,
}: {
  bytes: Uint8Array
  entityId: string
  propertyKey: string
}) {
  const excerpt = useMemo(() => {
    try {
      const file: unknown = JSON.parse(new TextDecoder().decode(bytes))
      if (
        !file ||
        typeof file !== 'object' ||
        !('entities' in file) ||
        !Array.isArray(file.entities)
      )
        return null
      const i = file.entities.findIndex((e) => e?.entity_id === entityId),
        entity = file.entities[i]
      if (!Array.isArray(entity?.properties)) return null
      const j = entity.properties.findIndex(
          (p: { key?: string } | null) => p?.key === propertyKey,
        ),
        property = entity.properties[j]
      return property
        ? {
            pointer: '/entities/' + i + '/properties/' + j,
            value: property.value,
            unit: property.unit,
          }
        : null
    } catch {
      return null
    }
  }, [bytes, entityId, propertyKey])
  if (!excerpt)
    return <p>이 원본 JSON에서 지정한 객체 속성을 찾을 수 없습니다.</p>
  return (
    <section
      data-testid="source-property"
      data-entity-id={entityId}
      data-property-key={propertyKey}
      data-source-pointer={excerpt.pointer}
    >
      <p>
        원본 객체 <code>{entityId}</code> · <b>{propertyKey}</b> ·{' '}
        {excerpt.value === null ? '미확인' : String(excerpt.value)}{' '}
        {excerpt.unit ?? ''}
      </p>
      <code>{excerpt.pointer}</code>
    </section>
  )
}

function JsonRecord({
  bytes,
  pointer,
}: {
  bytes: Uint8Array
  pointer: string
}) {
  const record = useMemo(() => {
    try {
      let at: unknown = JSON.parse(
        new TextDecoder('utf-8', { fatal: true }).decode(bytes),
      )
      for (const token of pointer.slice(1).split('/')) {
        const key = token.replace(/~1/g, '/').replace(/~0/g, '~')
        if (at === null || typeof at !== 'object' || !Object.hasOwn(at, key))
          return undefined
        at = (at as Record<string, unknown>)[key]
      }
      return typeof at === 'string' ? at : JSON.stringify(at, null, 2)
    } catch {
      return undefined
    }
  }, [bytes, pointer])
  return record === undefined ? (
    <p role="alert">지정된 근거 경로가 원본 JSON에 없습니다.</p>
  ) : (
    <section data-testid="source-json-record" data-record={pointer}>
      <h4>원본 레코드</h4>
      <pre>{record}</pre>
    </section>
  )
}
function Review({
  source,
  result,
  candidates,
  singleEvidence,
  onLoadRelated,
  relatedLoading,
  snapshot,
  canWrite,
  initialAnchor,
  task,
  busy,
  openJob,
  refresh,
}: {
  source: Source
  result?: Result
  candidates: Candidate[]
  singleEvidence: boolean
  onLoadRelated: () => void
  relatedLoading: boolean
  snapshot: Studio
  canWrite: boolean
  initialAnchor?: Domain['EvidenceAnchor']
  task: Task
  busy: boolean
  openJob: (job: sourceApi.Job) => void
  refresh: () => Promise<void>
}) {
  const pid = snapshot.project.project_id
  const [focus, setFocus] = useState<string | null>(null),
    [checked, setChecked] = useState<string[]>([]),
    [mappingEdits, setMapping] = useState<Record<string, string>>({}),
    [prepared, setPrepared] = useState<sourceApi.Prepared | null>(null),
    [receipt, setReceipt] = useState<{
      value: Domain['CommandReceipt']
      entityId: string
    } | null>(null)
  const [picker, setPicker] = useState<((p: XY, page: number) => void) | null>(
    null,
  )
  const [displayPage, setDisplayPage] = useState(1)
  const cadMode =
    source.kind === 'dxf' && instanceReader(result?.adapter_version)
  const [filters, setFilters] = useState({ layer: '', block: '', kind: '' })
  const [page, setPage] = useState(0)
  const filtered = useMemo(
    () =>
      !cadMode
        ? candidates
        : candidates.filter(
            (c) =>
              (!filters.layer || c.feature?.layer === filters.layer) &&
              (!filters.block ||
                c.feature?.attributes.block_name === filters.block) &&
              (!filters.kind || c.entity?.kind === filters.kind),
          ),
    [cadMode, candidates, filters],
  )
  const pageSize = 100
  const shownCandidates = cadMode
    ? filtered.slice(page * pageSize, (page + 1) * pageSize)
    : filtered
  const selected = candidates.find(
    (c) => c.candidate_id === (focus ?? initialAnchor?.candidate_id),
  )
  const evidenceId =
    selected?.feature?.evidence_id ?? initialAnchor?.evidence_id
  const anchor = useQuery({
    queryKey: ['evidence-anchor', pid, evidenceId],
    queryFn: () => sourceApi.anchor(pid, evidenceId!),
    enabled: !!evidenceId,
    retry: false,
  })
  const isDocument = source.kind === 'pdf' || source.kind === 'image'
  const linkParams = new URLSearchParams(location.search)
  const entityId = linkParams.get('entity'),
    propertyKey = linkParams.get('property')
  const showSceneProperty =
    !!entityId &&
    !!propertyKey &&
    source.kind === 'text' &&
    /\.json$/i.test(source.name) &&
    !!evidenceId
  const jsonPointer =
    source.kind === 'text' &&
    /\.json$/i.test(source.name) &&
    anchor.data?.locator.startsWith('/')
      ? anchor.data.locator
      : undefined
  const bytes = useQuery({
    queryKey: ['source-bytes', pid, source.source_version_id],
    queryFn: () => sourceApi.original(pid, source.source_version_id),
    enabled:
      isDocument ||
      showSceneProperty ||
      !!jsonPointer ||
      source.kind === 'specialist_result',
    retry: false,
    staleTime: Infinity,
  })
  const manifest = useQuery({
    queryKey: [
      'manifest-inputs',
      pid,
      snapshot.context.source_manifest_version_id,
    ],
    queryFn: () =>
      sourceApi.pinnedInputs(pid, snapshot.context.source_manifest_version_id),
    retry: false,
  })
  const pinned = sourceApi.isPinned(manifest.data, source, result)
  const cal = useQuery({
    queryKey: ['calibration', pid, result?.calibration_version_id],
    queryFn: () =>
      sourceApi.getCalibration(pid, result!.calibration_version_id!),
    enabled: !!result?.calibration_version_id,
    retry: false,
  })
  const profile = useQuery({
    queryKey: ['mapping', pid, result?.mapping_profile_id],
    queryFn: () => sourceApi.getMapping(pid, result!.mapping_profile_id!),
    enabled: !!result?.mapping_profile_id,
    retry: false,
  })
  const savedMapping = Object.fromEntries(
    (profile.data?.entries ?? []).map((v) => [v.source_path, v.target_field]),
  )
  const mapping = { ...savedMapping, ...mappingEdits }
  const needsBuildingReview =
    source.kind === 'dxf' && Object.values(mapping).includes('building')
  const mappingChanged = Object.entries(mappingEdits).some(
    ([layer, target]) => target !== (savedMapping[layer] ?? ''),
  )
  const layers = [
    ...new Set(candidates.flatMap((c) => (c.feature ? [c.feature.layer] : []))),
  ]
  const attrs = selected?.feature?.attributes ?? {}
  function saveCadReview(
    entries: Domain['MappingProfile']['entries'],
    rows: Domain['MappingProfile']['cad_schedule_rows'],
    decisions = profile.data?.height_zone_decisions,
  ) {
    if (!result || !canWrite || singleEvidence) return
    task(async () => {
      setPrepared(null)
      const m = await sourceApi.postCadMapping(pid, source.source_version_id, entries, rows, decisions)
      openJob(await sourceApi.startImport(
        pid, source.source_version_id, result.calibration_version_id ?? null,
        m.mapping_profile_id, true, result.cad_bundle_id,
      ))
    })
  }
  function candidatePage(candidate?: Candidate) {
    const feature = candidate?.feature
    if (typeof feature?.attributes.page === 'number')
      return feature.attributes.page
    if (
      feature?.evidence_id &&
      feature.evidence_id === anchor.data?.evidence_id
    )
      return anchor.data.page
    return null
  }
  const applicable = (candidate: Candidate) =>
    !!candidate.entity &&
    (source.kind !== 'pdf' ||
      (cal.data?.page != null && cal.data.page === candidatePage(candidate)))
  const box =
    Array.isArray(attrs.bbox) && attrs.bbox.every((n) => typeof n === 'number')
      ? (attrs.bbox as number[])
      : undefined
  function select(id: string) {
    setFocus(id)
    const candidate = candidates.find((c) => c.candidate_id === id)
    if (candidate?.feature?.evidence_id)
      history.replaceState(
        null,
        '',
        sourcesURL(
          pid,
          source.source_version_id,
          candidate.feature.evidence_id,
          result?.import_result_id,
        ),
      )
  }
  function toggle(id: string) {
    setPrepared(null)
    setReceipt(null)
    setChecked((prev) =>
      prev.includes(id) ? prev.filter((v) => v !== id) : [...prev, id],
    )
  }
  useEffect(() => {
    if (prepared && prepared.etag !== snapshot.etag) setPrepared(null)
  }, [snapshot.etag, prepared])
  return (
    <>
      {(bytes.error ||
        anchor.error ||
        manifest.error ||
        cal.error ||
        profile.error) && (
        <p className="alert" role="alert">
          {
            (
              bytes.error ??
              anchor.error ??
              manifest.error ??
              cal.error ??
              profile.error
            )?.message
          }
        </p>
      )}
      {isDocument &&
        bytes.data &&
        (source.kind === 'pdf' || source.kind === 'image') && (
          <section className="source-card">
            <DocumentSource
              bytes={bytes.data}
              kind={source.kind}
              page={
                candidatePage(selected) ??
                anchor.data?.page ??
                cal.data?.page ??
                1
              }
              bbox={anchor.data ? box : undefined}
              pageWidth={
                typeof attrs.page_width === 'number'
                  ? attrs.page_width
                  : undefined
              }
              pageHeight={
                typeof attrs.page_height === 'number'
                  ? attrs.page_height
                  : undefined
              }
              onPick={picker ?? undefined}
              onPageChange={setDisplayPage}
            />
          </section>
        )}
      {singleEvidence && (
        <div className="source-toolbar">
          <span>지정한 도면 원문 요소</span>
          <button
            className="action"
            disabled={relatedLoading}
            onClick={onLoadRelated}
          >
            {relatedLoading ? '전체 후보 불러오는 중' : '도면 전체 후보 열기'}
          </button>
        </div>
      )}
      {(source.kind === 'ifc' || source.kind === 'dxf') && result && (
        <DrawingSource
          candidates={candidates}
          selected={selected?.candidate_id ?? null}
          onSelect={select}
          kind={source.kind}
          projectId={pid}
          sourceId={source.source_version_id}
          sourceUnit={result.source_unit}
          focusEvidence={!!initialAnchor?.candidate_id}
        />
      )}
      {source.kind === 'csv' && selected?.feature && anchor.data && (
        <section className="source-card" data-testid="csv-location">
          <h3>CSV 원문 위치</h3>
          <p>
            {selected.feature.key} · {source.name}
          </p>
          <pre style={{ whiteSpace: 'pre-wrap' }}>
            {anchor.data.quote ?? '빈 셀'}
          </pre>
        </section>
      )}
      {source.kind === 'specialist_result' && bytes.data && (
        <SpecialistDocument
          bytes={bytes.data}
          pointer={anchor.data?.locator ?? linkParams.get('record')}
        />
      )}
      {anchor.data && (
        <section className="source-card" data-testid="evidence-anchor">
          <h3>선택한 원문 근거</h3>
          <p>
            {anchor.data.page && `${anchor.data.page}쪽 · `}
            {anchor.data.locator}
          </p>
          {anchor.data.quote && <blockquote>{anchor.data.quote}</blockquote>}
          {selected && (
            <CadBuildingReview
              candidate={selected}
              url={(id) => sourcesURL(pid, null, id)}
            />
          )}
          {selected && singleEvidence && <ArchivedClosure candidate={selected} />}
          {jsonPointer && bytes.data && (
            <JsonRecord bytes={bytes.data} pointer={jsonPointer} />
          )}
          {showSceneProperty && bytes.data && (
            <ScenePropertyExcerpt
              bytes={bytes.data}
              entityId={entityId!}
              propertyKey={propertyKey!}
            />
          )}
        </section>
      )}
      {result && (
        <section className="source-card">
          <div className="source-toolbar">
            <h2>반입 결과</h2>
            <b>{reportLabels[result.status]}</b>
          </div>
          <p>
            지원 {result.supported_count} · 미지원 {result.unsupported_count} ·
            텍스트 {result.text_count ?? 0} · 파서 v
            {result.adapter_version ?? 1} ·{' '}
            {source.kind === 'dxf' ? 'DXF 선언 단위' : '원본 단위'}{' '}
            {result.source_unit ?? '미상'}
          </p>
          <p>
            {source.kind === 'csv'
              ? 'CSV 행·셀 원문'
              : source.kind === 'pdf' && cal.data?.page != null
                ? `검토한 보정 버전 사용 · 원본 ${cal.data.page}쪽`
                : result.calibration_required
                  ? '좌표 보정 필요'
                  : cal.data
                    ? `보정 축척 ${Math.hypot(cal.data.matrix_row_major[0], cal.data.matrix_row_major[3]).toPrecision(6)} m/단위`
                  : result.metres_per_unit != null
                    ? `1 원본 단위 = ${result.metres_per_unit} m`
                    : '검토한 보정 버전 사용'}
          </p>
          {result.warnings.some((w) => w.startsWith('CAD_SCALE_REVIEW:')) && (
            <p role="alert">
              단위 검토 대기 · 원문 좌표만 미리 봅니다. 보정점 두 개와 직선 밖 검산점의 오차가 0.01 m 이하인지 확인한 뒤 다시 반입하세요.
            </p>
          )}
          {!!result.warnings.length && (
            <details>
              <summary>처리 경고 {result.warnings.length}건</summary>
              <ul>
                {result.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </details>
          )}
          {!!result.cad_schedule_rows?.length && (
            <CadSchedule projectId={pid} rows={result.cad_schedule_rows} />
          )}
          {canWrite && !singleEvidence && source.kind !== 'csv' && (
            <>
              <CalibrationForm
                key={cal.data?.calibration_version_id ?? 'new'}
                initial={
                  source.kind === 'pdf' && cal.data?.page == null
                    ? undefined
                    : cal.data
                }
                pdfPage={source.kind === 'pdf' ? displayPage : null}
                result={result}
                candidates={candidates}
                entities={snapshot.scene.entities}
                frameId={snapshot.scene.frame_version_id}
                busy={busy}
                armPick={
                  isDocument ? (handler) => setPicker(() => handler) : null
                }
                onSave={(cal) =>
                  task(async () => {
                    const c = await sourceApi.postCalibration(pid, cal)
                    openJob(
                      await sourceApi.startImport(
                        pid,
                        source.source_version_id,
                        c.calibration_version_id,
                        result.mapping_profile_id ?? null,
                        instanceReader(result.adapter_version) &&
                          source.kind === 'dxf',
                        result.cad_bundle_id,
                      ),
                    )
                  })
                }
              />
              {cadMode ? (
                <CadMappingPanel
                  key={
                    result.import_result_id +
                    ':' +
                    (profile.data?.mapping_profile_id ?? '')
                  }
                  candidates={candidates}
                  profile={profile.data}
                  source={source}
                  result={result}
                  catalog={snapshot.catalog.items}
                  busy={busy || profile.isLoading}
                  selected={selected}
                  onSave={saveCadReview}
                />
              ) : (
                <details className="source-options">
                  <summary>레이어·유형 매핑</summary>
                  {layers.map((layer) => (
                    <label key={layer}>
                      {layer}
                      <select
                        aria-label={`${layer} 매핑`}
                        value={mapping[layer] ?? ''}
                        onChange={(e) =>
                          setMapping((prev) => ({
                            ...prev,
                            [layer]: e.target.value,
                          }))
                        }
                      >
                        <option value="">매핑 안 함</option>
                        {Object.entries(kinds).map(([key, v]) => (
                          <option key={key} value={key}>
                            {v[0]}
                          </option>
                        ))}
                      </select>
                    </label>
                  ))}
                  {needsBuildingReview && (
                    <p>건물은 인스턴스 모드로 다시 반입해 외곽선 안의 동 번호와 층수를 검토합니다.</p>
                  )}
                  <button
                    className="action"
                    disabled={busy || profile.isLoading || !mappingChanged}
                    onClick={() =>
                      task(async () => {
                        const m = await sourceApi.postMapping(
                          pid,
                          source,
                          result,
                          mapping,
                        )
                        openJob(
                          await sourceApi.startImport(
                            pid,
                            source.source_version_id,
                            result.calibration_version_id ?? null,
                            m.mapping_profile_id,
                            needsBuildingReview,
                          ),
                        )
                      })
                    }
                  >
                    매핑 저장 및 재반입
                  </button>
                </details>
              )}
            </>
          )}
        </section>
      )}
      {cadMode && !singleEvidence && (
        <BuildingBatch
          candidates={candidates}
          checked={checked}
          selected={selected}
          onSelect={select}
          url={(id) => sourcesURL(pid, null, id)}
          disabled={!canWrite || busy || !profile.data}
          onZones={(decision) => {
            if(!profile.data) return
            const {entries, cad_schedule_rows, height_zone_decisions=[]}=profile.data
            saveCadReview(entries,cad_schedule_rows,[...height_zone_decisions.filter(d=>d.handle!==decision.handle),decision])
          }}
          onCheck={(ids) => {
            setChecked(ids)
            setPrepared(null)
            setReceipt(null)
          }}
          onDecision={({feature}, decision) => {
            if (!feature || !profile.data) return
            const entries = profile.data.entries.filter(e =>
              !(['building_close_gap', 'building_hold_gap'].includes(e.target_field) &&
                e.source_path === feature.layer && e.cad_selector?.handle === feature.key))
            if (decision) entries.push({
              source_path: feature.layer,
              target_field: decision,
              source_unit: null,
              target_unit: null,
              cad_selector: {handle: feature.key},
            })
            saveCadReview(entries, profile.data.cad_schedule_rows ?? [])
          }}
        />
      )}
      {result && (
        <section className="source-card">
          <div className="source-toolbar">
            <h2>후보 검수</h2>
            <span>{checked.length}개 선택</span>
          </div>
          {cadMode && !singleEvidence && (
            <div className="cad-filters">
              {(['layer', 'block', 'kind'] as const).map((k) => {
                const values = candidates.flatMap((c) => {
                  const v =
                    k === 'layer'
                      ? c.feature?.layer
                      : k === 'kind'
                        ? c.entity?.kind
                        : c.feature?.attributes.block_name
                  return typeof v === 'string' ? [v] : []
                })
                return (
                  <label key={k}>
                    {k === 'layer'
                      ? '후보 레이어'
                      : k === 'block'
                        ? '후보 블록'
                        : '후보 객체 유형'}
                    <select
                      value={filters[k]}
                      onChange={(e) => {
                        setFilters((v) => ({ ...v, [k]: e.target.value }))
                        setPage(0)
                      }}
                    >
                      <option value="">전체</option>
                      {[...new Set(values)].sort().map((v) => (
                        <option value={v} key={v}>
                          {k === 'kind'
                            ? (kinds[v as keyof typeof kinds]?.[0] ?? v)
                            : v}
                        </option>
                      ))}
                    </select>
                  </label>
                )
              })}
              <button
                className="action"
                disabled={!canWrite || busy || !filtered.some(applicable)}
                onClick={() => {
                  setChecked((v) => [
                    ...new Set([
                      ...v,
                      ...filtered.filter(applicable).map((c) => c.candidate_id),
                    ]),
                  ])
                  setPrepared(null)
                  setReceipt(null)
                }}
              >
                검색 결과 배치 후보 선택
              </button>
              <button
                className="action"
                disabled={busy || !checked.length}
                onClick={() => {
                  setChecked([])
                  setPrepared(null)
                  setReceipt(null)
                }}
              >
                선택 해제
              </button>
            </div>
          )}
          {cadMode && filtered.length > pageSize && (
            <div className="source-controls">
              <button disabled={!page} onClick={() => setPage((v) => v - 1)}>
                이전 후보
              </button>
              <span>
                {page + 1} / {Math.ceil(filtered.length / pageSize)} · 전체{' '}
                {filtered.length}개
              </span>
              <button
                disabled={(page + 1) * pageSize >= filtered.length}
                onClick={() => setPage((v) => v + 1)}
              >
                다음 후보
              </button>
            </div>
          )}
          <div className="source-candidates">
            {shownCandidates.map((c) => (
              <div
                key={c.candidate_id}
                data-kind={c.entity?.kind}
                data-building-review={
                  c.feature?.attributes.building_review
                    ? c.entity ? 'ready' : 'pending'
                    : undefined
                }
                className={
                  selected?.candidate_id === c.candidate_id ? 'current' : ''
                }
              >
                <input
                  type="checkbox"
                  aria-label={`${c.feature?.key ?? c.candidate_id} 적용 선택`}
                  disabled={!applicable(c) || !canWrite || busy}
                  checked={checked.includes(c.candidate_id)}
                  onChange={() => toggle(c.candidate_id)}
                />
                <button onClick={() => select(c.candidate_id)}>
                  <b>
                    <CandidateLabel candidate={c} />
                  </b>
                  <small>
                    {c.feature?.key} ·{' '}
                    {c.entity ? kinds[c.entity.kind][0] : '원문 후보'}
                    {c.warnings.length
                      ? ' · ' + c.warnings.map(candidateReason).join(' · ')
                      : ''}
                  </small>
                </button>
              </div>
            ))}
          </div>
          {canWrite && (
            <div className="source-controls">
              <span>
                {pinned
                  ? '현재 검토 맥락에 포함됨'
                  : '원본·보정·매핑 기준을 검토 후 활성화하세요.'}
              </span>
              <button
                className="action"
                disabled={busy || pinned || !manifest.data}
                onClick={() =>
                  task(async () => {
                    await sourceApi.activateManifest(
                      snapshot,
                      result,
                      source.kind,
                    )
                    setPrepared(null)
                    await refresh()
                  })
                }
              >
                자료 기준 활성화
              </button>
              <button
                className="action"
                disabled={busy || !pinned || !checked.length}
                onClick={() =>
                  task(async () => {
                    setReceipt(null)
                    setPrepared(
                      await sourceApi.prepareImport(
                        snapshot,
                        result.import_result_id,
                        checked,
                      ),
                    )
                  })
                }
              >
                선택 후보 미리보기
              </button>
            </div>
          )}
          {prepared && (
            <section className="source-preview">
              <h3>장면 변경 미리보기</h3>
              {prepared.proposed.some(e => e.cad_class === 'building') &&
                <p>{prepared.change.reason}</p>}
              <GeometryPreview
                caption="저장할 후보 장면 · m"
                matrix={[1, 0, 0, 0, 1, 0, 0, 0, 1]}
                geometry={prepared.proposed.map((e) => e.geometry)}
                entities={snapshot.scene.entities}
              />
              <ul>
                {prepared.change.commands.map((cmd, i) => {
                  if (cmd.type !== 'update_imported_entity')
                    return (
                      <li key={i}>
                        배치 · {'entity' in cmd ? cmd.entity.label : cmd.type}
                      </li>
                    )
                  const before = snapshot.scene.entities.find(
                    (e) => e.entity_id === cmd.entity.entity_id,
                  )
                  if (!before) return null
                  return (
                    <li key={i} data-testid="recalibration-comparison">
                      <strong>{cmd.entity.label} · 기존 객체 재보정</strong>
                      <div>객체 ID {before.entity_id}</div>
                      <div>
                        현재 위치 (m){' '}
                        <code>{JSON.stringify(before.geometry)}</code>
                      </div>
                      <div>
                        승인 후 위치 (m){' '}
                        <code>{JSON.stringify(cmd.entity.geometry)}</code>
                      </div>
                      <a
                        href={sceneURL(
                          pid,
                          snapshot.scene.scene_revision_id,
                          before.entity_id,
                        )}
                      >
                        현재 장면 버전 열기
                      </a>
                      {' · '}
                      <a href={sourcesURL(pid, null, before.evidence_ids[0])}>
                        이전 원문
                      </a>
                      {' · '}
                      <a
                        href={sourcesURL(pid, null, cmd.entity.evidence_ids[0])}
                      >
                        새 보정 원문
                      </a>
                    </li>
                  )
                })}
              </ul>
              <details>
                <summary>검토할 후보 버전</summary>
                <code>{prepared.preview.candidate_scene_revision_id}</code>
                <p>{prepared.preview.candidate_sha256}</p>
              </details>
              <button className="action" disabled={busy} onClick={() => setPrepared(null)}>
                미리보기 취소
              </button>
              <button
                className="action primary"
                disabled={busy}
                onClick={() =>
                  task(async () => {
                    const r = await sourceApi.applyImport(prepared)
                    setReceipt({
                      value: r,
                      entityId: prepared.proposed[0]?.entity_id ?? '',
                    })
                    setPrepared(null)
                    setChecked([])
                    await refresh()
                  })
                }
              >
                장면에 적용
              </button>
            </section>
          )}
          {receipt && (
            <p role="status" data-testid="import-receipt">
              버전 {receipt.value.branch_version} 저장됨 ·{' '}
              <a
                href={
                  projectURL(pid) +
                  '&entity=' +
                  encodeURIComponent(receipt.entityId)
                }
              >
                배치 스튜디오 열기
              </a>
            </p>
          )}
        </section>
      )}
    </>
  )
}
