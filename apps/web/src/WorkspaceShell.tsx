import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, loadStudio, read } from './api'
import type { Domain } from '@groundcheck/contracts'

export function workspaceURL(
  project: string,
  view: string,
  branch = 'branch_main',
  extra: Record<string, string> = {},
) {
  const params = new URLSearchParams({ project, view, ...extra })
  if (branch !== 'branch_main') params.set('branch', branch)
  return '?' + params
}
const paths = {
  home: 'M3 10.5 12 3l9 7.5V21h-6v-7H9v7H3z',
  sources: 'M3 6h7l2 2h9v11H3z M3 8h8',
  requirements: 'M6 3h9l4 4v14H6z M15 3v5h4 M9 12h7 M9 16h5',
  studio: 'M3 16 15 4l5 5L8 21H3z M11 8l5 5 M4 15l5 5',
  impact: 'M4 20V6 M4 20h16 M7 15l4-5 4 2 5-7',
  alternatives: 'M5 4h6v5H5z M13 15h6v5h-6z M8 9v8h5 M11 6h5v5',
  field: 'm3 10 9-6 9 6 M6 10v10h12V10 M10 20v-6h4v6',
  meeting: 'M3 4h18v13H9l-5 4v-4H3z M7 9h10 M7 12h6',
  exports: 'M5 3h10l4 4v6 M15 3v5h4 M12 12v8 M9 17l3 3 3-3 M4 15v6h4',
  settings: 'M3 7h6m4 0h8 M3 17h10m4 0h4 M9 4v6h4V4z M13 14v6h4v-6z',
  jobs: 'M4 6h3v3H4z M10 7h10 M4 15h3v3H4z M10 16h10',
  benchmark: 'M3 20h18 M6 17v-4 M12 17V7 M18 17V4',
  menu: 'M3 6h18 M3 12h18 M3 18h18',
  back: 'm10 6-6 6 6 6 M4 12h16',
  close: 'm6 6 12 12 M18 6 6 18',
  arrow: 'M5 12h14 M14 7l5 5-5 5',
} as const
type IconName = keyof typeof paths
export function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.55"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={paths[name]} />
    </svg>
  )
}
const groups: { title: string; items: [IconName, string][] }[] = [
  {
    title: '프로젝트',
    items: [
      ['home', '프로젝트 홈'],
      ['sources', '자료 반입'],
      ['requirements', '요구사항 검수'],
    ],
  },
  {
    title: '설계 검토',
    items: [
      ['studio', '설계 스튜디오'],
      ['impact', '변경 영향·경제성'],
      ['alternatives', '대안 비교'],
      ['field', '현장·준공 검토'],
    ],
  },
  {
    title: '결정 및 납품',
    items: [
      ['meeting', '회의·승인'],
      ['exports', '보고서·내보내기'],
    ],
  },
  {
    title: '관리',
    items: [
      ['jobs', '작업 현황'],
      ['benchmark', '동일 과업 실험'],
      ['settings', '프로젝트 설정'],
    ],
  },
]
export const policyText: Record<Domain['Project']['data_policy'], string> = {
  synthetic_only: '합성 자료 전용',
  external_ai_allowed: '외부 전송 검토 가능',
  external_ai_disabled: '외부 AI 전송 차단',
}
export function useWorkspaceVersion(project: string, branch: string) {
  const path = { project_id: project }
  return useQuery({
    queryKey: ['workspace-version', project, branch],
    queryFn: async () => {
      const [pr, br, me] = await Promise.all([
        api.GET('/projects/{project_id}', { params: { path } }),
        api.GET('/projects/{project_id}/branches/{branch_id}', {
          params: { path: { ...path, branch_id: branch } },
        }),
        api.GET('/projects/{project_id}/membership', { params: { path } }),
      ])
      return { project: read(pr), branch: read(br), member: read(me) }
    },
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: true,
  })
}
export function WorkspaceShell({
  project,
  branch,
  view,
  children,
}: {
  project: string
  branch: string
  view: string
  children: ReactNode
}) {
  const [open, toggle] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLElement>(null)
  const version = useWorkspaceVersion(project, branch)
  const params = new URLSearchParams(location.search)
  const pinned = params.get('context') || params.get('reviewContext')
  const selectedView = view === 'scene' ? 'studio' : view
  const label =
    view === 'scene'
      ? '저장된 장면'
      : groups
          .flatMap((g) => g.items)
          .find(([key]) => key === selectedView)?.[1] || '설계 스튜디오'
  const cachedStudio = useQuery({
    queryKey: ['studio', project, branch],
    queryFn: () => loadStudio(project, branch),
    enabled: false,
  })
  const versionData = version.data
  const activeBranch =
    cachedStudio.data &&
    versionData &&
    cachedStudio.data.branch.branch_version > versionData.branch.branch_version
      ? cachedStudio.data.branch
      : versionData?.branch
  const state =
    view === 'scene'
      ? '고정 장면'
      : pinned && pinned !== activeBranch?.active_review_context_id
        ? '과거 판본'
        : activeBranch?.is_evaluated
          ? '평가 후보'
          : null
  useEffect(() => {
    document.title = label + ' · GroundCheck Studio'
  }, [label])
  useEffect(() => {
    if (!open) return
    menu.current?.querySelector<HTMLElement>('button,a')?.focus()
    function handle(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        toggle(false)
        trigger.current?.focus()
        return
      }
      if (e.key !== 'Tab') return
      const elements = menu.current?.querySelectorAll<HTMLElement>('a,button')
      if (!elements?.length) return
      const first = elements[0],
        last = elements[elements.length - 1]
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault()
        last.focus()
      }
      if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault()
        first.focus()
      }
    }
    document.addEventListener('keydown', handle)
    return () => document.removeEventListener('keydown', handle)
  }, [open])
  return (
    <div className={'gc-app' + (open ? ' nav-open' : '')}>
      <a className="gc-skip" href="#workspace-content">
        본문으로 이동
      </a>
      {open && (
        <button
          className="gc-scrim"
          onClick={() => toggle(false)}
          aria-label="메뉴 닫기"
        />
      )}
      <aside className="gc-sidebar" ref={menu} id="work-navigation">
        <a className="gc-wordmark" href={location.pathname}>
          <span className="logo">
            <i />
            <i />
            <i />
          </span>
          <span>
            GroundCheck <small>Studio</small>
          </span>
        </a>
        <button
          className="gc-close"
          onClick={() => {
            toggle(false)
            trigger.current?.focus()
          }}
          aria-label="업무 메뉴 닫기"
        >
          <Icon name="close" />
        </button>
        <nav aria-label="업무 메뉴">
          {groups.map((g) => (
            <div key={g.title} className="gc-nav-group">
              <h2>{g.title}</h2>
              {g.items.map(([key, title]) => {
                const mainOnly = [
                  'impact',
                  'field',
                  'sources',
                  'requirements',
                ].includes(key)
                return (
                  <a
                    key={key}
                    href={workspaceURL(
                      project,
                      key,
                      mainOnly ? 'branch_main' : branch,
                      key === 'impact' ? { tab: 'runs' } : {},
                    )}
                    aria-current={key === selectedView ? 'page' : undefined}
                    title={
                      mainOnly && branch !== 'branch_main'
                        ? '프로젝트 기본안에서 열기'
                        : undefined
                    }
                  >
                    <Icon name={key} />
                    {title}
                  </a>
                )
              })}
            </div>
          ))}
        </nav>
        <a className="gc-switch-project" href={location.pathname}>
          <Icon name="back" />
          프로젝트 전환
        </a>
      </aside>
      <div className="gc-content" id="workspace-content">
        <div className="gc-bar">
          <button
            className="gc-menu"
            ref={trigger}
            aria-controls="work-navigation"
            aria-expanded={open}
            aria-label="업무 메뉴 열기"
            onClick={() => toggle(true)}
          >
            <Icon name="menu" />
          </button>
          <span className="gc-crumb">
            <a href={location.pathname}>프로젝트</a>
            <span aria-hidden="true">/</span>
            <a href={workspaceURL(project, 'home', branch)}>
              {versionData?.project.name ||
                (version.isError ? '접근 확인 필요' : '불러오는 중')}
            </a>
          </span>
          <div className="gc-scope">
            {versionData && (
              <>
                <span className="gc-branch">
                  {state || versionData.branch.name}{' '}
                  {!state && '· v' + activeBranch?.branch_version}
                </span>
                <span className="gc-policy">
                  {policyText[versionData.project.data_policy]}
                </span>
              </>
            )}
          </div>
        </div>
        {children}
      </div>
    </div>
  )
}
