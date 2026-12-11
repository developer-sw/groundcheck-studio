import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader } from './api'
import { studioFetch } from './auth'

const labels: Record<string, string> = {
  source_import: '자료 반입',
  requirement_extraction: '요구 추출',
  scene_proposal: '편집 제안',
  spatial_check: '공간 검사',
  quantity: '수량 산출',
  physical_analysis: '환경 분석',
  alternative_generation: '대안 생성',
  change_impact: '변경 영향',
  as_built_review: '준공 검토',
  fixed_export: '파일 출력',
  verify_snapshot: '저장 검증',
  project_clone: '프로젝트 복제',
}
const states = {
  queued: '대기 중',
  running: '실행 중',
  succeeded: '완료',
  failed: '실패',
  cancelled: '취소됨',
}
const retryable = new Set([
  'source_import',
  'physical_analysis',
  'alternative_generation',
  'change_impact',
  'as_built_review',
  'fixed_export',
  'spatial_check',
  'quantity',
])
const recovery = (j: Domain['Job']) => {
  if (j.error_code === 'AI_ACCOUNTING_PENDING')
    return 'AI 사용 내역의 미정산 예약을 확인하세요. 같은 자료를 다시 전송하면 중복 요청이 차단됩니다.'
  if (j.type === 'requirement_extraction' || j.type === 'scene_proposal')
    return '자료 전송 정책과 사용 내역을 확인한 뒤 원래 화면에서 새 실행 또는 수동 검토를 선택하세요.'
  if (j.error_code?.includes('POLICY') || j.error_code === 'FORBIDDEN')
    return '자료 정책과 현재 프로젝트 역할을 확인하세요.'
  if (j.error_code?.includes('STALE') || j.error_code?.includes('VERSION'))
    return '현재 장면과 실행 기준을 비교한 뒤 원래 화면에서 새 판본으로 요청하세요.'
  return '입력 자료와 실행 기준을 확인한 뒤 다시 시도할 수 있습니다.'
}

