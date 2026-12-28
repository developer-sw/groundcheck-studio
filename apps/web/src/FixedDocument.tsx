import { useLayoutEffect, useRef, useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader } from './api'
import { studioFetch } from './auth'
import './fixedDocument.css'

type Props = {
  project: string
  branch: string
  context: string
  prefix: string
  selection:
    | Required<Pick<Domain['CreateExport'], 'inspection_report'>>
    | Required<Pick<Domain['CreateExport'], 'tree_report'>>
}

type Format = 'pdf' | 'json'

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

function matchesScope(
  input: Domain['Artifact']['input_manifest'],
  { project, branch, context, selection }: Props,
  id: string,
) {
  const report =
    input?.['tree_report' in selection ? 'tree_report' : 'inspection_report']
  if (
    !record(report) ||
    report.report_id !== id ||
    report.project_id !== project ||
    report.branch_id !== branch ||
    report.review_context_id !== context
  )
    return false
  if ('tree_report' in selection) {
    const { tree_path, landscape } = selection.tree_report
    const drawings = report.drawings
    return (
      report.tree_path === tree_path &&
      Array.isArray(drawings) &&
      Object.entries(landscape).every(([role, version]) => {
        const rows = drawings.filter((d) => record(d) && d.role === role)
        return rows.length === 1 && rows[0].source_version_id === version
      })
    )
  }
  const { run_id, decision_ids } = selection.inspection_report
  const expected = [...decision_ids].sort()
  return (
    record(report.run) &&
    report.run.run_id === run_id &&
    Array.isArray(report.decisions) &&
    report.decisions.length === expected.length &&
    report.decisions
      .map((d) => record(d) && d.decision_id)
      .sort()
      .every((value, i) => value === expected[i])
  )
}

async function fetchFile(props: Props, format: Format, signal: AbortSignal) {
  const { project, branch, context, selection } = props
  const path = { project_id: project }
  let job = read(
    await api.POST('/projects/{project_id}/exports', {
      params: { path, header: uniqueHeader() },
      body: {
        ...selection,
        branch_id: branch,
        review_context_id: context,
        report_type: 'as_built',
        template_version: 'p6-v1',
        format,
        check_run_ids: [],
        analysis_run_ids: [],
        quantity_run_id: null,
        include_sections: [],
      },
      signal,
    }),
  )
  const job_id = job.job_id
  while (job.status === 'queued' || job.status === 'running') {
    await new Promise((done) => setTimeout(done, 500))
    signal.throwIfAborted()
    job = read(
      await api.GET('/projects/{project_id}/jobs/{job_id}', {
        params: { path: { ...path, job_id } },
        signal,
      }),
    )
  }
  if (job.status !== 'succeeded')
    throw Error(
      job.status === 'cancelled'
        ? '출력이 취소되었습니다.'
        : '출력 실패 · ' + (job.error_code ?? '검토 근거를 확인하세요.'),
    )

  const params = { path: { ...path, artifact_id: job_id } }
  const artifact = read(
    await api.GET('/projects/{project_id}/artifacts/{artifact_id}', {
      params,
      signal,
    }),
  )
  if (
    artifact.artifact_id !== job_id ||
    artifact.project_id !== project ||
    artifact.branch_id !== branch ||
    artifact.review_context_id !== context ||
    artifact.format !== format ||
    !matchesScope(artifact.input_manifest, props, job_id)
  )
    throw Error('요청한 검토 판본과 출력 정보가 다릅니다.')
  const link = read(
    await api.GET('/projects/{project_id}/artifacts/{artifact_id}/download', {
      params,
      signal,
    }),
  )
  const response = await studioFetch(link.download_url, { signal })
  if (!response.ok) throw Error('다운로드 권한과 유효기간을 확인하세요.')
  const file = await response.blob()
  const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  const hex = Array.from(new Uint8Array(digest), (n) =>
    n.toString(16).padStart(2, '0'),
  ).join('')
  if (hex !== artifact.sha256)
    throw Error('저장된 파일과 내용이 달라 다운로드를 중단했습니다.')
  return { file, id: job_id }
}

export function FixedDocument(props: Props) {
  const { project, branch, context, selection } = props
  // The same panel can switch studies or decisions while the worker runs.
  const key = JSON.stringify([project, branch, context, selection])
  return <Download key={key} {...props} />
}

function Download(props: Props) {
  const { prefix } = props
  const active = useRef<AbortController | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState('')
  const [status, show] = useState('')
  useLayoutEffect(() => () => active.current?.abort(), [])
  async function save(format: Format) {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    const signal = AbortSignal.any([
      controller.signal,
      AbortSignal.timeout(120000),
    ])
    setBusy(true)
    fail('')
    show(format.toUpperCase() + ' 고정 판본 준비 중…')
    try {
      const { file, id } = await fetchFile(props, format, signal)
      signal.throwIfAborted()
      const link = document.createElement('a')
      link.href = URL.createObjectURL(file)
      link.download = 'groundcheck-' + id + '.' + format
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 3000)
      show(format.toUpperCase() + ' 다운로드 요청 완료 · ' + id.slice(0, 8))
    } catch (err) {
      if (controller.signal.aborted) return
      show('')
      fail(
        signal.aborted
          ? '출력이 지연되고 있습니다. 같은 형식을 다시 눌러 확인하세요.'
          : (err as Error).message,
      )
    } finally {
      if (!controller.signal.aborted) {
        active.current = null
        setBusy(false)
      }
    }
  }

  return (
    <div className="fixed-document">
      <div role="group" aria-label="고정 판본 다운로드" aria-busy={busy}>
        {(['pdf', 'json'] as const).map((format) => (
          <button
            key={format}
            type="button"
            disabled={busy}
            data-testid={prefix + '-' + format}
            onClick={() => save(format)}
          >
            {format.toUpperCase()} 다운로드
          </button>
        ))}
      </div>
      <div role="status" data-testid={prefix + '-status'}>
        {status}
      </div>
      {error && <div role="alert">{error}</div>}
    </div>
  )
}
