import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api, read, memberPage, type Studio } from './api'
import { allPages } from './sourceApi'
import { sceneURL } from './SceneArchive'
import {
  createIssue,
  updateIssue,
  type Issue,
  type Check,
  type Finding,
} from './analysisApi'
import { evaluatorNames } from './AnalysisResults'

const states: Record<Issue['status'], string> = {
  open: '열림',
  acknowledged: '검토 중',
  resolved: '해결',
  waived: '예외 처리',
}
export type IssueOrigin = { run: Check; finding: Finding }
export function AnalysisIssues({
  studio,
  items,
  origin,
  onClose,
  refresh,
  onOpenRun,
}: {
  studio: Studio
  items: Issue[]
  origin: IssueOrigin | null
  onClose: () => void
  refresh: () => Promise<unknown>
  onOpenRun: (runId: string) => void
}) {
  const project = studio.project.project_id
  const role = studio.membership.role,
    canWrite = role !== 'viewer' && !studio.project.archived
  const members = useQuery({
    queryKey: ['analysis-members', project],
    queryFn: () => allPages((cursor) => memberPage(project, cursor)),
    enabled: canWrite,
    retry: false,
  })
  const people = (members.data ?? []).map((m) => m.user_id)
  return (
    <section className="analysis-issues">
      <h3>검토 이슈 · {items.length}</h3>
      {origin && canWrite && (
        <IssueForm
          key={origin.run.check_run_id + origin.finding.finding_id}
          studio={studio}
          people={people}
          origin={origin}
          onCancel={onClose}
          onSaved={async () => {
            await refresh()
            onClose()
          }}
        />
      )}
      {members.error && <p role="alert">{members.error.message}</p>}
      {items.map((issue) => (
        <IssueCard
          key={issue.issue_id}
          issue={issue}
          people={people}
          studio={studio}
          onSaved={refresh}
          onOpenRun={onOpenRun}
        />
      ))}
      {!items.length && !origin && <p>등록한 이슈가 없습니다.</p>}
    </section>
  )
}
function MemberInput({
  people,
  value,
  onChange,
}: {
  people: string[]
  value: string
  onChange: (v: string) => void
}) {
  return (
    <label>
      담당자{' '}
      <select
        aria-label="담당자"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">미지정</option>
        {[...new Set([...people, ...(value ? [value] : [])])].map((id) => (
          <option value={id} key={id}>
            {id}
          </option>
        ))}
      </select>
    </label>
  )
}
function IssueForm({
  studio,
  origin,
  people,
  onCancel,
  onSaved,
}: {
  studio: Studio
  origin: IssueOrigin
  people: string[]
  onCancel: () => void
  onSaved: () => Promise<unknown>
}) {
  const { run, finding } = origin
  const [title, setTitle] = useState(
    evaluatorNames[finding.evaluator_key ?? ''] ?? finding.rule_id,
  )
  const [desc, setDesc] = useState(finding.message)
  const [actor, setActor] = useState('')
  const add = useMutation({
    mutationFn: () =>
      createIssue(studio.project.project_id, {
        review_context_id: run.review_context_id,
        branch_id: studio.branch.branch_id,
        check_run_id: run.check_run_id,
        finding_ids: [finding.finding_id],
        entity_ids: finding.entity_ids,
        title: title.trim(),
        description: desc.trim(),
        assignee_user_id: actor || null,
      }),
    onSuccess: onSaved,
    retry: false,
  })
  return (
    <form
      className="analysis-issue-form"
      onSubmit={(e) => {
        e.preventDefault()
        if (title.trim() && desc.trim() && !add.isPending) add.mutate()
      }}
    >
      <label>
        이슈 제목{' '}
        <input
          required
          aria-label="이슈 제목"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      <label>
        이슈 설명{' '}
        <textarea
          required
          aria-label="이슈 설명"
          value={desc}
          onChange={(e) => setDesc(e.target.value)}
        />
      </label>
      <MemberInput people={people} value={actor} onChange={setActor} />
      {add.error && <p role="alert">{add.error.message}</p>}
      <div className="analysis-actions">
        <button
          className="action primary"
          disabled={add.isPending || !title.trim() || !desc.trim()}
        >
          이슈 등록
        </button>
        <button className="action" type="button" onClick={onCancel}>
          취소
        </button>
      </div>
    </form>
  )
}
function IssueCard({
  studio,
  issue,
  people,
  onSaved,
  onOpenRun,
}: {
  studio: Studio
  issue: Issue
  people: string[]
  onSaved: () => Promise<unknown>
  onOpenRun: (id: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [state, setState] = useState(issue.status)
  const [reason, setReason] = useState('')
  const [actor, setActor] = useState(issue.assignee_user_id ?? '')
  const role = studio.membership.role
  const final = state === 'resolved' || state === 'waived'
  const privileged = role === 'owner' || role === 'reviewer'
  const save = useMutation({
    mutationFn: () =>
      updateIssue(studio.project.project_id, issue.issue_id, {
        status: state,
        assignee_user_id: actor || null,
        resolution_reason: reason.trim() || null,
      }),
    onSuccess: async () => {
      await onSaved()
      setEditing(false)
    },
    retry: false,
  })
  const context = useQuery({
    queryKey: [
      'analysis-issue-context',
      studio.project.project_id,
      issue.review_context_id,
    ],
    queryFn: () =>
      issueContext(studio.project.project_id, issue.review_context_id),
    staleTime: Infinity,
  })
  return (
    <article
      data-testid="analysis-issue"
      data-issue-id={issue.issue_id}
      data-status={issue.status}
    >
      <div className="analysis-issue-title">
        <strong>{issue.title}</strong>
        <span>{states[issue.status]}</span>
      </div>
      <p>{issue.description}</p>
      <small>
        담당자 {issue.assignee_user_id ?? '미지정'}
        {issue.resolution_reason ? ' · ' + issue.resolution_reason : ''}
      </small>
      <div className="analysis-links">
        {issue.check_run_id && (
          <button
            className="action"
            onClick={() => onOpenRun(issue.check_run_id!)}
          >
            연결된 검사
          </button>
        )}
        {context.data && (
          <a
            target="_blank"
            rel="noreferrer"
            href={sceneURL(
              studio.project.project_id,
              context.data.scene_revision_id,
              issue.entity_ids[0],
            )}
          >
            이슈 시점 장면
          </a>
        )}
        {role !== 'viewer' && !studio.project.archived && (
          <button
            className="action"
            onClick={() => {
              setState(issue.status)
              setReason('')
              setActor(issue.assignee_user_id ?? '')
              setEditing(!editing)
            }}
          >
            이슈 수정
          </button>
        )}
      </div>
      {editing && (
        <form
          className="analysis-issue-form"
          onSubmit={(e) => {
            e.preventDefault()
            if (!save.isPending && (!final || (privileged && reason.trim())))
              save.mutate()
          }}
        >
          <label>
            이슈 상태{' '}
            <select
              aria-label="이슈 상태"
              value={state}
              onChange={(e) => setState(e.target.value as Issue['status'])}
            >
              {Object.entries(states).map(([key, label]) => (
                <option
                  key={key}
                  value={key}
                  disabled={!privileged && ['resolved', 'waived'].includes(key)}
                >
                  {label}
                </option>
              ))}
            </select>
          </label>
          <MemberInput people={people} value={actor} onChange={setActor} />
          <label>
            처리 사유{' '}
            <input
              aria-label="처리 사유"
              value={reason}
              required={final}
              onChange={(e) => setReason(e.target.value)}
            />
          </label>
          {save.error && <p role="alert">{save.error.message}</p>}
          <button
            className="action"
            disabled={
              save.isPending || (final && (!privileged || !reason.trim()))
            }
          >
            이슈 저장
          </button>
        </form>
      )}
      {!!issue.history?.length && (
        <details>
          <summary>처리 이력</summary>
          <ol>
            {issue.history.map((h, i) => (
              <li key={i}>
                {states[h.status]} · {h.actor} · {h.updated_at}
                {h.reason ? ' · ' + h.reason : ''}
              </li>
            ))}
          </ol>
        </details>
      )}
    </article>
  )
}
function issueContext(project_id: string, review_context_id: string) {
  return api
    .GET('/projects/{project_id}/contexts/{review_context_id}', {
      params: { path: { project_id, review_context_id } },
    })
    .then(read)
}
