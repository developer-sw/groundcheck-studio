import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { loadStudio } from './api'
import { Brand, projectURL, roles } from './Projects'
import { impactWorkspace } from './impactApi'
import { GraphPanel } from './ImpactGraphs'
import { ImpactBases } from './ImpactBases'
import { ImpactSources } from './ImpactSources'
import { ChangeImpactHistory } from './ChangeImpactResult'
import './impact.css'

const tabs = { graph: '관계 검수', basis: '업무 기준', sources: '부재·출처', runs: '변경 영향 이력' }
type Tab = keyof typeof tabs
function selectedTab(): Tab {
  const key = new URLSearchParams(location.search).get('tab')
  return key && Object.hasOwn(tabs, key) ? (key as Tab) : 'graph'
}
export function ImpactScreen({ project }: { project: string }) {
  const [tab, setTab] = useState<Tab>(selectedTab)
  const [error, setError] = useState(''),
    [busy, setBusy] = useState(false)
  const submitting = useRef(false)
  const workspace = useQuery({
    queryKey: ['impact-workspace', project],
    queryFn: async () => {
      const [studio, data] = await Promise.all([
        loadStudio(project),
        impactWorkspace(project),
      ])
      return { studio, data }
    },
    retry: false,
    refetchOnWindowFocus: false,
  })
  async function act(work: () => Promise<void>) {
    if (submitting.current) return
    submitting.current = true
    setBusy(true)
    setError('')
    try {
      await work()
      await workspace.refetch({ throwOnError: true })
    } catch (e) {
      setError(e instanceof Error ? e.message : '요청을 완료할 수 없습니다.')
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }
  const result = workspace.data
  const role = result?.studio.membership.role
  const editable = !!result && !result.studio.project.archived
  const props = result && {
    ...result,
    act,
    busy,
    write: editable && (role === 'owner' || role === 'editor'),
    review: editable && (role === 'owner' || role === 'reviewer'),
  }
  function select(next: Tab) {
    const url = new URL(location.href)
    url.searchParams.set('tab', next)
    history.replaceState(null, '', url)
    setTab(next)
  }
  const failure = error || workspace.error?.message
  return (
    <>
      <Brand>
        <a href={'?' + new URLSearchParams({project, view:'meeting'})+'#exports'}>회의·출력</a>
        <a className="back-projects" href={projectURL(project)}>
          배치 스튜디오로
        </a>
      </Brand>
      <main className="impact-workspace">
        <div className="project-heading">
          <div>
            <div className="project-path">
              <a href="/">프로젝트</a> / {result?.studio.project.name ?? project}
            </div>
            <h1>관계·업무 기준</h1>
          </div>
          {role && <span>{roles[role]}</span>}
        </div>
        <nav className="impact-tabs" aria-label="업무 검토 메뉴">
          {(Object.entries(tabs) as [Tab, string][]).map(([k, v]) => (
            <button key={k} aria-pressed={tab === k} onClick={() => select(k)}>
              {v}
            </button>
          ))}
        </nav>
        {failure && (
          <div role="alert" className="alert">
            {failure}
            <button
              onClick={() => {
                setError('')
                void workspace.refetch()
              }}
            >
              최신 상태 다시 읽기
            </button>
          </div>
        )}
        {workspace.isPending && <p role="status">프로젝트 기준을 불러오는 중…</p>}
        {props && (
          <>
            <datalist id="impact-pins">
              {[
                ...new Set([
                  ...props.data.provenances.map((p) => p.source.evidence_id),
                  ...props.studio.scene.entities.flatMap((e) => e.evidence_ids),
                ]),
              ].map((id) => (
                <option key={id}>{id}</option>
              ))}
            </datalist>
            {tab === 'graph' ? (
              <GraphPanel {...props} />
            ) : tab === 'basis' ? (
              <ImpactBases {...props} />
            ) : tab === 'runs' ? (
              <ChangeImpactHistory project={project} branchVersion={props.studio.branch.branch_version} />
            ) : (
              <ImpactSources {...props} />
            )}
          </>
        )}
      </main>
    </>
  )
}