export function JobCenter({
  project,
  branch,
}: {
  project: string
  branch: string
}) {
  const [cursor, setCursor] = useState<string>()
  const [history, setHistory] = useState<(string | undefined)[]>([])
  const [stream, setStream] = useState(false)
  const [error, setError] = useState('')
  const [pending, setPending] = useState('')
  const base = '/api/v1/projects/' + encodeURIComponent(project)
  const jobs = useQuery({
    queryKey: ['activity', project, cursor],
    queryFn: async () => {
      return read(
        await api.GET('/projects/{project_id}/jobs', {
          params: {
            path: { project_id: project },
            query: { scope: 'all', limit: 25, cursor },
          },
        }),
      )
    },
    refetchInterval: stream ? false : 4000,
  })
  const member = useQuery({
    queryKey: ['activity-role', project],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/membership', {
          params: { path: { project_id: project } },
        }),
      ),
  })
  const current = useQuery({
    queryKey: ['activity-branch', project, branch],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/branches/{branch_id}', {
          params: { path: { project_id: project, branch_id: branch } },
        }),
      ),
    refetchInterval: 15000,
  })
  const { refetch } = jobs
  useEffect(() => {
    const abort = new AbortController()
    let last = '',
      timer: ReturnType<typeof setTimeout>,
      refreshTimer: ReturnType<typeof setTimeout>
    const refresh = () => {
      clearTimeout(refreshTimer)
      refreshTimer = setTimeout(() => {
        void refetch()
      }, 180)
    }
    async function connect() {
      try {
        const headers: Record<string, string> = { Accept: 'text/event-stream' }
        if (last) headers['Last-Event-ID'] = last
        const r = await studioFetch(base + '/events/stream', {
          headers,
          signal: abort.signal,
        })
        if (
          !r.ok ||
          !r.body ||
          !r.headers.get('content-type')?.includes('text/event-stream')
        )
          throw Error()
        const reader = r.body.pipeThrough(new TextDecoderStream()).getReader()
        if (abort.signal.aborted) return
        setStream(true)
        refresh()
        let buffer = ''
        while (!abort.signal.aborted) {
          const { done, value } = await reader.read()
          if (done) break
          buffer = (buffer + value).replace(/\r\n/g, '\n')
          let i
          while ((i = buffer.indexOf('\n\n')) >= 0) {
            const ev = buffer.slice(0, i)
            buffer = buffer.slice(i + 2)
            const id = /^id: (\d+)$/m.exec(ev)
            if (id) {
              last = id[1]
              refresh()
            }
          }
        }
      } catch {
        /* Polling remains available while the stream reconnects. */
      }
      if (!abort.signal.aborted) {
        setStream(false)
        timer = setTimeout(connect, 6000)
      }
    }
    void connect()
    return () => {
      abort.abort()
      clearTimeout(timer)
      clearTimeout(refreshTimer)
    }
  }, [base, refetch])
  async function act(j: Domain['Job'], action: 'cancel' | 'retry') {
    setPending(j.job_id)
    setError('')
    const params = {
      path: { project_id: project, job_id: j.job_id },
      header: uniqueHeader(),
    }
    try {
      if (action === 'cancel')
        read(
          await api.POST('/projects/{project_id}/jobs/{job_id}/cancel', {
            params,
            body: { reason: '작업 기록에서 실행 취소 요청' },
          }),
        )
      else
        read(
          await api.POST('/projects/{project_id}/jobs/{job_id}/retry', {
            params,
          }),
        )
      await refetch()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setPending('')
    }
  }
  return (
    <main className="sources-screen" data-testid="job-center">
      <h1>작업 기록</h1>
      <p role="status">{stream ? '실시간 연결됨' : '상태 조회로 갱신 중'}</p>
      {jobs.isPending && <p>실행 내역을 불러오는 중입니다.</p>}
      {(jobs.error || error) && (
        <p role="alert">
          {error || jobs.error?.message}{' '}
          <button onClick={() => void refetch()}>다시 조회</button>
        </p>
      )}
      {jobs.data?.items.length === 0 && (
        <p>이 프로젝트에는 실행한 작업이 없습니다.</p>
      )}
      {!jobs.error &&
        jobs.data?.items.map((j) => {
          const write =
            member.data?.role === 'owner' || member.data?.role === 'editor'
          const reviewer =
            member.data?.role === 'reviewer' &&
            [
              'fixed_export',
              'physical_analysis',
              'change_impact',
              'as_built_review',
              'requirement_extraction',
            ].includes(j.type)
          return (
            <article key={j.job_id}>
              <h3>
                {labels[j.type] || j.type} · {states[j.status]}
              </h3>
              <p>
                {j.review_context_id === current.data?.active_review_context_id
                  ? '선택 분기의 현재 검토 판본'
                  : '다른 판본 또는 분기'}{' '}
                · 시도 {j.attempt}
              </p>
              {j.status === 'failed' && <p>{recovery(j)}</p>}
              {j.type === 'project_clone' && j.result_id && (
                <a
                  href={
                    '?project=' + encodeURIComponent(j.result_id) + '&view=home'
                  }
                >
                  복제한 프로젝트 열기
                </a>
              )}
              {(write || reviewer) &&
                (retryable.has(j.type) ||
                  ['requirement_extraction', 'scene_proposal'].includes(
                    j.type,
                  )) &&
                ['queued', 'running'].includes(j.status) && (
                  <button
                    disabled={!!pending}
                    onClick={() => void act(j, 'cancel')}
                  >
                    작업 취소
                  </button>
                )}
              {(write || reviewer) &&
                retryable.has(j.type) &&
                ['cancelled', 'failed'].includes(j.status) && (
                  <button
                    disabled={!!pending}
                    onClick={() => void act(j, 'retry')}
                  >
                    같은 기준으로 재시도
                  </button>
                )}
              <details>
                <summary>실행 상세</summary>
                <p>실행 ID {j.job_id}</p>
                <p>검토 판본 {j.review_context_id}</p>
                {j.error_code && <p>오류 코드 {j.error_code}</p>}
              </details>
            </article>
          )
        })}
      <nav aria-label="작업 기록 페이지">
        {!!history.length && (
          <button
            onClick={() => {
              setCursor(history.at(-1))
              setHistory(history.slice(0, -1))
            }}
          >
            이전 기록 페이지
          </button>
        )}
        {jobs.data?.next_cursor && (
          <button
            onClick={() => {
              setHistory([...history, cursor])
              setCursor(jobs.data!.next_cursor!)
            }}
          >
            다음 기록 페이지
          </button>
        )}
      </nav>
    </main>
  )
}
