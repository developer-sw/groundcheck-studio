import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useInfiniteQuery, useMutation } from '@tanstack/react-query'
import { api, read, type Studio } from './api'
import { objectives, type Generation } from './generationApi'
import { sceneURL } from './SceneArchive'

function openBranch(project: string, branch: string) {
  location.assign(
    '?' + new URLSearchParams({ project, branch, view: 'alternatives' }),
  )
}
export function GenerationBasis({
  studio,
  run,
  editable,
  busy,
  children,
  onSwitching,
}: {
  studio: Studio
  run?: Generation
  editable: boolean
  busy: boolean
  children: ReactNode
  onSwitching: (switching: boolean) => void
}) {
  const { project_id, branch_id } = studio.branch
  const [from, setFrom] = useState('')
  const [name, setName] = useState('')
  const [actionKey, setActionKey] = useState(() => crypto.randomUUID())
  useEffect(() => () => onSwitching(false), [onSwitching])
  const list = useInfiniteQuery({
    queryKey: ['generation-branches', project_id],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) =>
      api
        .GET('/projects/{project_id}/branches', {
          params: {
            path: { project_id },
            query: { cursor: pageParam, limit: 30 },
          },
        })
        .then(read),
    getNextPageParam: (p) => p.next_cursor ?? undefined,
  })
  const sources = useMemo(() => {
    const options = new Map<
      string,
      { label: string; revision: string; sourceBranch: string; version: number }
    >()
    const add = (
      id: string | undefined | null,
      label: string,
      revision: string | undefined | null,
      sourceBranch = branch_id,
      version = studio.branch.branch_version,
    ) => {
      if (id && revision && (!options.has(id) || sourceBranch !== branch_id))
        options.set(id, { label, revision, sourceBranch, version })
    }
    add(
      studio.context.review_context_id,
      '현재 저장 장면',
      studio.scene.scene_revision_id,
    )
    if (
      branch_id === 'branch_main' ||
      (!studio.branch.is_evaluated && studio.branch.branch_version > 1)
    ) {
      add(
        studio.parentContextId,
        '직전 저장 장면',
        studio.scene.parent_revision_id,
      )
    }
    if (run?.branch_id === branch_id) {
      add(
        run.review_context_id,
        '실행 당시 기준안',
        run.pins.base_context.scene_revision_id,
      )
      run.alternatives.forEach((a, i) => {
        if (a.constraint_status !== 'violated')
          add(
            a.preview.candidate_review_context_id,
            '안 ' +
              (i + 1) +
              ' · ' +
              (objectives[a.objective_profile_id] ?? a.objective_profile_id),
            a.preview.candidate_scene_revision_id,
            a.alternative_id,
            1,
          )
      })
    }
    return options
  }, [studio, run, branch_id])
  const branchList = list.data?.pages.flatMap((p) => p.items) ?? []
  const selected = sources.get(from)
  const fork = useMutation({
    mutationFn: async () => {
      if (!selected) throw new Error('분기를 만들 기준 장면을 선택하세요.')
      const body = {
        name: name.trim(),
        from_review_context_id: from,
        from_branch_id: selected.sourceBranch,
        from_branch_version: selected.version,
      }
      const branch = read(
        await api.POST('/projects/{project_id}/branches', {
          params: {
            path: { project_id },
            header: { 'Idempotency-Key': actionKey },
          },
          body,
        }),
      )
      openBranch(project_id, branch.branch_id)
    },
    retry: false,
  })
  return (
    <>
      <fieldset disabled={busy || fork.isPending}>
        <legend>생성 기준 장면</legend>
        <label>
          기준 장면
          <select
            aria-label="기준 장면"
            value={from ? 'fork:' + from : 'branch:' + branch_id}
            onChange={(e) => {
              const value = e.target.value
              if (value.startsWith('branch:')) {
                setFrom('')
                onSwitching(false)
                const next = value.slice(7)
                if (next !== branch_id) openBranch(project_id, next)
              } else {
                const id = value.slice(5)
                setFrom(id)
                setName(
                  '공간 대안 검토 · ' +
                    (sources.get(id)?.label ?? '장면') +
                    ' · ' +
                    id.slice(0, 8),
                )
                setActionKey(crypto.randomUUID())
                onSwitching(true)
                fork.reset()
              }
            }}
          >
            <optgroup label="저장된 분기에서 열기">
              <option value={'branch:' + branch_id}>
                {studio.branch.name} · 현재 v{studio.branch.branch_version}
                {studio.branch.is_evaluated && ' · 고정된 평가 후보'}
              </option>
              {branchList
                .filter((b) => b.branch_id !== branch_id && !b.is_evaluated)
                .map((b) => (
                  <option key={b.branch_id} value={'branch:' + b.branch_id}>
                    {b.name} · v{b.branch_version}
                  </option>
                ))}
            </optgroup>
            {editable && (
              <optgroup label="이 시점에서 시험 분기 만들기">
                {[...sources].map(([id, s]) => (
                  <option key={id} value={'fork:' + id}>
                    {s.label} · {s.revision}
                  </option>
                ))}
              </optgroup>
            )}
          </select>
        </label>
        {list.hasNextPage && (
          <button onClick={() => void list.fetchNextPage()}>
            분기 더 보기
          </button>
        )}
        {list.error && <p role="alert">{list.error.message}</p>}
        {selected && (
          <>
            <a
              target="_blank"
              rel="noreferrer"
              href={sceneURL(
                project_id,
                selected.revision,
                null,
                undefined,
                from,
              )}
            >
              선택한 과거 기준 2D·3D 열기
            </a>
            <label>
              시험 분기 이름
              <input
                value={name}
                onChange={(e) => {
                  setName(e.target.value)
                  setActionKey(crypto.randomUUID())
                }}
                maxLength={120}
              />
            </label>
            <button
              disabled={!name.trim() || !editable}
              onClick={() => fork.mutate()}
            >
              이 시점에서 시험 분기 만들기
            </button>
            {fork.error && <p role="alert">{fork.error.message}</p>}
          </>
        )}
        {!selected && (
          <p>
            {studio.branch.is_evaluated
              ? '읽기 전용 평가 후보'
              : '승인·저장 대상'}{' '}
            · {studio.branch.name} · v
            {studio.branch.branch_version} · {studio.scene.scene_revision_id}
          </p>
        )}
      </fieldset>
      {!from && children}
    </>
  )
}
