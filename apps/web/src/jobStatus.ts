import type { Domain } from '@groundcheck/contracts'
import { api, read } from './api'

export const isActive = (job: Domain['Job']) =>
  job.status === 'queued' || job.status === 'running'

// A bounded wait also works with older servers that ignore wait_ms. Back
// off if a busy server returned immediately instead of holding the request.
export async function nextStatus(
  project_id: string,
  job_id: string,
  signal?: AbortSignal,
) {
  const start = performance.now()
  const job = read(
    await api.GET('/projects/{project_id}/jobs/{job_id}', {
      params: { path: { project_id, job_id }, query: { wait_ms: 2000 } },
      signal,
    }),
  )
  if (job.project_id !== project_id || job.job_id !== job_id)
    throw Error('요청한 프로젝트와 작업 번호를 확인하세요.')
  if (isActive(job) && performance.now() - start < 300)
    await new Promise((done) => setTimeout(done, 500))
  signal?.throwIfAborted()
  return job
}
