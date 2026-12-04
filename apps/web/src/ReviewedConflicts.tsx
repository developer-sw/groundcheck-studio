import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import {
  compareCandidate,
  type Candidate,
  type Requirement,
} from './requirementsApi'

export const operators = {
  gte: '이상',
  gt: '초과',
  lte: '이하',
  lt: '미만',
  eq: '같음',
} as const
const titles = {
  incompatible: '양립 불가',
  version_choice: '개정안 선택 필요',
  duplicate: '동일 조건',
} as const

function condition(r: Requirement) {
  return [
    r.target,
    r.topic,
    ...r.values.map((v) =>
      [
        v.key,
        v.value ?? '미확인',
        v.unit,
        v.operator ? operators[v.operator] : '',
      ]
        .filter((s) => s !== '' && s != null)
        .join(' '),
    ),
  ]
    .filter(Boolean)
    .join(' · ')
}
export function ConflictIssues({
  issues,
  requirements,
}: {
  issues: Domain['RequirementConflictIssue'][]
  requirements: Requirement[]
}) {
  return (
    <ul className="req-issues">
      {issues.map((issue, i) => {
        const a = requirements.find(
          (r) => r.requirement_id === issue.subject_requirement_id,
        )
        const b = requirements.find(
          (r) => r.requirement_id === issue.requirement_id,
        )
        return (
          <li
            key={i}
            data-conflict-kind={issue.kind}
            data-against={issue.against}
          >
            <strong>{titles[issue.kind]}</strong> ·{' '}
            {issue.against === 'active_requirement'
              ? '현재 확정 요구와 비교'
              : issue.subject_requirement_id === issue.requirement_id
                ? '한 후보 안의 조건 비교'
                : '후보 간 비교'}
            <p>{issue.reason}</p>
            {(a?.requirement_id === b?.requirement_id ? [a] : [a, b]).map(
              (r, i) =>
                r && (
                  <div key={i}>
                    {r.text}
                    <small>
                      {condition(r)}
                      {r.scope_entity_ids.length
                        ? ' · 객체 ' + r.scope_entity_ids.join(', ')
                        : ''}
                    </small>
                  </div>
                ),
            )}
          </li>
        )
      })}
    </ul>
  )
}

export function CandidateComparison({
  project,
  base,
  candidate,
  draft,
  valid,
  peers,
  current,
}: {
  project: string
  base: string
  candidate: Candidate
  draft: Requirement
  valid: boolean
  peers: Candidate[]
  current: Requirement[]
}) {
  const input = JSON.stringify(draft)
  const [settled, setSettled] = useState(input)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(input), 300)
    return () => window.clearTimeout(timer)
  }, [input])
  const ready = valid && settled === input
  const compare = useQuery({
    queryKey: [
      'candidate-conflicts',
      project,
      base,
      candidate.requirement_candidate_id,
      settled,
      peers.map((p) => p.review?.review_id ?? null),
    ],
    queryFn: ({ signal }) =>
      compareCandidate(
        project,
        candidate.requirement_candidate_id,
        base,
        JSON.parse(settled) as Requirement,
        signal,
      ),
    enabled: ready,
    retry: false,
  })
  return (
    <div className="req-comparison" data-testid="final-condition-check">
      <strong>현재 검토 조건 비교</strong>
      {!valid ? (
        <p>요구 문장과 값을 입력하면 조건을 비교합니다.</p>
      ) : !ready || compare.isPending ? (
        <p>대상·범위·조건 비교 중</p>
      ) : compare.error ? (
        <p role="alert">
          {compare.error.message}{' '}
          <button onClick={() => void compare.refetch()}>조건 다시 비교</button>
        </p>
      ) : compare.data?.issues.length ? (
        <ConflictIssues
          issues={compare.data.issues}
          requirements={[
            draft,
            ...peers
              .filter(
                (p) =>
                  p.requirement_candidate_id !==
                  candidate.requirement_candidate_id,
              )
              .map((p) => p.review?.requirement ?? p.requirement),
            ...current,
          ]}
        />
      ) : (
        <p data-comparison="clear">
          {candidate.conflict_candidate_ids?.length
            ? '추출 당시 경고는 남아 있으며, 현재 검토 조건에서는 충돌이 없습니다.'
            : '현재 검토 조건에서 충돌이 없습니다.'}
        </p>
      )}
    </div>
  )
}
