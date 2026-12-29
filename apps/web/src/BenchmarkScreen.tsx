import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader } from './api'
import { studioFetch } from './auth'
import './benchmark.css'

type Run = Domain['BenchmarkRun']
type Plan = Domain['CreateBenchmark']
type Entry = Domain['CreateBenchmarkObservation']
type Answer = Entry['answers'][number]
type Phase = keyof Entry['phase_ms']
const phases = {
  setup: '자료 준비',
  analysis: '분석',
  review: '검수',
  report: '보고 작성',
  provider_wait: '모델 대기',
}
const cohorts = {
  automation: '개발 자동 검산',
  developer: '개발자 직접 수행',
  practitioner: '현업 사용자 수행',
}
const sequence = {
  east_standard: '동측 일반 도구 → 서측 Studio',
  west_standard: '서측 일반 도구 → 동측 Studio',
  east_studio: '동측 Studio → 서측 일반 도구',
  west_studio: '서측 Studio → 동측 일반 도구',
}
const states = {
  running: '진행 중',
  completed: '완료',
  failed: '실패',
  interrupted: '중지',
  discontinued: '중단',
}
const methods = { standard: '일반 도구', studio: 'GroundCheck Studio' }
const fresh = (): Plan => ({
  pair_id: crypto.randomUUID(),
  edition: 'gc16-v2',
  period: 1,
  sequence: 'east_standard',
  participant: '',
  cohort: 'developer',
  skill: '',
  tools: '',
})
const pct = (n: number | null) =>
  n === null ? '분모 없음' : (100 * n).toFixed(1) + '%'
