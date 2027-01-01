import { DetailExport } from './DetailExport'
import { lazy, Suspense, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader } from './api'
import { studioFetch } from './auth'
import { isActive, nextStatus } from './jobStatus'
import { sceneURL } from './SceneArchive'
import { viewportBounds } from './model'
import type { MeetingData } from './ReviewCenter'

const IssuedView = lazy(() => import('./IssuedView'))

const templates = {
  design: '종합 조경 설계 검토',
  impact: '변경 영향 및 경제성',
  alternatives: '복수 대안 비교',
  as_built: '현장 변경 및 준공 검토',
}
const groups = {
  check_run_ids: '공간 검사',
  analysis_run_ids: '환경 분석',
  quantity_run_ids: '수량',
  impact_run_ids: '변경 영향',
  field_revision_ids: '현장 변경',
  as_built_run_ids: '준공 검토',
  approval_ids: '승인',
  receipt_ids: 'Apply 영수증',
  review_request_ids: '검토 요청',
} as const
const sections = {
  requirements: '요구',
  changes: '변경',
  spatial: '검사·환경',
  quantities: '수량·비용',
  issues: '의견',
  decisions: '승인',
  evidence: '원문',
  impact: '연관 변경',
  economics: '경제성',
  schedule: '공정',
  alternatives: '대안',
  field: '현장',
  as_built: '준공',
}
type Request = Domain['CreateExport']
function flip(values: string[], v: string) {
  return values.includes(v) ? values.filter((x) => x !== v) : [...values, v]
}
export function ReviewExports({
  project,
  branch,
  data,
  selected,
  canWrite,
  liveVersion,
}: {
  project: string
  branch: string
  data: MeetingData
  selected: string
  canWrite: boolean
  liveVersion?: number
}) {
  const path = { project_id: project },
    params = { path, query: { branch_id: branch } }
  const [detail, detailed] = useState(false)
  const [requested, requestedId] = useState('')
  const [input, set] = useState<Request>({
    ...data.request,
    report_type: 'design',
    format: 'pdf',
    template_version: 'p6-v1',
    include_sections: [],
  })
  const [error, report] = useState(''),
    [pending, busy] = useState(false),
    [cursor, page] = useState<string | undefined>()
  const jobs = useQuery({
    queryKey: ['exports', project, branch, cursor],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/exports', {
          params: { ...params, query: { ...params.query, cursor, limit: 15 } },
        }),
      ),
    refetchInterval: (q) =>
      q.state.data?.items.some((j) => j.job_id !== requested && isActive(j))
        ? 1200
        : false,
  })
  function patch(v: Partial<Request>) {
    set((a) => ({ ...a, ...v }))
  }
  async function request(detail_glb?: Request['detail_glb']) {
    busy(true)
    report('')
    requestedId('')
    try {
      const body: Request = detail_glb
        ? {
            branch_id: branch,
            review_context_id: input.review_context_id,
            format: 'glb',
            template_version: 'p6-v1',
            check_run_ids: [],
            analysis_run_ids: [],
            quantity_run_id: null,
            include_sections: [],
            detail_glb,
          }
        : {
            ...input,
            view: {
              ...input.view,
              selected_entity_ids: selected ? [selected] : [],
            },
          }
      const job = read(
        await api.POST('/projects/{project_id}/exports', {
          params: { path, header: uniqueHeader() },
          body,
        }),
      )
      requestedId(job.job_id)
      page(undefined)
      await jobs.refetch()
    } catch (e) {
      report((e as Error).message)
    } finally {
      busy(false)
    }
  }
  const comp = data.available.comparisons || []
  const selectedBounds = viewportBounds(
    data.docs.scene.entities.filter((e) => e.entity_id === selected),
  )
  const [reopened, openPackage] = useState<Domain['Artifact'] | null>(null)
  return (
    <section id="exports">
      <h2>출력 센터</h2>
      <label>
        저장한 JSON 다시 열기{' '}
        <input
          type="file"
          accept=".json,application/json"
          onChange={async (e) => {
            openPackage(null)
            report('')
            const file = e.target.files?.[0]
            if (!file) return
            try {
              if (file.size > 64 * 1024 * 1024)
                throw Error('64 MiB 이하의 저장 패키지를 선택하세요.')
              const hash = Array.from(
                new Uint8Array(
                  await crypto.subtle.digest(
                    'SHA-256',
                    await file.arrayBuffer(),
                  ),
                ),
                (b) => b.toString(16).padStart(2, '0'),
              ).join('')
              openPackage(
                read(
                  await api.GET('/projects/{project_id}/exports/reopen', {
                    params: { path, query: { sha256: hash } },
                  }),
                ),
              )
            } catch (ex) {
              report((ex as Error).message)
            }
          }}
        />
      </label>
      {reopened && (
        <a
          href={sceneURL(
            project,
            reopened.scene_revision_id!,
            undefined,
            undefined,
            reopened.review_context_id,
            branch,
          )}
        >
          검증된 JSON 장면 열기 · 읽기 전용
        </a>
      )}
      <fieldset disabled={!canWrite || pending}>
        <label>
          파일 형식{' '}
          <select
            value={detail ? 'detail_glb' : input.format}
            onChange={(e) => {
              const value = e.target.value
              detailed(value === 'detail_glb')
              if (value !== 'detail_glb')
                patch({ format: value as Request['format'] })
              report('')
              requestedId('')
            }}
          >
            {['pdf', 'csv', 'json', 'svg', 'glb', 'dxf'].map((f) => (
              <option value={f} key={f}>
                {f === 'glb' ? '기존 건물 높이 GLB' : f.toUpperCase()}
              </option>
            ))}
            <option value="detail_glb">검토용 상세 GLB</option>
          </select>
        </label>
        {detail ? (
          <DetailExport
            key={JSON.stringify([branch, input.review_context_id])}
            branch={branch}
            contextId={input.review_context_id}
            project={project}
            scene={data.docs.scene}
            submit={request}
          />
        ) : (
          <>
            <label>
              차이 보고서 기준 판본{' '}
              <select
                value={input.baseline_context_id || ''}
                onChange={(e) =>
                  patch({ baseline_context_id: e.target.value || undefined })
                }
              >
                <option value="">선택 없음</option>
                {data.history
                  .filter((h) => h.context_id !== input.review_context_id)
                  .map((h) => (
                    <option key={h.context_id}>{h.context_id}</option>
                  ))}
              </select>
            </label>
            <label>
              보고서 유형{' '}
              <select
                value={input.report_type}
                onChange={(e) =>
                  patch({
                    report_type: e.target.value as Request['report_type'],
                  })
                }
              >
                {Object.entries(templates).map(([v, t]) => (
                  <option value={v} key={v}>
                    {t}
                  </option>
                ))}
              </select>
            </label>
            <details>
              <summary>포함할 기록·레이어·항목 선택</summary>
              {Object.entries(groups).map(([name, title]) => (
                <fieldset key={name}>
                  <legend>{title}</legend>
                  {data.available[name as keyof typeof groups].map((id) => {
                    const k = name as keyof typeof groups,
                      sel = input.selection || {}
                    const values =
                      k === 'quantity_run_ids'
                        ? [input.quantity_run_id || '']
                        : k === 'check_run_ids' || k === 'analysis_run_ids'
                          ? input[k]
                          : sel[k] || []
                    return (
                      <label key={id}>
                        <input
                          type="checkbox"
                          checked={values.includes(id)}
                          onChange={() => {
                            if (k === 'quantity_run_ids')
                              patch({
                                quantity_run_id: values.includes(id)
                                  ? null
                                  : id,
                              })
                            else if (
                              k === 'check_run_ids' ||
                              k === 'analysis_run_ids'
                            )
                              patch({ [k]: flip(values, id) })
                            else
                              patch({
                                selection: { ...sel, [k]: flip(values, id) },
                              })
                          }}
                        />
                        {id}
                      </label>
                    )
                  })}
                </fieldset>
              ))}
              <label>
                비교 실행{' '}
                <select
                  value={input.selection?.comparison_id || ''}
                  onChange={(e) => {
                    const c = comp.find(
                      (x) => x.comparison_id === e.target.value,
                    )
                    patch({
                      selection: {
                        ...input.selection,
                        generation_run_id: c?.generation_run_id,
                        comparison_id: c?.comparison_id,
                        alternative_id: c?.alternative_ids[0],
                      },
                    })
                  }}
                >
                  <option value="">미포함</option>
                  {comp.map((c) => (
                    <option key={c.comparison_id}>{c.comparison_id}</option>
                  ))}
                </select>
              </label>
              {input.selection?.comparison_id && (
                <label>
                  선택 대안{' '}
                  <select
                    value={input.selection.alternative_id || ''}
                    onChange={(e) =>
                      patch({
                        selection: {
                          ...input.selection,
                          alternative_id: e.target.value,
                        },
                      })
                    }
                  >
                    {comp
                      .find(
                        (c) =>
                          c.comparison_id === input.selection?.comparison_id,
                      )
                      ?.alternative_ids.map((v) => (
                        <option key={v}>{v}</option>
                      ))}
                  </select>
                </label>
              )}
              <fieldset>
                <legend>포함 항목 · 미선택 시 템플릿 기본값</legend>
                {Object.entries(sections).map(([v, t]) => (
                  <label key={v}>
                    <input
                      type="checkbox"
                      checked={input.include_sections.includes(v)}
                      onChange={() =>
                        patch({
                          include_sections: flip(input.include_sections, v),
                        })
                      }
                    />
                    {t}
                  </label>
                ))}
              </fieldset>
              <fieldset>
                <legend>도면 레이어 · 미선택 시 전체</legend>
                {[
                  ...new Set(data.docs.scene.entities.map((e) => e.layer_id)),
                ].map((v) => (
                  <label key={v}>
                    <input
                      type="checkbox"
                      checked={!!input.view?.layer_ids?.includes(v)}
                      onChange={() =>
                        patch({
                          view: {
                            ...input.view,
                            layer_ids: flip(input.view?.layer_ids || [], v),
                          },
                        })
                      }
                    />
                    {v}
                  </label>
                ))}
              </fieldset>
            </details>
            <label>
              발표 화면{' '}
              <select
                value={input.view?.view || 'both'}
                onChange={(e) =>
                  patch({
                    view: {
                      ...input.view,
                      view: e.target.value as Domain['ReportView']['view'],
                    },
                  })
                }
              >
                <option value="both">2D·3D</option>
                <option value="plan">2D</option>
                <option value="model">3D</option>
              </select>
            </label>
            <label>
              발표 중심{' '}
              <select
                value={input.view?.center ? 'object' : 'site'}
                onChange={(e) =>
                  patch({
                    view: {
                      ...input.view,
                      center:
                        e.target.value === 'object'
                          ? [selectedBounds.cx, selectedBounds.cy]
                          : undefined,
                    },
                  })
                }
              >
                <option value="site">전체 장면 중심</option>
                <option value="object" disabled={!selected}>
                  선택 객체 중심
                </option>
              </select>
            </label>
            <label>
              발표 확대 배율{' '}
              <input
                type="number"
                min=".1"
                max="100"
                step=".1"
                value={input.view?.zoom ?? 1}
                onChange={(e) => {
                  const zoom = e.target.valueAsNumber
                  if (zoom >= 0.1 && zoom <= 100)
                    patch({ view: { ...input.view, zoom } })
                }}
              />
            </label>
            <button onClick={() => request()}>고정 판본 출력 요청</button>
          </>
        )}
      </fieldset>
      {(error || jobs.error) && (
        <p role="alert">{error || jobs.error?.message}</p>
      )}
      {pending && <p role="status">판본을 고정하고 있습니다.</p>}
      {requested && <p role="status">선택한 출력 작업 · {requested}</p>}
      <h3>출력 이력</h3>
      {requested && (
        <RequestedExport
          id={requested}
          project={project}
          current={input.review_context_id}
          canWrite={canWrite}
          liveVersion={liveVersion}
        />
      )}
      {jobs.data?.items
        .filter((j) => j.job_id !== requested)
        .map((j) => (
          <ExportItem
            key={j.job_id}
            job={j}
            project={project}
            current={input.review_context_id}
            liveVersion={liveVersion}
            canWrite={canWrite}
            refresh={() => void jobs.refetch()}
          />
        ))}
      {cursor && <button onClick={() => page(undefined)}>최신 출력</button>}
      {jobs.data?.next_cursor && (
        <button onClick={() => page(jobs.data!.next_cursor!)}>이전 출력</button>
      )}
    </section>
  )
}
function RequestedExport({
  id,
  ...props
}: Pick<
  Parameters<typeof ExportItem>[0],
  'project' | 'current' | 'canWrite' | 'liveVersion'
> & { id: string }) {
  const result = useQuery({
    queryKey: ['export-request', props.project, id],
    queryFn: ({ signal }) => nextStatus(props.project, id, signal),
    refetchInterval: (q) =>
      q.state.data && isActive(q.state.data) ? 100 : false,
  })
  if (result.error) return <p role="alert">{result.error.message}</p>
  return result.data ? (
    <ExportItem
      {...props}
      job={result.data}
      refresh={() => void result.refetch()}
    />
  ) : null
}
function ExportItem({
  job,
  project,
  current,
  liveVersion,
  canWrite,
  refresh,
}: {
  job: Domain['Job']
  project: string
  current: string
  liveVersion?: number
  canWrite: boolean
  refresh: () => void
}) {
  const path = { project_id: project, artifact_id: job.job_id }
  const artifact = useQuery({
    queryKey: ['artifact', project, job.job_id],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/artifacts/{artifact_id}', {
          params: { path },
        }),
      ),
    enabled: job.status === 'succeeded',
    retry: false,
  })
  const a = artifact.data,
    [error, set] = useState('')
  const [viewing, show] = useState(false)
  const detailed =
    job.export_variant === 'detail_glb' || !!a?.input_manifest?.detail_glb
  const camera = (a?.input_manifest?.view || {}) as Domain['ReportView']
  async function download() {
    set('')
    try {
      const link = read(
        await api.GET(
          '/projects/{project_id}/artifacts/{artifact_id}/download',
          { params: { path } },
        ),
      )
      const r = await studioFetch(link.download_url)
      if (!r.ok) throw Error('다운로드 권한 또는 유효기간을 확인하세요.')
      const url = URL.createObjectURL(await r.blob())
      const el = document.createElement('a')
      el.href = url
      el.download =
        (detailed ? 'groundcheck-detail-' : 'groundcheck-') +
        a!.artifact_id +
        '.' +
        a!.format
      el.click()
      setTimeout(() => URL.revokeObjectURL(url), 3000)
    } catch (e) {
      set((e as Error).message)
    }
  }
  return (
    <article
      data-testid="export-job"
      data-status={job.status}
      data-id={job.job_id}
    >
      <p>
        {detailed
          ? '검토용 상세 GLB'
          : a?.format === 'glb'
            ? '기존 건물 높이 GLB'
            : a?.format.toUpperCase() || '출력'}{' '}
        ·{' '}
        {
          {
            queued: '대기',
            running: '생성 중',
            succeeded: '생성 완료',
            failed: '실패',
            cancelled: '취소',
          }[job.status]
        }{' '}
        · {job.review_context_id === current ? '선택 판본' : '다른 판본'} ·{' '}
        {a &&
          liveVersion !== undefined &&
          (a.input_manifest?.branch_version === liveVersion
            ? '현재 장면·업무 기준'
            : '과거 장면·업무 기준')}{' '}
        · {job.job_id}
      </p>
      {a && (
        <>
          <button onClick={download}>
            {detailed ? '상세 GLB' : a.format.toUpperCase()} 다운로드
          </button>{' '}
          {detailed &&
            a.format === 'glb' &&
            a.project_id === project &&
            a.artifact_id === job.job_id && (
              <>
                <button onClick={() => show(true)}>발급 파일로 3D 확인</button>{' '}
                {viewing && (
                  <Suspense
                    fallback={<span role="status">파일 뷰어 준비 중…</span>}
                  >
                    <IssuedView
                      key={a.artifact_id}
                      receipt={a}
                      close={() => show(false)}
                    />
                  </Suspense>
                )}
              </>
            )}
          <a
            href={
              sceneURL(
                project,
                a.scene_revision_id!,
                camera.selected_entity_ids?.[0],
                undefined,
                a.review_context_id,
              ) +
              '&display=' +
              encodeURIComponent(camera.view || 'both') +
              '&' +
              new URLSearchParams({
                zoom: String(camera.zoom || 1),
                ...(camera.center
                  ? {
                      cx: String(camera.center[0]),
                      cy: String(camera.center[1]),
                    }
                  : {}),
                layers: (camera.layer_ids || []).join(','),
              })
            }
          >
            발표 장면 열기
          </a>
          <details>
            <summary>파일 무결성과 포함 범위</summary>
            <p>
              SHA-256 {a.sha256} · {a.byte_length} bytes
            </p>
            <p>{a.omissions?.join(' · ')}</p>
            <pre>{JSON.stringify(a.input_manifest, null, 2)}</pre>
          </details>
        </>
      )}
      {canWrite && job.status !== 'succeeded' && (
        <button
          onClick={async () => {
            try {
              const params = {
                path: { project_id: project, job_id: job.job_id },
                header: uniqueHeader(),
              }
              if (['cancelled', 'failed'].includes(job.status))
                read(
                  await api.POST('/projects/{project_id}/jobs/{job_id}/retry', {
                    params,
                  }),
                )
              else
                read(
                  await api.POST(
                    '/projects/{project_id}/jobs/{job_id}/cancel',
                    { params, body: { reason: '출력 센터에서 취소' } },
                  ),
                )
              refresh()
            } catch (e) {
              set((e as Error).message)
            }
          }}
        >
          {['cancelled', 'failed'].includes(job.status)
            ? '재시도'
            : '작업 취소'}
        </button>
      )}
      {(job.error_code || error || artifact.error) && (
        <p role="alert">{error || job.error_code || artifact.error?.message}</p>
      )}
    </article>
  )
}
