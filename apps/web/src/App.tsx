import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { loadStudio } from './api'
import { Projects, ProjectSettings } from './Projects'
import { StudioScreen } from './StudioScreen'
import { SourcesScreen } from './SourcesScreen'
import { RequirementsScreen } from './RequirementsScreen'
import { SceneArchive } from './SceneArchive'
import { ImpactScreen } from './ImpactScreen'
import { FieldScreen } from './FieldScreen'
import { ReviewCenter } from './ReviewCenter'
import { WorkspaceShell } from './WorkspaceShell'
import { ProjectOverview } from './ProjectOverview'
import { BenchmarkScreen } from './BenchmarkScreen'
import { JobCenter } from './JobCenter'

function Settings({ project, branch }: { project: string; branch: string }) {
  const studio = useQuery({
    queryKey: ['studio', project, branch],
    queryFn: () => loadStudio(project, branch),
    retry: false,
  })
  return (
    <main className="settings-workspace">
      <h1>프로젝트 설정</h1>
      {studio.isError ? (
        <p role="alert">
          {studio.error.message}{' '}
          <button onClick={() => studio.refetch()}>다시 불러오기</button>
        </p>
      ) : studio.data ? (
        <ProjectSettings data={studio.data} refresh={studio.refetch} />
      ) : (
        <p role="status">설정을 읽는 중…</p>
      )}
    </main>
  )
}

export default function App() {
  useEffect(() => {
    function refreshRestoredPage(event: PageTransitionEvent) {
      if (event.persisted) location.reload()
    }
    window.addEventListener('pageshow', refreshRestoredPage)
    return () => window.removeEventListener('pageshow', refreshRestoredPage)
  }, [])
  const params = new URLSearchParams(location.search)
  const project = params.get('project')
  const branch = params.get('branch') || 'branch_main'
  if (!project) return <Projects />
  const view = params.get('view') || 'studio'
  const revision = params.get('revision')
  const scene = view === 'scene' && revision
  const source =
    view === 'sources' ||
    (view === 'studio' && (params.has('source') || params.has('evidence')))
  const route = scene ? (
    <SceneArchive project={project} revision={revision} />
  ) : source ? (
    <SourcesScreen projectId={project} />
  ) : view === 'home' ? (
    <ProjectOverview project={project} branch={branch} />
  ) : view === 'settings' ? (
    <Settings project={project} branch={branch} />
  ) : view === 'benchmark' ? (
    <BenchmarkScreen project={project} />
  ) : view === 'jobs' ? (
    <JobCenter project={project} branch={branch} />
  ) : view === 'meeting' || view === 'exports' ? (
    <ReviewCenter
      project={project}
      branch={branch}
      exportsOnly={view === 'exports' || location.hash === '#exports'}
    />
  ) : view === 'impact' ? (
    <ImpactScreen project={project} />
  ) : view === 'field' ? (
    <FieldScreen project={project} />
  ) : view === 'requirements' ? (
    <RequirementsScreen project={project} />
  ) : (
    <StudioScreen projectId={project} branchId={branch} />
  )
  if (scene && window.self !== window.top) return route
  return (
    <WorkspaceShell
      project={project}
      branch={branch}
      view={source ? 'sources' : view}
    >
      {route}
    </WorkspaceShell>
  )
}
