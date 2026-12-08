import { useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read, type Studio } from './api'
import { workspaceURL } from './WorkspaceShell'

export function CloneProject({ data }: { data: Studio }) {
  const [name, rename] = useState('')
  const [job, setJob] = useState<Domain['Job'] | null>(null)
  const token = useRef({ input: '', key: '' })
  const path = { project_id: data.project.project_id }
  const start = useMutation({
    mutationFn: async () => {
      const body = {
        name: name.trim(),
        from_review_context_id: data.context.review_context_id,
      }
      const input = JSON.stringify(body)
      if (token.current.input !== input)
        token.current = { input, key: crypto.randomUUID() }
      return read(
        await api.POST('/projects/{project_id}/clones', {
          params: { path, header: { 'Idempotency-Key': token.current.key } },
          body,
        }),
      )
    },
    onSuccess: setJob,
    retry: false,
  })
  const watch = useQuery({
    queryKey: ['clone-progress', path.project_id, job?.job_id],
    enabled: !!job && ['queued', 'running'].includes(job.status),
    queryFn: () =>
      api
        .GET('/projects/{project_id}/jobs/{job_id}', {
          params: { path: { ...path, job_id: job!.job_id } },
        })
        .then(read),
    refetchInterval: (query) =>
      ['succeeded', 'failed', 'cancelled'].includes(
        query.state.data?.status || '',
      )
        ? false
        : 1200,
  })
  const result = watch.data || job
  return (
    <details className="clone-panel">
      <summary>선택 장면 복제</summary>
      <p>
        현재 판본의 합성 객체·속성으로 독립 프로젝트를 만듭니다. 원본 권한·인증
        정보는 새 프로젝트에 전달되지 않습니다. 자료 반입으로 만든 객체나 제한된
        CAD가 포함된 장면은 복제할 수 없습니다.
      </p>
      <form
        className="tool-form"
        onSubmit={(e) => {
          e.preventDefault()
          if (!start.isPending) start.mutate()
        }}
      >
        <label>
          복제할 프로젝트 이름{' '}
          <input
            required
            maxLength={100}
            value={name}
            onChange={(e) => {
              rename(e.target.value)
              setJob(null)
              start.reset()
            }}
          />
        </label>
        <button
          className="action"
          disabled={
            !name.trim() ||
            start.isPending ||
            (!!result &&
              ['queued', 'running', 'succeeded'].includes(result.status))
          }
        >
          독립 프로젝트 만들기
        </button>
      </form>
      {(start.error || watch.error) && (
        <p role="alert">{(start.error || watch.error)?.message}</p>
      )}
      {result && (
        <p role="status">
          {result.status === 'succeeded' && result.result_id ? (
            <a href={workspaceURL(result.result_id, 'home')}>
              복제된 프로젝트 열기
            </a>
          ) : result.status === 'failed' ? (
            '복제 실패 · ' + (result.error_code || '작업 현황에서 확인하세요.')
          ) : result.status === 'cancelled' ? (
            '복제 취소'
          ) : (
            '복제 작업 처리 중'
          )}
        </p>
      )}
      <a href={workspaceURL(path.project_id, 'jobs', data.branch.branch_id)}>
        작업 현황 열기
      </a>
    </details>
  )
}
