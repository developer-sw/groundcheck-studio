import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { Studio } from './api'
import { job as getJob } from './requirementsApi'
import { cancelJob, retryJob } from './sourceApi'
import {
  analyzerNames,
  getProfile,
  physicalRun,
  physicalRuns,
  startAnalysis,
  type Analyzer,
  type Feature,
} from './environmentApi'
import { EnvironmentProfile } from './EnvironmentProfile'
import { EnvironmentFeatures } from './EnvironmentFeatures'
import { runFreshness } from './AnalysisResults'
import './environment.css'

function param(name: string) {
  return new URLSearchParams(location.search).get(name)
}
function persist(name: string, value: string | null) {
  const url = new URL(location.href)
  if (value) url.searchParams.set(name, value)
  else url.searchParams.delete(name)
  history.replaceState(history.state, '', url)
}
const statuses = {
  queued: '대기',
  running: '분석 중',
  failed: '실패',
  cancelled: '취소됨',
  succeeded: '완료',
}
export function EnvironmentPanel({
  studio,
  target,
  entities,
  onFocus,
  onSelect,
  refresh,
}: {
  studio: Studio
  target: { contextId: string; sceneId: string }
  entities: Studio['scene']['entities']
  onFocus: (feature: Feature) => void
  onSelect: (feature: Feature, id: string) => void
  refresh: () => Promise<unknown>
}) {
  const { project_id: project, branch_id: branch } = studio.branch
  const current = studio.context.review_context_id
  const candidate = current !== target.contextId
  const canRun = !studio.project.archived && studio.membership.role !== 'viewer'
  const canEdit =
    !studio.project.archived &&
    !candidate &&
    ['owner', 'editor'].includes(studio.membership.role)
  const client = useQueryClient()
  const [analyzer, setAnalyzer] = useState<Analyzer>(() => {
    const k = param('analyzer')
    return k && Object.hasOwn(analyzerNames, k) ? (k as Analyzer) : 'soil_depth'
  })
  const [jobId, setJob] = useState(() => param('environmentJob'))
  const [selection, setSelection] = useState(() => param('analysisRun'))
  const [tab, setTab] = useState<'result' | 'profile'>('result')
  const completed = useRef<string | null>(null)
  function chooseRun(id: string | null) {
    setSelection(id)
    persist('analysisRun', id)
  }
  function chooseAnalyzer(key: Analyzer) {
    chooseRun(null)
    setAnalyzer(key)
    persist('analyzer', key)
  }
  const runs = useQuery({
    queryKey: [
      'environment-history',
      project,
      branch,
      current,
      target.contextId,
    ],
    queryFn: () => physicalRuns(project, branch),
    retry: false,
  })
  const job = useQuery({
    queryKey: ['environment-job', project, jobId],
    queryFn: () => getJob(project, jobId!),
    enabled: !!jobId,
    retry: false,
    refetchInterval: ({ state }) =>
      state.data && ['queued', 'running'].includes(state.data.status)
        ? 700
        : false,
  })
  useEffect(() => {
    if (
      job.data?.status === 'succeeded' &&
      completed.current !== job.data.job_id
    ) {
      completed.current = job.data.job_id
      void client.invalidateQueries({
        queryKey: ['environment-history', project, branch],
      })
    }
  }, [job.data, client, project, branch])
  const start = useMutation({
    mutationFn: () =>
      startAnalysis(project, branch, target.contextId, analyzer),
    onSuccess: (j) => {
      client.setQueryData(['environment-job', project, j.job_id], j)
      setJob(j.job_id)
      persist('environmentJob', j.job_id)
    },
    retry: false,
  })
  const matching = runs.data?.filter(
    (r) =>
      r.analyzer_key === analyzer && r.review_context_id === target.contextId,
  )
  const control = useMutation({
    mutationFn: ({ id, retry }: { id: string; retry: boolean }) =>
      (retry ? retryJob : cancelJob)(project, id),
    onSuccess: (updated) =>
      client.setQueryData(['environment-job', project, updated.job_id], updated),
    onSettled: (_data, _error, { id }) =>
      client.invalidateQueries({ queryKey: ['environment-job', project, id] }),
  })
  const selectedId =
    selection ??
    matching?.find((r) => r.analysis_run_id === job.data?.result_id)
      ?.analysis_run_id ??
    matching?.[0]?.analysis_run_id
  const result = useQuery({
    queryKey: [
      'environment-run',
      project,
      selectedId,
      current,
      target.contextId,
    ],
    queryFn: () => physicalRun(project, selectedId!),
    enabled: !!selectedId,
    retry: false,
    refetchInterval: ({ state }) =>
      state.data?.freshness === 'candidate' ? 5000 : false,
  })
  const activeProfile = studio.context.analysis_profile_version_id
  const resultProfileId = result.data?.context?.analysis_profile_version_id
  const profile = useQuery({
    queryKey: ['environment-profile', project, activeProfile],
    queryFn: () => getProfile(project, activeProfile),
    staleTime: Infinity,
    retry: false,
  })
  const historyProfile = useQuery({
    queryKey: ['environment-profile', project, resultProfileId],
    queryFn: () => getProfile(project, resultProfileId!),
    enabled: !!resultProfileId,
    staleTime: Infinity,
    retry: false,
  })
  const pending =
    start.isPending ||
    (!!jobId &&
      (job.isPending ||
        (!!job.data && ['queued', 'running'].includes(job.data.status))))
  const canStart =
    canRun && !pending && profile.data?.enabled_analyzers.includes(analyzer)
  return (
    <section
      className="analysis-panel environment-panel"
      id="environment-panel"
      data-testid="environment-panel"
      aria-label="환경 분석"
    >
      <header>
        <div>
          <h2>환경 분석</h2>
          <p>
            {candidate ? '승인 전 후보 장면' : '현재 저장 장면'} ·{' '}
            {target.sceneId}
          </p>
        </div>
      </header>
      <nav className="analysis-tabs" aria-label="환경 분석 화면">
        <button
          type="button"
          aria-pressed={tab === 'result'}
          onClick={() => setTab('result')}
        >
          분석 결과
        </button>
        <button
          type="button"
          aria-pressed={tab === 'profile'}
          onClick={() => setTab('profile')}
        >
          분석 프로필
        </button>
      </nav>
      {tab === 'profile' ? (
        profile.data && (
          <EnvironmentProfile
            key={current}
            project={project}
            studio={studio}
            initial={profile.data}
            canEdit={canEdit}
            refresh={refresh}
            versions={Array.from(
              new Set(
                (runs.data ?? []).flatMap((r) =>
                  r.context ? [r.context.analysis_profile_version_id] : [],
                ),
              ),
            )}
          />
        )
      ) : (
        <>
          <div className="environment-run-controls">
            <label>
              분석 종류
              <select
                aria-label="분석 종류"
                value={analyzer}
                onChange={(e) => chooseAnalyzer(e.target.value as Analyzer)}
              >
                {Object.entries(analyzerNames).map(([key, name]) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              disabled={!canStart}
              onClick={() => {
                chooseRun(null)
                start.mutate()
              }}
            >
              분석 실행
            </button>
          </div>
          {profile.data &&
            !profile.data.enabled_analyzers.includes(analyzer) && (
              <p>활성 프로필에서 이 분석을 사용하도록 설정하세요.</p>
            )}
          {job.data && (
            <p role="status" data-job-id={job.data.job_id}>
              분석 작업 · {statuses[job.data.status]}
              {job.data.error_code ? ' · ' + job.data.error_code : ''}
              {job.data.error_code === 'ENGINE_VERSION_CHANGED' &&
                ' · 현재 엔진으로 새 분석을 실행하세요.'}
              {canRun && job.data.type === 'physical_analysis' &&
                ['queued', 'running', 'failed', 'cancelled'].includes(job.data.status) &&
                job.data.error_code !== 'ENGINE_VERSION_CHANGED' && (
                  <button
                    type="button"
                    disabled={control.isPending}
                    onClick={() => control.mutate({
                      id: job.data.job_id,
                      retry: ['failed', 'cancelled'].includes(job.data.status),
                    })}
                  >
                    {['failed', 'cancelled'].includes(job.data.status) ? '같은 분석 재시도' : '분석 취소'}
                  </button>
                )}
            </p>
          )}
          {control.error && <p role="alert">{control.error.message}</p>}
          <label>
            분석 이력
            <select
              aria-label="분석 이력"
              value={selectedId ?? ''}
              onChange={(e) => {
                const id = e.target.value
                const key = runs.data?.find(
                  (r) => r.analysis_run_id === id,
                )?.analyzer_key
                if (key && Object.hasOwn(analyzerNames, key)) {
                  setAnalyzer(key as Analyzer)
                  persist('analyzer', key)
                }
                chooseRun(id || null)
              }}
            >
              <option value="">현재 검토 기준의 최근 실행</option>
              {(runs.data ?? []).map((r) => (
                <option key={r.analysis_run_id} value={r.analysis_run_id}>
                  {analyzerNames[r.analyzer_key as Analyzer] ?? r.analyzer_key}{' '}
                  · {r.freshness ? runFreshness[r.freshness] : '실행 기준'} ·{' '}
                  {r.analysis_run_id}
                </option>
              ))}
            </select>
          </label>
          {result.data ? (
            <EnvironmentFeatures
              key={result.data.analysis_run_id}
              project={project}
              run={result.data}
              profile={historyProfile.data}
              visible={
                result.data.review_context_id === target.contextId &&
                result.data.context?.scene_revision_id === target.sceneId
              }
              entities={entities}
              onFocus={onFocus}
              onSelect={onSelect}
            />
          ) : (
            !pending &&
            !runs.isPending &&
            !result.isFetching && (
              <p>이 기준과 분석 종류로 저장된 실행이 없습니다.</p>
            )
          )}
        </>
      )}
      {(start.error ||
        runs.error ||
        job.error ||
        result.error ||
        profile.error ||
        historyProfile.error) && (
        <p role="alert">
          {
            (
              start.error ??
              runs.error ??
              job.error ??
              result.error ??
              profile.error ??
              historyProfile.error
            )?.message
          }
        </p>
      )}
    </section>
  )
}
