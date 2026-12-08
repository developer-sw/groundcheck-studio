import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import type { Studio } from './api'
import { checks, check, run } from './analysisApi'
import { approveDesign, waitJob } from './fieldApi'

export function DesignApproval({
  studio,
  canReview,
  busy,
  act,
}: {
  studio: Studio
  canReview: boolean
  busy: boolean
  act: (work: () => Promise<void>) => Promise<void>
}) {
  const [reason, setReason] = useState(''),
    [report, setReport] = useState<Domain['CheckRun'] | null>(null)
  const [ack, setAck] = useState<string[]>([])
  const current =
    report?.review_context_id === studio.context.review_context_id
      ? report
      : null
  const unresolved =
    current?.findings.filter(
      (f) => f.outcome === 'fail' || f.outcome === 'unknown',
    ) ?? []
  const hard = unresolved.filter((f) => f.enforcement === 'hard')
  return (
    <details data-testid="design-approval">
      <summary>현재 장면을 최종 설계 기준으로 승인</summary>
      <div className="field-form">
        <button
          disabled={busy || !canReview}
          onClick={() =>
            void act(async () => {
              const project = studio.project.project_id,
                cid = studio.context.review_context_id
              const prior = (
                await checks(project, studio.branch.branch_id)
              ).find(
                (r) =>
                  r.review_context_id === cid &&
                  r.status === 'succeeded' &&
                  !r.baseline_review_context_id,
              )
              const verified =
                prior ??
                (await check(
                  project,
                  await waitJob(
                    project,
                    await run(project, 'checks', { review_context_id: cid }),
                  ),
                ))
              setReport(verified)
              setAck([])
            })
          }
        >
          현재 설계 검사 확인
        </button>
        {current && (
          <>
            <p>
              검사 {current.check_run_id} · 미해결 필수 항목 {hard.length}건
            </p>
            {unresolved.map((f) => (
              <label key={f.finding_id}>
                <span>
                  <input
                    type="checkbox"
                    checked={ack.includes(f.finding_id)}
                    onChange={(e) =>
                      setAck(
                        e.target.checked
                          ? [...ack, f.finding_id]
                          : ack.filter((v) => v !== f.finding_id),
                      )
                    }
                  />
                  {f.enforcement === 'hard' ? '필수' : '참고'} · {f.message}
                </span>
              </label>
            ))}
            <label>
              설계 기준 승인 사유
              <textarea
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
            </label>
            <button
              disabled={
                busy ||
                !canReview ||
                !reason.trim() ||
                hard.some((f) => !ack.includes(f.finding_id))
              }
              onClick={() =>
                void act(async () => {
                  await approveDesign(studio.project.project_id, studio.etag, {
                    branch_id: studio.branch.branch_id,
                    review_context_id: studio.context.review_context_id,
                    check_run_ids: [current.check_run_id],
                    decision: ack.length
                      ? 'approved_with_conditions'
                      : 'approved_for_planning',
                    unresolved_finding_ids: ack,
                    reason: reason.trim(),
                  })
                  setReport(null)
                  setReason('')
                })
              }
            >
              설계 기준 승인 기록
            </button>
          </>
        )}
      </div>
    </details>
  )
}
