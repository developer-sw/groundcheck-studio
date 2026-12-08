import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { loadStudio } from './api'
import { Brand, projectURL, roles } from './Projects'
import { impactHistory } from './changeImpactApi'
import { branchBasis, fieldList, fieldProposalURL, fieldURL } from './fieldApi'
import {
  FieldRequest,
  reviewLabels,
  actionLabels,
  requestKinds,
  type FieldRecord,
  type FieldWrite,
} from './FieldRequest'
import { FieldDecisions, FieldAction, FieldHistory } from './FieldDecisions'
import { sceneURL } from './SceneArchive'
import { AsBuiltPanel } from './AsBuiltPanel'
import './impact.css'
import './field.css'
export function FieldScreen({ project }: { project: string }) {
  const query = new URLSearchParams(location.search),
    section = query.get('area') === 'asbuilt' ? 'asbuilt' : 'requests'
  const [selected, setSelected] = useState(query.get('request') ?? ''),
    [newForm, setNewForm] = useState(false)
  const [revising, setRevising] = useState(!!query.get('impactRun')),
    [epoch, refresh] = useState(0)
  const [failure, setError] = useState(''),
    [busy, setBusy] = useState(false),
    saving = useRef(false)
  const workspace = useQuery({
    queryKey: ['field-workspace', project, epoch],
    queryFn: async () => {
      const [studio, basis, records, runs] = await Promise.all([
        loadStudio(project),
        branchBasis(project),
        fieldList(project),
        impactHistory(project),
      ])
      return {
        studio,
        basis: basis.active_impact_basis_version_id,
        records,
        runs,
      }
    },
    retry: false,
  })
  const data = workspace.data,
    record = data?.records.find((r) => r.field_id === selected)
  const rev = record?.revisions.find(
    (r) => r.revision_id === record.revision_id,
  )
  function show(id: string) {
    setSelected(id)
    setRevising(false)
    setNewForm(!id)
    history.replaceState(null, '', fieldURL(project, id))
  }
  const save: FieldWrite = async (fn) => {
    if (saving.current) return
    setError('')
    setBusy(true)
    saving.current = true
    try {
      const row = await fn()
      show(row.field_id)
      refresh((v) => v + 1)
    } catch (err) {
      setError(err instanceof Error ? err.message : '저장 실패')
    } finally {
      setBusy(false)
      saving.current = false
    }
  }
  useEffect(() => {
    if (!selected && !newForm && data?.records.length)
      setSelected(data.records[0].field_id)
  }, [selected, newForm, data])
  const role = data?.studio.membership.role,
    open = data && !data.studio.project.archived
  const canWrite = !!open && (role === 'owner' || role === 'editor'),
    canReview = !!open && (role === 'owner' || role === 'reviewer')
  const run = rev?.impact_run_id
    ? data?.runs.find((r) => r.run_id === rev.impact_run_id)
    : undefined
  return (
    <>
      <Brand>
        <a href={'?' + new URLSearchParams({project, view:'meeting'})+'#exports'}>회의·출력</a>
        <a className="back-projects" href={projectURL(project)}>
          배치 스튜디오로
        </a>
      </Brand>
      <main className="impact-workspace field-workspace">
        <div className="project-heading">
          <div>
            <div className="project-path">
              <a href="/">프로젝트</a> / {data?.studio.project.name ?? project}
            </div>
            <h1>현장·준공 검토</h1>
          </div>
          {role && <span>{roles[role]}</span>}
        </div>
        <nav className="impact-tabs" aria-label="현장 업무">
          <a
            aria-current={section === 'requests' ? 'page' : undefined}
            href={fieldURL(project)}
          >
            현장 변경관리
          </a>
          <a
            aria-current={section === 'asbuilt' ? 'page' : undefined}
            href={fieldURL(project, undefined, 'asbuilt')}
          >
            준공도서 검토
          </a>
        </nav>
        {(failure || workspace.error) && (
          <div role="alert" className="alert">
            {failure || workspace.error?.message}{' '}
            <button
              onClick={() => {
                refresh((v) => v + 1)
                setError('')
              }}
            >
              최신 상태 다시 읽기
            </button>
          </div>
        )}
        {workspace.isPending && <p role="status">검토 기록을 읽는 중…</p>}
        {data &&
          (section === 'asbuilt' ? (
            <AsBuiltPanel
              studio={data.studio}
              basis={data.basis}
              records={data.records}
              canReview={canReview}
              canRun={!!open && role !== 'viewer'}
            />
          ) : (
            <div className="field-layout">
              <aside>
                <h2>변경 요청</h2>
                {canWrite && (
                  <button onClick={() => show('')}>새 변경 요청</button>
                )}
                {data.records.length === 0 && (
                  <p>등록된 변경 요청이 없습니다.</p>
                )}
                {data.records.map((r) => (
                  <button
                    className="field-item"
                    key={r.field_id}
                    aria-pressed={r.field_id === selected}
                    onClick={() => show(r.field_id)}
                  >
                    {
                      r.revisions.find((v) => v.revision_id === r.revision_id)
                        ?.request_text
                    }
                    <small>
                      {reviewLabels[r.review_status]} ·{' '}
                      {actionLabels[r.action_status]}
                    </small>
                  </button>
                ))}
              </aside>
              <section>
                {newForm && canWrite ? (
                  <>
                    <h2>현장 변경 요청 등록</h2>
                    <FieldRequest
                      studio={data.studio}
                      basis={data.basis}
                      record={null}
                      runs={data.runs}
                      busy={busy}
                      save={save}
                    />
                  </>
                ) : record && rev ? (
                  <div
                    data-testid="field-record"
                    data-field-id={record.field_id}
                  >
                    <h2>{rev.request_text}</h2>
                    <p>
                      {requestKinds[rev.request_kind]} · {rev.actor} ·{' '}
                      {new Date(rev.created_at).toLocaleString('ko-KR')}
                    </p>
                    <p>{rev.reason}</p>
                    <dl className="field-status">
                      <div>
                        <dt>검토 상태</dt>
                        <dd>{reviewLabels[record.review_status]}</dd>
                      </div>
                      <div>
                        <dt>현장 조치</dt>
                        <dd>{actionLabels[record.action_status]}</dd>
                      </div>
                      <div>
                        <dt>설계 반영</dt>
                        <dd>
                          {
                            {
                              never_applied: '미적용',
                              current: '적용 완료',
                              changed_since_apply: '적용 후 대상 변경',
                              reverted: '실행 취소됨',
                            }[record.design_status]
                          }
                        </dd>
                      </div>
                    </dl>
                    <div className="field-links">
                      {rev.target_entity_ids.map((id) => (
                        <a
                          key={id}
                          href={sceneURL(
                            project,
                            rev.base_scene_revision_id,
                            id,
                          )}
                          target="_blank"
                          rel="noreferrer"
                        >
                          {id} 2D·3D 위치
                        </a>
                      ))}
                    </div>
                    {canWrite && !record.application && (
                      <div className="field-actions">
                        <a
                          href={fieldProposalURL(
                            project,
                            record.field_id,
                            rev.target_entity_ids,
                          )}
                        >
                          배치 스튜디오에서 변경 제안
                        </a>
                        <button onClick={() => setRevising(!revising)}>
                          {revising ? '수정 접기' : '요청 수정·영향 연결'}
                        </button>
                      </div>
                    )}
                    {revising && canWrite && (
                      <FieldRequest
                        key={rev.revision_id}
                        studio={data.studio}
                        basis={data.basis}
                        record={record}
                        runs={data.runs}
                        busy={busy}
                        save={save}
                        initialRun={query.get('impactRun') ?? undefined}
                      />
                    )}
                    <FieldDecisions
                      key={record.field_id + record.version}
                      record={record}
                      run={run}
                      save={save}
                      busy={busy}
                      canWrite={canWrite}
                      canReview={canReview}
                    />
                    {(canWrite || canReview) && (
                      <FieldAction
                        key={record.field_id + record.version}
                        record={record}
                        save={save}
                        busy={busy}
                        canWrite={canWrite}
                        canReview={canReview}
                      />
                    )}
                    <FieldHistory record={record} />
                  </div>
                ) : (
                  <p>목록에서 변경 요청을 선택하세요.</p>
                )}
              </section>
            </div>
          ))}
      </main>
    </>
  )
}
