import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, loadStudio, memberPage, read, uniqueHeader } from './api'
import { Brand, projectURL } from './Projects'
import { sceneURL } from './SceneArchive'
import { sourcesURL } from './SourcesScreen'
import { ReviewExports } from './ReviewExports'
import { MergeReview } from './MergeReview'
import './review.css'

type IssueThread = { issue: Domain['Issue']; comments: Domain['Comment'][] }
export type MeetingData = Domain['MeetingSnapshot']
export function reviewURL(project: string, branch: string, context?: string) {
  const q = new URLSearchParams({ project, branch, view: 'meeting' })
  if (context) q.set('context', context)
  return '?' + q
}

export function ReviewCenter({
  project,
  branch,
}: {
  project: string
  branch: string
}) {
  const studio = useQuery({
    queryKey: ['meeting-studio', project, branch],
    queryFn: () => loadStudio(project, branch),
    retry: false,
  })
  const cid =
    new URLSearchParams(location.search).get('context') ||
    studio.data?.context.review_context_id ||
    ''
  const path = { project_id: project }
  const [approvalCursor, approvalPage] = useState<string>()
  const decisions = useQuery({
    queryKey: ['meeting-decisions', project, approvalCursor],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/approvals', {
          params: { path, query: { cursor: approvalCursor } },
        }),
      ),
  })
  const basis = useQuery({
    queryKey: ['meeting-active-basis', project, branch],
    queryFn: async () =>
      read(
        await api.GET(
          '/projects/{project_id}/branches/{branch_id}/impact-basis',
          { params: { path: { ...path, branch_id: branch } } },
        ),
      ),
  })
  const brief = useQuery({
    queryKey: ['briefing', project, branch, cid],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/briefing', {
          params: {
            path,
            query: { branch_id: branch, review_context_id: cid },
          },
        }),
      ),
    enabled: !!cid,
    retry: false,
  })
  const members = useQuery({
    queryKey: ['meeting-members', project],
    queryFn: () => memberPage(project),
  })
  const branches = useQuery({
    queryKey: ['meeting-branches', project],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/branches', {
          params: { path, query: { limit: 200 } },
        }),
      ),
  })
  const s = brief.data?.snapshot
  const [selected, choose] = useState(
    new URLSearchParams(location.search).get('entity') || '',
  )
  const [message, setMessage] = useState(''),
    [busy, setBusy] = useState(false)
  async function action(op: () => Promise<unknown>) {
    setBusy(true)
    setMessage('')
    try {
      await op()
      await Promise.all([brief.refetch(), decisions.refetch(), basis.refetch()])
      setMessage('기록을 저장했습니다.')
    } catch (e) {
      setMessage((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const role = studio.data?.membership.role,
    review = role === 'owner' || role === 'reviewer'
  const [issueTitle, title] = useState(''),
    [body, bodySet] = useState(''),
    [assignee, assign] = useState(''),
    [due, setDue] = useState('')
  const [requirement, pinRequirement] = useState(''),
    [anchor, pinAnchor] = useState(''),
    [finding, pinFinding] = useState(''),
    [links, pinLinks] = useState<Domain['ReviewLinks']>({})
  const [why, setWhy] = useState(''),
    [decision, setDecision] =
      useState<Domain['Approval']['decision']>('changes_requested')
  const [requestUser, requestTo] = useState(''),
    [unresolved, ack] = useState<string[]>([])
  const entity = s?.docs.scene.entities.find((e) => e.entity_id === selected)
  const position =
    entity &&
    (entity.geometry.type === 'point'
      ? entity.geometry.coordinates
      : entity.geometry.type === 'polygon'
        ? entity.geometry.rings[0][0]
        : entity.geometry.coordinates[0])
  return (
    <>
      <Brand>
        <a href={projectURL(project)}>스튜디오</a>
      </Brand>
      <main className="sources-screen meeting">
        <h1>회의 브리핑 · 출력 센터</h1>
        {(studio.error || brief.error) && (
          <p role="alert">{(studio.error || brief.error)?.message}</p>
        )}
        {message && <p role="status">{message}</p>}
        {brief.data && s && studio.data && (
          <>
            <h2>{studio.data.project.name}</h2>
            <label>
              검토 분기{' '}
              <select
                value={branch}
                onChange={(e) =>
                  location.assign(reviewURL(project, e.target.value))
                }
              >
                {branches.data?.items.map((b) => (
                  <option key={b.branch_id} value={b.branch_id}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              검토 판본{' '}
              <select
                value={cid}
                onChange={(e) =>
                  location.assign(reviewURL(project, branch, e.target.value))
                }
              >
                {s.history.map((v) => (
                  <option key={v.context_id} value={v.context_id}>
                    {v.context_id}
                  </option>
                ))}
              </select>
            </label>
            <strong>{brief.data.is_current ? '현재 판본' : '과거 판본'}</strong>
            <label>
              검토 대상{' '}
              <select value={selected} onChange={(e) => choose(e.target.value)}>
                <option value="">전체 장면</option>
                {s.docs.scene.entities.map((e) => (
                  <option key={e.entity_id} value={e.entity_id}>
                    {e.label} · {e.entity_id}
                  </option>
                ))}
              </select>
            </label>
            <details>
              <summary>고정 장면의 2D·3D 보기</summary>
              <SceneFrame
                project={project}
                revision={brief.data.scene_revision_id}
                context={cid}
                entity={selected}
              />
            </details>
            <section>
              <h2>검토 자료</h2>
              {[...new Set(s.report_rows.map((row) => row[0]))].map((group) => (
                <details key={group}>
                  <summary>{group}</summary>
                  <table>
                    <thead>
                      <tr>
                        {[
                          '항목',
                          '기준',
                          '결과',
                          '차이',
                          '단위',
                          '판정·가정',
                          '근거',
                        ].map((v) => (
                          <th key={v}>{v}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {s.report_rows
                        .filter((row) => row[0] === group)
                        .map((row, i) => (
                          <tr key={i}>
                            {row.slice(1).map((v, j) => (
                              <td key={j}>{v}</td>
                            ))}
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </details>
              ))}
              <details>
                <summary>원문 위치</summary>
                {s.evidence.map((e) => (
                  <p key={e.evidence_id}>
                    <a href={sourcesURL(project, null, e.evidence_id)}>
                      {e.quote || e.locator}
                    </a>{' '}
                    · {e.source_version_id}
                  </p>
                ))}
              </details>
            </section>
            <section>
              <h2>위치 의견과 조치</h2>
              {s.issues.map((t) => (
                <IssueCard
                  key={t.issue.issue_id}
                  {...t}
                  project={project}
                  canWrite={role !== 'viewer'}
                  review={review}
                  members={members.data?.items || []}
                  work={action}
                  busy={busy}
                  focus={() => choose(t.issue.entity_ids[0] || '')}
                />
              ))}
              {role !== 'viewer' && (
                <fieldset disabled={busy}>
                  <legend>새 의견</legend>
                  <label>
                    의견 제목{' '}
                    <input
                      value={issueTitle}
                      onChange={(e) => title(e.target.value)}
                    />
                  </label>
                  <label>
                    요청 내용{' '}
                    <textarea
                      value={body}
                      onChange={(e) => bodySet(e.target.value)}
                    />
                  </label>
                  <label>
                    담당자{' '}
                    <select
                      value={assignee}
                      onChange={(e) => assign(e.target.value)}
                    >
                      <option value="">미배정</option>
                      {members.data?.items.map((m) => (
                        <option key={m.user_id}>{m.user_id}</option>
                      ))}
                    </select>
                  </label>
                  <label>
                    검토 기한{' '}
                    <input
                      type="date"
                      value={due}
                      onChange={(e) => setDue(e.target.value)}
                    />
                  </label>
                  <details>
                    <summary>관련 요구·원문·업무 기록</summary>
                    <label>
                      관련 요구{' '}
                      <select
                        value={requirement}
                        onChange={(e) => pinRequirement(e.target.value)}
                      >
                        <option value="">미지정</option>
                        {s.docs.requirement_set.requirements.map((r) => (
                          <option
                            key={r.requirement_id}
                            value={r.requirement_id}
                          >
                            {r.text}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      원문{' '}
                      <select
                        value={anchor}
                        onChange={(e) => pinAnchor(e.target.value)}
                      >
                        <option value="">선택 객체의 근거</option>
                        {s.evidence.map((e) => (
                          <option key={e.evidence_id} value={e.evidence_id}>
                            {e.quote || e.locator}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      검사 판정{' '}
                      <select
                        value={finding}
                        onChange={(e) => pinFinding(e.target.value)}
                      >
                        <option value="">미지정</option>
                        {s.spatial.flatMap((r) =>
                          (r.result.findings || [])
                            .filter(
                              (f) =>
                                !selected || f.entity_ids.includes(selected),
                            )
                            .map((f) => (
                              <option
                                key={r.id + '/' + f.finding_id}
                                value={r.id + '/' + f.finding_id}
                              >
                                {f.message}
                              </option>
                            )),
                        )}
                      </select>
                    </label>
                    {(
                      [
                        ['impact_run_id', 'impact_run_ids', '변경 영향'],
                        ['as_built_run_id', 'as_built_run_ids', '준공 검토'],
                        [
                          'field_revision_id',
                          'field_revision_ids',
                          '현장 변경',
                        ],
                        ['receipt_id', 'receipt_ids', 'Apply 영수증'],
                      ] as const
                    ).map(([key, name, label]) => (
                      <label key={key}>
                        {label}
                        <select
                          value={links[key] || ''}
                          onChange={(e) =>
                            pinLinks({
                              ...links,
                              [key]: e.target.value || undefined,
                            })
                          }
                        >
                          <option value="">미지정</option>
                          {s.available[name].map((id) => (
                            <option key={id}>{id}</option>
                          ))}
                        </select>
                      </label>
                    ))}
                  </details>
                  <button
                    disabled={!issueTitle.trim() || !body.trim()}
                    onClick={() =>
                      action(async () => {
                        read(
                          await api.POST('/projects/{project_id}/issues', {
                            params: { path, header: uniqueHeader() },
                            body: {
                              branch_id: branch,
                              review_context_id: cid,
                              title: issueTitle,
                              description: body,
                              entity_ids: selected ? [selected] : [],
                              finding_ids: finding
                                ? [finding.split('/')[1]]
                                : [],
                              ...(finding
                                ? { check_run_id: finding.split('/')[0] }
                                : {}),
                              assignee_user_id: assignee || null,
                              evidence_ids: anchor
                                ? [anchor]
                                : entity?.evidence_ids || [],
                              requirement_ids: requirement ? [requirement] : [],
                              links,
                              ...(position ? { position } : {}),
                              ...(due ? { due_on: due } : {}),
                            },
                          }),
                        )
                        title('')
                        bodySet('')
                      })
                    }
                  >
                    의견 등록
                  </button>
                </fieldset>
              )}
            </section>
            <section>
              <h2>검토 요청과 결정</h2>
              {s.records.review_requests.map((r) => (
                <p key={r.review_request_id}>
                  {r.created_by} → {r.reviewer_user_ids.join(', ')} · {r.note}
                </p>
              ))}
              {s.records.approvals.map((a) => (
                <p key={a.approval_id}>
                  {a.decision} · {a.actor_user_id} · {a.reason} · {a.created_at}
                </p>
              ))}
              <details>
                <summary>과거 결정과 당시 판본</summary>
                {decisions.data?.items
                  .filter((a) => (a.branch_id ?? 'branch_main') === branch)
                  .map((a) => (
                    <p key={a.approval_id}>
                      <a href={reviewURL(project, branch, a.review_context_id)}>
                        {a.decision} · {a.review_context_id}
                      </a>{' '}
                      ·{' '}
                      {a.branch_version === basis.data?.branch_version &&
                      a.review_context_id ===
                        studio.data?.context.review_context_id
                        ? '현재 기준'
                        : '당시 기준'}{' '}
                      · {a.actor_user_id} · {a.reason} · {a.created_at}
                    </p>
                  ))}
                {approvalCursor && (
                  <button onClick={() => approvalPage(undefined)}>
                    최신 결정
                  </button>
                )}
                {decisions.data?.next_cursor && (
                  <button
                    onClick={() => approvalPage(decisions.data!.next_cursor!)}
                  >
                    이전 결정
                  </button>
                )}
              </details>
              {role !== 'viewer' && (
                <fieldset disabled={busy}>
                  <label>
                    검토 또는 결정 사유{' '}
                    <textarea
                      value={why}
                      onChange={(e) => setWhy(e.target.value)}
                    />
                  </label>
                  <label>
                    검토자{' '}
                    <select
                      value={requestUser}
                      onChange={(e) => requestTo(e.target.value)}
                    >
                      <option value="">검토자 선택</option>
                      {members.data?.items
                        .filter((m) => ['owner', 'reviewer'].includes(m.role))
                        .map((m) => (
                          <option key={m.user_id}>{m.user_id}</option>
                        ))}
                    </select>
                  </label>
                  <button
                    disabled={!requestUser || !why.trim()}
                    onClick={() =>
                      action(async () =>
                        read(
                          await api.POST(
                            '/projects/{project_id}/review-requests',
                            {
                              params: { path, header: uniqueHeader() },
                              body: {
                                branch_id: branch,
                                review_context_id: cid,
                                reviewer_user_ids: [requestUser],
                                note: why,
                              },
                            },
                          ),
                        ),
                      )
                    }
                  >
                    검토 요청
                  </button>
                  {review && brief.data.is_current && (
                    <>
                      <label>
                        제품 내 검토 결정{' '}
                        <select
                          value={decision}
                          onChange={(e) =>
                            setDecision(e.target.value as typeof decision)
                          }
                        >
                          {Object.entries({
                            approved_for_planning: '기획 승인',
                            approved_with_conditions: '조건부 승인',
                            changes_requested: '수정 요청',
                            rejected: '거절',
                          }).map(([v, t]) => (
                            <option key={v} value={v}>
                              {t}
                            </option>
                          ))}
                        </select>
                      </label>
                      {s.spatial
                        .flatMap((r) => r.result.findings || [])
                        .filter(
                          (f, i, arr) =>
                            ['fail', 'unknown'].includes(f.outcome) &&
                            arr.findIndex(
                              (x) => x.finding_id === f.finding_id,
                            ) === i,
                        )
                        .map((f) => (
                          <label key={f.finding_id}>
                            <input
                              type="checkbox"
                              checked={unresolved.includes(f.finding_id)}
                              onChange={(e) =>
                                ack(
                                  e.target.checked
                                    ? [...unresolved, f.finding_id]
                                    : unresolved.filter(
                                        (x) => x !== f.finding_id,
                                      ),
                                )
                              }
                            />
                            {f.outcome} · {f.message}
                          </label>
                        ))}
                      <button
                        disabled={
                          !why.trim() || !s.request.check_run_ids.length
                        }
                        onClick={() =>
                          action(async () =>
                            read(
                              await api.POST(
                                '/projects/{project_id}/approvals',
                                {
                                  params: {
                                    path,
                                    header: {
                                      ...uniqueHeader(),
                                      'If-Match': studio.data!.etag,
                                    },
                                  },
                                  body: {
                                    branch_id: branch,
                                    review_context_id: cid,
                                    check_run_ids: s.request.check_run_ids,
                                    analysis_run_ids:
                                      s.request.analysis_run_ids,
                                    quantity_run_id: s.request.quantity_run_id,
                                    selection: s.request.selection,
                                    decision,
                                    reason: why,
                                    unresolved_finding_ids: unresolved,
                                  },
                                },
                              ),
                            ),
                          )
                        }
                      >
                        결정 기록
                      </button>
                    </>
                  )}
                </fieldset>
              )}
            </section>
            {role !== 'viewer' &&
              role !== 'reviewer' &&
              brief.data.is_current && (
                <MergeReview
                  project={project}
                  studio={studio.data}
                  branches={branches.data?.items || []}
                  history={s.history}
                />
              )}
            <ReviewExports
              key={cid}
              project={project}
              branch={branch}
              data={s}
              liveVersion={basis.data?.branch_version}
              selected={selected}
              canWrite={role !== 'viewer'}
            />
          </>
        )}
      </main>
    </>
  )
}
function SceneFrame({
  project,
  revision,
  context,
  entity,
}: {
  project: string
  revision: string
  context: string
  entity: string
}) {
  const url = sceneURL(project, revision, entity, undefined, context)
  return (
    <>
      <a href={url}>고정 장면 열기</a>
      <iframe loading="lazy" title="검토 장면 2D·3D" src={url} />
    </>
  )
}
function IssueCard({
  project,
  issue,
  comments,
  canWrite,
  review,
  members,
  work,
  busy,
  focus,
}: IssueThread & {
  project: string
  canWrite: boolean
  review: boolean
  members: Domain['Member'][]
  busy: boolean
  focus: () => void
  work: (op: () => Promise<unknown>) => Promise<void>
}) {
  const [text, set] = useState(''),
    [reply, to] = useState(''),
    [receipt, link] = useState(''),
    [assigned, assign] = useState(issue.assignee_user_id || ''),
    [status, change] = useState(issue.status)
  const path = { project_id: project, issue_id: issue.issue_id }
  return (
    <article>
      <h3>{issue.title}</h3>
      <p>{issue.description}</p>
      <p>
        {issue.status} · 담당 {issue.assignee_user_id || '미배정'} · 기한{' '}
        {issue.due_on || '미지정'} · {issue.created_by} {issue.created_at}
      </p>
      {issue.entity_ids.length > 0 && (
        <button onClick={focus}>대상 객체 선택</button>
      )}
      {comments.map((c) => (
        <p key={c.comment_id}>
          {c.reply_to ? '답변 · ' : ''}
          {c.author_user_id} · {c.body} · {c.created_at}
        </p>
      ))}
      <details>
        <summary>조치 이력</summary>
        {issue.history?.map((h, i) => (
          <p key={i}>
            {h.actor} · {h.status} · {h.reason} · {h.updated_at}
          </p>
        ))}
        {issue.action_receipt_ids?.map((r) => (
          <p key={r}>Apply · {r}</p>
        ))}
      </details>
      {canWrite && (
        <fieldset disabled={busy}>
          <label>
            댓글 또는 조치 사유{' '}
            <input value={text} onChange={(e) => set(e.target.value)} />
          </label>
          <label>
            답변 대상{' '}
            <select value={reply} onChange={(e) => to(e.target.value)}>
              <option value="">새 댓글</option>
              {comments.map((c) => (
                <option key={c.comment_id} value={c.comment_id}>
                  {c.body}
                </option>
              ))}
            </select>
          </label>
          <button
            disabled={!text.trim()}
            onClick={() =>
              work(async () => {
                read(
                  await api.POST(
                    '/projects/{project_id}/issues/{issue_id}/comments',
                    {
                      params: { path, header: uniqueHeader() },
                      body: {
                        body: text,
                        ...(reply ? { reply_to: reply } : {}),
                      },
                    },
                  ),
                )
                set('')
              })
            }
          >
            댓글 저장
          </button>
          <label>
            처리 상태{' '}
            <select
              value={status}
              onChange={(e) => change(e.target.value as typeof status)}
            >
              {(review
                ? ['open', 'acknowledged', 'resolved', 'waived']
                : ['open', 'acknowledged']
              ).map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label>
            조치 담당{' '}
            <select value={assigned} onChange={(e) => assign(e.target.value)}>
              <option value="">미배정</option>
              {members.map((m) => (
                <option key={m.user_id}>{m.user_id}</option>
              ))}
            </select>
          </label>
          <label>
            조치 Apply 영수증{' '}
            <input value={receipt} onChange={(e) => link(e.target.value)} />
          </label>
          <button
            onClick={() =>
              work(async () =>
                read(
                  await api.PATCH('/projects/{project_id}/issues/{issue_id}', {
                    params: { path, header: uniqueHeader() },
                    body: {
                      status,
                      expected_version: issue.review_version,
                      resolution_reason: text || null,
                      assignee_user_id: assigned || null,
                      ...(receipt ? { receipt_id: receipt } : {}),
                    },
                  }),
                ),
              )
            }
          >
            조치 기록
          </button>
        </fieldset>
      )}
    </article>
  )
}
