import { useMutation, useQuery } from '@tanstack/react-query'
import { api, read, uniqueHeader } from './api'

const reasons: Record<string, string> = {
  AI_NOT_CONFIGURED: 'worker의 키와 모델 설정을 확인하세요.',
  AI_SPEND_NOT_APPROVED: '운영자가 직접 호출 및 비용 발생을 승인해야 합니다.',
  AI_MODEL_NOT_ALLOWED: '허용 모델 ID와 구조화 출력 권한을 확인하세요.',
  AI_AUTH_FAILED: 'worker 인증정보의 유효기간과 API 권한을 확인하세요.',
  AI_PROVIDER_CHANGED:
    '실행 대기 중 공급자 또는 모델이 변경됐습니다. 설정을 확인하고 새 실행을 요청하세요.',
  AI_REQUEST_REJECTED: '요청 형식과 모델의 구조화 출력 지원 여부를 확인하세요.',
  AI_PROVIDER_ERROR: '공급자 상태와 이 작업의 예약을 확인한 후 다시 시도하세요.',
  AI_BUDGET_NOT_CONFIGURED: '검증한 잔액·단가·팀 사용 한도를 등록하세요.',
  AI_BUDGET_EXHAUSTED: '팀의 현재 사용 가능 예산이 부족합니다.',
  AI_APPROVAL_EXPIRED: '신용 잔액과 모델 사용 기한을 다시 확인하세요.',
  AI_ACCOUNTING_PENDING: '공급자 사용 내역을 대조한 후 재시도하세요.',
  AI_TIMEOUT: '응답 대기 시간이 지났습니다. 재요청 전 예약 내역을 확인하세요.',
  AI_CONNECTION_FAILED: '연결을 확인하고 미정산 비용을 대조하세요.',
  AI_RATE_LIMITED: '공급자 한도를 확인한 후 다시 시도하세요.',
  AI_INVALID_OUTPUT: '응답 형식이 맞지 않습니다. 원문과 요청 범위를 검토하세요.',
  AI_REFUSED: '모델이 요청을 거절했습니다. 요청을 수정하거나 수동 검수하세요.',
  AI_INCOMPLETE: '출력이 중단됐습니다. 입력 범위를 좁혀 새 실행을 시작하세요.',
}
export function AiProvider({ project }: { project: string }) {
  const query = useQuery({
    queryKey: ['ai-provider', project],
    queryFn: () =>
      api
        .GET('/projects/{project_id}/ai-provider', {
          params: { path: { project_id: project } },
        })
        .then(read),
  })
  const p = query.data
  if (query.error) return <p role="alert">{query.error.message}</p>
  if (!p) return null
  return (
    <div data-testid="ai-provider">
      <strong>{p.provider === 'anthropic' ? 'Anthropic Claude' : 'OpenAI'}</strong>
      {' · '}
      {p.model ?? '모델 미설정'}
      {p.issue && <p>{reasons[p.issue] ?? p.issue}</p>}
      {p.provider === 'anthropic' && (
        <small>
          팀 가용 {p.available_usd ?? '미확인'} USD · 예약 {p.held_usd} USD · 반영
          사용액 {p.estimated_spent_usd} USD
        </small>
      )}
    </div>
  )
}
const states = {
  reserved: '예약 중',
  unresolved: '공급자 대조 필요',
  estimated: '가격표 기반 추정',
  released: '거부된 요청 · 예약 해제',
  unpriced: '단가 미등록',
  reconciled: '운영자 대조 완료',
  no_record: '공급자 전송 기록 없음',
}
const modes = {
  live: '라이브 AI',
  replay: '저장 응답 재생',
  local_rules: '로컬 규칙',
  manual: '수동 검수',
  synthetic_fixture: '합성 시험',
}
export function AiUsage({
  project,
  job,
  status,
  canCancel,
}: {
  project: string
  job: string
  status: string
  canCancel: boolean
}) {
  const cancel = useMutation({
    mutationFn: () =>
      api
        .POST('/projects/{project_id}/jobs/{job_id}/cancel', {
          params: {
            path: { project_id: project, job_id: job },
            header: uniqueHeader(),
          },
          body: { reason: '사용자가 실행을 취소했습니다.' },
        })
        .then(read),
  })
  const q = useQuery({
    queryKey: ['ai-run-usage', project, job, status],
    queryFn: () =>
      api
        .GET('/projects/{project_id}/jobs/{job_id}/ai-usage', {
          params: { path: { project_id: project, job_id: job } },
        })
        .then(read),
    refetchInterval: ['queued', 'running'].includes(status) ? 1500 : false,
  })
  const u = q.data
  if (q.error) return <p role="alert">{q.error.message}</p>
  if (!u) return null
  return (
    <details data-testid="ai-usage">
      <summary>실행 모드·사용량 · {modes[u.mode]}</summary>
      {canCancel && ['queued', 'running'].includes(status) && (
        <button
          type="button"
          disabled={cancel.isPending}
          onClick={() => cancel.mutate()}
        >
          실행 취소
        </button>
      )}
      {cancel.error && <p role="alert">{cancel.error.message}</p>}
      <p>
        {u.provider ?? '로컬 실행'} ·{' '}
        {u.actual_model ?? u.requested_model ?? '모델 없음'} · {states[u.state]}
      </p>
      {u.error_code && <p>{reasons[u.error_code] ?? u.error_code}</p>}
      {u.mode === 'live' && (
        <>
          <p>
            최대 예약 {u.reserved_usd ?? '미산정'} USD · 사용 비용{' '}
            {u.cost_usd ?? '미산정'} USD
          </p>
          {u.pricing && (
            <p>
              가격 기준 {u.pricing.as_of} · 백만 토큰당 입력{' '}
              {u.pricing.input_per_million}, 출력 {u.pricing.output_per_million} USD
            </p>
          )}
          {u.usage && (
            <ul>
              {Object.entries(u.usage).map(([k, v]) => (
                <li key={k}>
                  {k} · {v}
                </li>
              ))}
            </ul>
          )}
          {u.started_at && (
            <p>
              전송 시작 {u.started_at} · 응답 {u.finished_at ?? '미확인'}
              {u.finished_at &&
                ' · ' +
                  (
                    (Date.parse(u.finished_at) - Date.parse(u.started_at)) /
                    1000
                  ).toFixed(2) +
                  '초'}
            </p>
          )}
        </>
      )}
      <small>입력 SHA-256 · {u.input_sha256}</small>
    </details>
  )
}
