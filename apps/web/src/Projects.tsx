import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import {
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { ImpactPackForm } from './ImpactPackForm'
import { workspaceURL } from './WorkspaceShell'
import { CloneProject } from './CloneProject'
import {
  projectPage,
  createProject,
  updateProject,
  memberPage,
  setMember,
  type Studio,
} from './api'

export const roles = {
  owner: '소유자',
  editor: '편집자',
  reviewer: '검토자',
  viewer: '읽기 전용',
}
const policies = {
  synthetic_only: '합성 자료만 사용',
  external_ai_disabled: '외부 AI 사용 안 함',
  external_ai_allowed: '외부 AI 사용 허용',
}
type Policy = keyof typeof policies

export const projectURL = (id: string) =>
  '?' + new URLSearchParams({ project: id }).toString()
export function Brand({ children }: { children?: ReactNode }) {
  if (
    new URLSearchParams(location.search).has('project') &&
    window.self === window.top
  ) {
    return children ? <header className="gc-localbar">{children}</header> : null
  }
  return (
    <header className="brandbar">
      <a href={location.pathname} className="brand">
        <span className="logo">
          <i />
          <i />
          <i />
        </span>
        GroundCheck <em>Studio</em>
      </a>
      <div className="service-name">조경 계획 워크스페이스</div>
      {children}
    </header>
  )
}
function ProjectInputs({
  name,
  setName,
  policy,
  setPolicy,
}: {
  name: string
  setName: (s: string) => void
  policy: Policy
  setPolicy: (v: Policy) => void
}) {
  return (
    <>
      <label>
        프로젝트 이름
        <input
          required
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <label>
        자료 정책
        <select
          value={policy}
          onChange={(e) => setPolicy(e.target.value as Policy)}
        >
          {Object.entries(policies).map(([key, v]) => (
            <option key={key} value={key}>
              {v}
            </option>
          ))}
        </select>
      </label>
    </>
  )
}
export function Projects() {
  const [search, setSearch] = useState('')
  const [name, setName] = useState(''),
    [policy, setPolicy] = useState<Policy>('synthetic_only')
  const list = useInfiniteQuery({
    queryKey: ['projects'],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => projectPage(pageParam),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    retry: false,
  })
  const add = useMutation({
    mutationFn: () => createProject({ name: name.trim(), data_policy: policy }),
    onSuccess: (p) => location.assign(workspaceURL(p.project_id, 'home')),
    networkMode: 'always',
  })
  const query = search.trim().toLocaleLowerCase('ko-KR')
  const matches = list.data?.pages
    .flatMap((page) => page.items)
    .filter((p) => p.name.toLocaleLowerCase('ko-KR').includes(query))
  useEffect(() => {
    if (query && list.hasNextPage && !list.isFetching && !list.isError)
      void list.fetchNextPage()
  }, [
    query,
    list.hasNextPage,
    list.isFetching,
    list.isError,
    list.fetchNextPage,
  ])
  return (
    <>
      <Brand />
      <main className="gc-project-list">
        <div className="project-heading">
          <div>
            <div className="project-path">워크스페이스</div>
            <h1>프로젝트 목록</h1>
          </div>
        </div>
        <div className="project-home">
          <section>
            <h2>접근 가능한 프로젝트</h2>
            <label className="gc-library-search">
              이름 검색{' '}
              <input
                type="search"
                placeholder="프로젝트 이름으로 찾기"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </label>
            {list.isPending && (
              <p role="status" className="empty">
                프로젝트를 불러오고 있습니다.
              </p>
            )}
            {list.isError && (
              <div role="alert" className="alert">
                {list.error.message}
                <button onClick={() => list.refetch()}>다시 불러오기</button>
              </div>
            )}
            {!list.isError && (
              <div className="project-cards">
                {matches?.map((p) => (
                  <a
                    data-project-id={p.project_id}
                    key={p.project_id}
                    href={workspaceURL(p.project_id, 'home')}
                  >
                    <span className="project-mark" aria-hidden="true">
                      ▱
                    </span>
                    <div>
                      <strong>{p.name}</strong>
                      <small>
                        {policies[p.data_policy]}
                        {p.archived ? ' · 보관됨' : ''}
                      </small>
                    </div>
                    <span aria-hidden="true">↗</span>
                  </a>
                ))}
              </div>
            )}
            {list.data?.pages[0].items.length === 0 && (
              <p className="empty">아직 프로젝트가 없습니다.</p>
            )}
            {query &&
              !list.hasNextPage &&
              !list.isFetching &&
              matches?.length === 0 && (
                <p className="empty">일치하는 프로젝트가 없습니다.</p>
              )}
            {list.hasNextPage && (
              <button
                className="action"
                disabled={list.isFetching}
                onClick={() => list.fetchNextPage()}
              >
                프로젝트 더 보기
              </button>
            )}
          </section>
          <div className="project-create-options">
            <form
              className="tool-form"
              onSubmit={(event) => {
                event.preventDefault()
                add.mutate()
              }}
            >
              <h2>새 프로젝트</h2>
              <ProjectInputs {...{ name, setName, policy, setPolicy }} />
              <p>빈 장면과 합성 예시 카탈로그로 시작합니다.</p>
              {add.isError && <p role="alert">{add.error.message}</p>}
              <button
                className="action primary"
                disabled={!name.trim() || add.isPending}
              >
                프로젝트 만들기
              </button>
            </form>
            <ImpactPackForm />
          </div>
        </div>
      </main>
    </>
  )
}
export function ProjectSettings({
  data,
  refresh,
}: {
  data: Studio
  refresh: () => Promise<unknown>
}) {
  const { project, membership } = data,
    pid = project.project_id,
    owner = membership.role === 'owner'
  const [name, setName] = useState(project.name),
    [policy, setPolicy] = useState(project.data_policy)
  const [user, setUser] = useState(''),
    [role, setRole] = useState<keyof typeof roles>('viewer')
  const qc = useQueryClient()
  const members = useInfiniteQuery({
    queryKey: ['members', pid],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => memberPage(pid, pageParam),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    retry: false,
  })
  const metadata = useMutation({
    mutationFn: () =>
      updateProject(pid, { name: name.trim(), data_policy: policy }),
    networkMode: 'always',
    onSuccess: async () => {
      await refresh()
    },
  })
  const membershipEdit = useMutation({
    mutationFn: () => setMember(pid, user.trim(), role),
    networkMode: 'always',
    onSuccess: async () => {
      await Promise.all([
        refresh(),
        qc.invalidateQueries({ queryKey: ['members', pid] }),
      ])
    },
  })
  const submit = (event: FormEvent, run: () => void) => {
    event.preventDefault()
    run()
  }
  return (
    <section className="settings" aria-label="프로젝트 설정">
      <div className="settings-title">
        <h2>프로젝트 설정</h2>
        <span>내 역할 · {roles[membership.role]}</span>
      </div>
      <div className="settings-grid">
        <form
          className="tool-form"
          onSubmit={(e) => submit(e, () => metadata.mutate())}
        >
          <h3>프로젝트 정보</h3>
          <fieldset disabled={!owner || metadata.isPending}>
            <ProjectInputs {...{ name, setName, policy, setPolicy }} />
            {owner && (
              <button className="action" disabled={!name.trim()}>
                메타데이터 저장
              </button>
            )}
          </fieldset>
          {metadata.isError && <p role="alert">{metadata.error.message}</p>}
          {metadata.isSuccess && (
            <p role="status">프로젝트 정보를 저장했습니다.</p>
          )}
        </form>
        <div className="tool-form">
          <h3>프로젝트 멤버</h3>
          {members.isError ? (
            <p role="alert">{members.error.message}</p>
          ) : (
            <ul className="member-list">
              {members.data?.pages
                .flatMap((p) => p.items)
                .map((m) => (
                  <li key={m.user_id}>
                    <code>{m.user_id}</code>
                    <span>{roles[m.role]}</span>
                  </li>
                ))}
            </ul>
          )}
          {members.hasNextPage && (
            <button className="action" onClick={() => members.fetchNextPage()}>
              멤버 더 보기
            </button>
          )}
          {owner && (
            <form onSubmit={(e) => submit(e, () => membershipEdit.mutate())}>
              <fieldset disabled={membershipEdit.isPending}>
                <label>
                  사용자 ID
                  <input
                    value={user}
                    required
                    onChange={(e) => setUser(e.target.value)}
                    placeholder="기존 계정 ID"
                  />
                </label>
                <label>
                  멤버 역할
                  <select
                    value={role}
                    onChange={(e) =>
                      setRole(e.target.value as keyof typeof roles)
                    }
                  >
                    {Object.entries(roles).map(([key, v]) => (
                      <option key={key} value={key}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
                <button className="action" disabled={!user.trim()}>
                  역할 저장
                </button>
              </fieldset>
            </form>
          )}
          {membershipEdit.isError && (
            <p role="alert">{membershipEdit.error.message}</p>
          )}
          {membershipEdit.isSuccess && (
            <p role="status">역할을 저장했습니다.</p>
          )}
        </div>
      </div>
      {owner && <CloneProject data={data} />}
    </section>
  )
}