async function download(
  project: string,
  run: string,
  suffix: string,
  name: string,
) {
  const r = await studioFetch(
    '/api/v1/projects/' +
      encodeURIComponent(project) +
      '/benchmarks/' +
      encodeURIComponent(run) +
      '/' +
      suffix,
  )
  if (!r.ok) throw Error('파일을 열 수 없습니다. 프로젝트 권한을 확인하세요.')
  const u = URL.createObjectURL(await r.blob()),
    a = document.createElement('a')
  a.href = u
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(u), 3000)
}
export function BenchmarkScreen({ project }: { project: string }) {
  return <Workspace key={project} project={project} />
}
function Workspace({ project }: { project: string }) {
  const [plan, setPlan] = useState<Plan>(fresh),
    [run, select] = useState<Run | null>(null),
    [error, report] = useState(''),
    [busy, lock] = useState(false)
  const [reason, setReason] = useState(''),
    [cursor, setCursor] = useState<string>()
  const path = { project_id: project }
  const role = useQuery({
    queryKey: ['benchmark-role', project],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/membership', {
          params: { path },
        }),
      ),
  })
  const history = useQuery({
    queryKey: ['benchmark-history', project, cursor],
    queryFn: async () =>
      read(
        await api.GET('/projects/{project_id}/benchmarks', {
          params: { path, query: { limit: 15, cursor } },
        }),
      ),
  })
  const writable = !!role.data && role.data.role !== 'viewer'
  const crossed = run?.protocol.edition === 'gc16-v2'
  const coordinator =
    role.data?.role === 'owner' || role.data?.role === 'reviewer'
  const participant = writable && role.data?.user_id === run?.actor
  async function act(f: () => Promise<void>) {
    lock(true)
    report('')
    try {
      await f()
    } catch (e) {
      report((e as Error).message)
    } finally {
      lock(false)
    }
  }
  async function open(id: string) {
    select(
      read(
        await api.GET('/projects/{project_id}/benchmarks/{run_id}', {
          params: { path: { ...path, run_id: id } },
        }),
      ),
    )
    setReason('')
  }
  async function finish(status: 'completed' | 'discontinued') {
    if (!run) return
    await act(async () => {
      select(
        read(
          await api.POST('/projects/{project_id}/benchmarks/{run_id}/finish', {
            params: {
              path: { ...path, run_id: run.run_id },
              header: uniqueHeader(),
            },
            body: { status, reason },
          }),
        ),
      )
      await history.refetch()
    })
  }
  return (
    <main className="benchmark-page">
      <h1>동일 과업 비교</h1>
      <p>
        자료 확인부터 근거가 포함된 보고서 작성까지, 동일한 완료 조건으로 두
        방법을 비교합니다.
      </p>
      {!run &&
        writable &&
        history.data &&
        (plan.period === 2 || history.data.items.length === 0) && (
          <form
            onSubmit={(e) => {
              e.preventDefault()
              void act(async () => {
                select(
                  read(
                    await api.POST('/projects/{project_id}/benchmarks', {
                      params: { path, header: uniqueHeader() },
                      body: plan,
                    }),
                  ),
                )
                setPlan(fresh())
                setCursor(undefined)
                await history.refetch()
              })
            }}
          >
            <h2>{plan.period === 2 ? '두 번째 과업 시작' : '새 비교 실험'}</h2>
            <div className="benchmark-grid">
              <label>
                참여 코드
                <input
                  required
                  maxLength={50}
                  disabled={plan.period === 2}
                  pattern={
                    plan.edition === 'gc16-v2' ? '[DS][0-9]{3}' : undefined
                  }
                  value={plan.participant}
                  onChange={(e) =>
                    setPlan({ ...plan, participant: e.target.value })
                  }
                />
              </label>
              <label>
                수행 유형
                <select
                  disabled={plan.period === 2}
                  value={plan.cohort}
                  onChange={(e) =>
                    setPlan({
                      ...plan,
                      cohort: e.target.value as Plan['cohort'],
                    })
                  }
                >
                  {Object.entries(cohorts).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                숙련도·업무 경험
                <input
                  required
                  disabled={plan.period === 2}
                  value={plan.skill}
                  onChange={(e) => setPlan({ ...plan, skill: e.target.value })}
                />
              </label>
              <label>
                도구와 버전
                <input
                  required
                  value={plan.tools}
                  onChange={(e) => setPlan({ ...plan, tools: e.target.value })}
                />
              </label>
              {plan.edition === 'gc16-v2' && (
                <label>
                  배정 번호
                  <input
                    required
                    type="number"
                    min={0}
                    max={4294967295}
                    disabled={plan.period === 2}
                    value={plan.allocation_seed ?? ''}
                    onChange={(e) =>
                      setPlan({
                        ...plan,
                        allocation_seed:
                          e.target.value === ''
                            ? undefined
                            : Number(e.target.value),
                      })
                    }
                  />
                </label>
              )}
              <label>
                배정 순서
                <select
                  disabled={plan.period === 2}
                  value={plan.sequence}
                  onChange={(e) =>
                    setPlan({
                      ...plan,
                      sequence: e.target.value as Plan['sequence'],
                    })
                  }
                >
                  {Object.entries(sequence).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <p>
              진행표의 참여 코드와 배정 순서를 사용하세요.{' '}
              {plan.edition === 'gc16-v2' &&
                'GC16 v2 · 프로젝트당 한 쌍. 2차 시작 시 첫 자료 탭을 닫아 주세요.'}{' '}
              일반 도구 조건은 PDF 검색, Excel·스프레드시트, CAD 객체 조회를
              허용합니다.
            </p>
            <button disabled={busy}>배정 확인 후 시작</button>
          </form>
        )}
      {!run && (
        <section>
          <h2>기록된 실험</h2>
          {!!history.data?.groups?.length && (
            <details>
              <summary>원본·수행 유형별 측정값</summary>
              <p>
                같은 과업·정답·원본 해시끼리 집계했습니다. 중단한 기간은 완료
                시간의 중앙값에서 제외합니다.
              </p>
              <table>
                <thead>
                  <tr>
                    <th>자료 · 유형</th>
                    <th>방법</th>
                    <th>종료 표본</th>
                    <th>중단</th>
                    <th>완료 시간 중앙값</th>
                  </tr>
                </thead>
                <tbody>
                  {history.data.groups.map((g) => (
                    <tr key={[g.protocol_sha256, g.method, g.cohort].join('/')}>
                      <td>
                        {g.dataset_label} · {cohorts[g.cohort]}
                      </td>
                      <td>{methods[g.method]}</td>
                      <td>{g.samples}</td>
                      <td>{g.discontinued}</td>
                      <td>
                        {g.median_completed_ms === null
                          ? '미산정'
                          : (g.median_completed_ms / 1000).toFixed(2) + ' 초'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          )}
          <p>
            {history.isLoading
              ? '조회 중'
              : (history.error?.message ??
                (!history.data?.items.length ? '아직 기록이 없습니다.' : ''))}
          </p>
          {history.data?.items.map((r) => (
            <p key={r.run_id}>
              <button onClick={() => void act(() => open(r.run_id))}>
                {r.label} · {methods[r.method]} · {r.participant} · {r.period}차
                · {states[r.status]}
              </button>
            </p>
          ))}
          {cursor && (
            <button onClick={() => setCursor(undefined)}>최근 기록</button>
          )}
          {history.data?.next_cursor && (
            <button
              onClick={() => setCursor(history.data?.next_cursor ?? undefined)}
            >
              이전 기록
            </button>
          )}
        </section>
      )}
      {run && (
        <section key={run.run_id}>
          <button
            onClick={() => {
              select(null)
              setPlan(fresh())
            }}
          >
            실험 목록
          </button>
          <h2>
            {run.protocol.label} · {methods[run.plan.method]}
          </h2>
          <p>
            {run.plan.participant} · {cohorts[run.plan.cohort]} ·{' '}
            {run.plan.period}차 ·{' '}
            {states[run.sealed_status ?? run.result?.status ?? 'running']}
          </p>
          <details>
            <summary>시험 기준과 해시</summary>
            <p>
              {sequence[run.plan.sequence]} · {run.plan.tools}
            </p>
            <p>원본 {run.protocol.dataset_sha256}</p>
            {!crossed && <p>정답 {run.protocol.answer_sha256}</p>}
            <p>프로토콜 {run.protocol.protocol_sha256}</p>
          </details>
          <h3>시험 원본</h3>
          <p>첫 과업의 준비 시간 측정을 시작한 뒤 자료를 여세요.</p>
          <div className="benchmark-actions">
            {crossed && !run.sealed_status && (
              <p>
                모든 항목에서 확인할 수 없는 값은 자료 부족으로 기록하고 근거를
                선택하세요.{' '}
                {run.plan.method === 'studio' && (
                  <a
                    target="_blank"
                    rel="noopener"
                    href={
                      '/?' + new URLSearchParams({ project, view: 'sources' })
                    }
                  >
                    자료 검토 탭 열기
                  </a>
                )}
              </p>
            )}
            {run.protocol.files.map((f) => (
              <button
                key={f.name}
                onClick={() =>
                  void act(() =>
                    download(project, run.run_id, 'files/' + f.name, f.name),
                  )
                }
              >
                {f.name}
              </button>
            ))}
          </div>
          {participant && !run.result && !run.sealed_status && (
            <TaskForm
              run={run}
              onSave={async (body, key) => {
                read(
                  await api.POST(
                    '/projects/{project_id}/benchmarks/{run_id}/observations',
                    {
                      params: {
                        path: { ...path, run_id: run.run_id },
                        header: { 'Idempotency-Key': key },
                      },
                      body,
                    },
                  ),
                )
                await open(run.run_id)
              }}
            />
          )}
          <h3>과업 기록</h3>
          {!run.sealed_status && !run.observations.length && (
            <p>아직 기록된 과업이 없습니다.</p>
          )}
          {run.observations.map((o) => (
            <details key={o.observation_id}>
              <summary>
                {o.task} · {states[o.status]} ·{' '}
                {new Date(o.started_at).toLocaleTimeString()}
              </summary>
              <p>
                {o.note} {o.report}
              </p>
              {o.answers.map((a) => (
                <p key={a.key}>
                  {a.key} ·{' '}
                  {a.finding === 'unknown'
                    ? '자료 부족'
                    : a.finding === 'mismatch'
                      ? '불일치'
                      : '확인'}{' '}
                  · {a.value ?? '미산정'} · {a.sources.join(', ')}
                </p>
              ))}
            </details>
          ))}
          {participant && !run.result && !run.sealed_status && (
            <div className="benchmark-actions">
              <label>
                종료 사유
                <input
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </label>
              <button disabled={busy} onClick={() => void finish('completed')}>
                {crossed ? '기간 제출' : '채점 및 완료'}
              </button>
              <button
                disabled={busy || !reason.trim()}
                onClick={() => void finish('discontinued')}
              >
                중단 기록
              </button>
            </div>
          )}
          {run.result && (
            <>
              <h3>채점 결과</h3>
              <dl className="benchmark-grid">
                {Object.entries({
                  'TP / FP / FN': [
                    run.result.score.tp,
                    run.result.score.fp,
                    run.result.score.fn,
                  ].join(' / '),
                  정밀도: pct(run.result.score.precision),
                  재현율: pct(run.result.score.recall),
                  '원문 일치율': pct(run.result.score.evidence_rate),
                  '미확인 처리':
                    run.result.score.unknown_correct +
                    ' / ' +
                    run.result.score.unknown_expected,
                  '면적 절대 오차':
                    (run.result.score.area_error_m2 ?? '미측정') + ' ㎡',
                  '비용 절대 오차':
                    (run.result.score.cost_error_krw ?? '미측정') + ' 원',
                  '전체 경과':
                    (run.result.elapsed_ms / 1000).toFixed(1) + ' 초',
                }).map(([k, v]) => (
                  <div key={k}>
                    <dt>{k}</dt>
                    <dd>{v}</dd>
                  </div>
                ))}
              </dl>
            </>
          )}
          {run.sealed_status && (
            <p role="status">
              기록 저장 완료 ·{' '}
              {run.pair_closed ? '비교 종료' : '다음 기간을 준비하세요'}
            </p>
          )}
          {participant &&
            run.plan.period === 1 &&
            (run.result ||
              (run.sealed_status === 'completed' && !run.pair_closed)) && (
              <button
                onClick={() => {
                  const { method: _, ...old } = run.plan
                  setPlan({ ...old, period: 2, tools: '' })
                  select(null)
                }}
              >
                동일 참여자 2차 준비
              </button>
            )}
          {(!crossed || (run.pair_closed && coordinator)) && (
            <button
              onClick={() =>
                void act(() =>
                  download(
                    project,
                    run.run_id,
                    'raw',
                    'benchmark-' + run.run_id + '.json',
                  ),
                )
              }
            >
              원시 기록 JSON 저장
            </button>
          )}
        </section>
      )}
      {error && <p role="alert">{error}</p>}
    </main>
  )
}

type Task = Run['protocol']['tasks'][number]
const zeros = () => ({
  setup: 0,
  analysis: 0,
  review: 0,
  report: 0,
  provider_wait: 0,
})
function TaskForm({
  run,
  onSave,
}: {
  run: Run
  onSave: (entry: Entry, key: string) => Promise<void>
}) {
  const offline = run.protocol.edition === 'gc16-v2'
  const next = run.protocol.tasks.find(
    (t) =>
      run.observations.filter((o) => o.task === t.task).at(-1)?.status !==
      'completed',
  )
  const [id, setId] = useState<Task['task']>(next?.task ?? 'A'),
    [started, start] = useState(''),
    [phase, setPhase] = useState<Phase>('setup')
  const [answers, setAnswers] = useState<Record<string, Partial<Answer>>>({}),
    [status, setStatus] = useState<Entry['status']>('completed')
  const [actions, count] = useState(''),
    [note, memo] = useState(''),
    [summary, write] = useState(''),
    [mode, setMode] = useState<Entry['ai_mode']>(
      offline ? 'none' : 'unmeasured',
    ),
    [jobs, setJobs] = useState('')
  const [error, warn] = useState(''),
    [busy, lock] = useState(false)
  const times = useRef(zeros()),
    last = useRef(0),
    pending = useRef<{ body: Entry; key: string } | null>(null)
  const task = run.protocol.tasks.find((t) => t.task === id)!
  function patch(k: string, v: Partial<Answer>) {
    setAnswers((a) => ({ ...a, [k]: { ...a[k], ...v } }))
  }
  function stamp() {
    const t = performance.now()
    times.current[phase] += t - last.current
    last.current = t
  }
  async function record() {
    warn('')
    lock(true)
    try {
      if (!pending.current) {
        stamp()
        const items = task.items
          .filter((i) => answers[i.key]?.finding)
          .map((i) => ({
            key: i.key,
            finding: answers[i.key].finding!,
            value:
              answers[i.key].finding === 'unknown'
                ? null
                : answers[i.key].value || null,
            sources: answers[i.key].sources || [],
          }))
        pending.current = {
          body: {
            task: id,
            status,
            started_at: started,
            ended_at: new Date().toISOString(),
            phase_ms: Object.fromEntries(
              Object.entries(times.current).map(([k, v]) => [k, Math.floor(v)]),
            ) as Entry['phase_ms'],
            actions: actions === '' ? null : Number(actions),
            transport_calls: null,
            ai_mode: mode,
            ai_job_ids:
              mode === 'live' ? jobs.trim().split(/\s+/).filter(Boolean) : [],
            note,
            report: summary,
            answers: items,
          },
          key: crypto.randomUUID(),
        }
      }
      await onSave(pending.current.body, pending.current.key)
      pending.current = null
      start('')
      setAnswers({})
      memo('')
      write('')
      count('')
      setMode(offline ? 'none' : 'unmeasured')
      setJobs('')
      setStatus('completed')
      const following = run.protocol.tasks.find(
        (t) =>
          t.task !== id &&
          !run.observations.some(
            (o) => o.task === t.task && o.status === 'completed',
          ),
      )
      if (following) setId(following.task)
    } catch (e) {
      warn((e as Error).message)
      if (!(e instanceof TypeError)) pending.current = null
    } finally {
      lock(false)
    }
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        void record()
      }}
    >
      <h3>과업 관측</h3>
      <label>
        과업
        <select
          disabled={!!started}
          value={id}
          onChange={(e) => setId(e.target.value as Task['task'])}
        >
          {run.protocol.tasks.map((t) => (
            <option key={t.task} value={t.task}>
              {t.task} · {t.title}
            </option>
          ))}
        </select>
      </label>
      <p>{task.instruction}</p>
      {!started ? (
        <button
          type="button"
          onClick={() => {
            start(new Date().toISOString())
            last.current = performance.now()
            times.current = zeros()
            setPhase('setup')
          }}
        >
          과업 시간 측정 시작
        </button>
      ) : (
        <>
          <div className="benchmark-actions" aria-label="시간 측정 단계">
            {(Object.keys(phases) as Phase[]).map((p) => (
              <button
                type="button"
                key={p}
                aria-pressed={phase === p}
                onClick={() => {
                  stamp()
                  setPhase(p)
                }}
              >
                {phases[p]}
              </button>
            ))}
          </div>
          <div className="benchmark-grid">
            <label>
              시도 결과
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value as Entry['status'])}
              >
                {(['completed', 'failed', 'interrupted'] as const).map((v) => (
                  <option key={v} value={v}>
                    {states[v]}
                  </option>
                ))}
              </select>
            </label>
            <label>
              관측한 조작 횟수
              <input
                type="number"
                min="0"
                placeholder="미측정"
                value={actions}
                onChange={(e) => count(e.target.value)}
              />
            </label>
            {!offline && (
              <label>
                AI 실행 방식
                <select
                  value={mode}
                  onChange={(e) => setMode(e.target.value as Entry['ai_mode'])}
                >
                  {Object.entries({
                    unmeasured: '미측정',
                    none: '미사용',
                    replay: '저장 응답 재생',
                    local_rules: '로컬 규칙',
                    live: '실제 공급자',
                  }).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {mode === 'live' && (
              <label>
                원장의 작업 ID
                <input
                  required
                  value={jobs}
                  onChange={(e) => setJobs(e.target.value)}
                />
              </label>
            )}
          </div>
          {task.items.map((t) => (
            <fieldset key={t.key}>
              <legend>{t.label}</legend>
              <div className="benchmark-grid">
                <label>
                  판정
                  <select
                    required={status === 'completed'}
                    value={answers[t.key]?.finding || ''}
                    onChange={(e) =>
                      patch(t.key, {
                        finding: e.target.value as Answer['finding'],
                      })
                    }
                  >
                    <option value="">선택</option>
                    <option value="confirmed">확인·일치</option>
                    <option value="mismatch">불일치</option>
                    <option value="unknown">자료 부족</option>
                  </select>
                </label>
                <label>
                  관측값 ({t.unit})
                  <input
                    inputMode="decimal"
                    disabled={answers[t.key]?.finding === 'unknown'}
                    value={answers[t.key]?.value ?? ''}
                    onChange={(e) => patch(t.key, { value: e.target.value })}
                  />
                </label>
              </div>
              <details>
                <summary>
                  원문 위치 선택 ({answers[t.key]?.sources?.length || 0})
                </summary>
                <div className="benchmark-cites">
                  {run.protocol.files.flatMap((f) =>
                    f.locators.map((loc) => {
                      const name = f.name + '#' + loc
                      const a = answers[t.key]?.sources || []
                      return (
                        <label key={name}>
                          <input
                            type="checkbox"
                            checked={a.includes(name)}
                            onChange={(e) =>
                              patch(t.key, {
                                sources: e.target.checked
                                  ? [...a, name]
                                  : a.filter((v) => v !== name),
                              })
                            }
                          />
                          {name}
                        </label>
                      )
                    }),
                  )}
                </div>
              </details>
            </fieldset>
          ))}
          {id === 'D' && (
            <label>
              보고서 · 산식과 근거
              <textarea
                required={status === 'completed'}
                value={summary}
                onChange={(e) => write(e.target.value)}
              />
            </label>
          )}
          <label>
            관측 메모·실패 사유
            <textarea
              required={status !== 'completed'}
              value={note}
              onChange={(e) => memo(e.target.value)}
            />
          </label>
          <button disabled={busy}>이 시도 기록</button>
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </form>
  )
}
