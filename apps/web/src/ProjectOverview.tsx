import { InspectionSummary } from './InspectionDesk'
import { useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read } from './api'
import { sources } from './sourceApi'
import { Icon, useWorkspaceVersion, workspaceURL } from './WorkspaceShell'
import { runFreshness } from './AnalysisResults'

type Scene = Domain['SceneRevision']
type Point = readonly number[]
function SitePreview({ scene }: { scene: Scene }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const el = canvas.current
    if (!el) return
    function draw() {
      if (!el) return
      const rect = el.getBoundingClientRect(),
        ratio = Math.min(2, window.devicePixelRatio || 1)
      const w = rect.width,
        h = rect.height
      if (!w || !h) return
      el.width = Math.round(w * ratio)
      el.height = Math.round(h * ratio)
      const c = el.getContext('2d')
      if (!c) return
      c.scale(ratio, ratio)
      type Shape = {
        kind: string
        sets: Point[][]
        point: boolean
        polygon: boolean
      }
      const shapes: Shape[] = scene.entities.map((e) => {
        const g = e.geometry
        return {
          kind: e.kind,
          sets:
            g.type === 'point'
              ? [[g.coordinates]]
              : g.type === 'polygon'
                ? g.rings
                : [g.coordinates],
          point: g.type === 'point',
          polygon: g.type === 'polygon',
        }
      })
      let minX = Infinity,
        minY = Infinity,
        maxX = -Infinity,
        maxY = -Infinity
      for (const o of shapes)
        for (const ring of o.sets)
          for (const [x, y] of ring) {
            minX = Math.min(x, minX)
            maxX = Math.max(x, maxX)
            minY = Math.min(y, minY)
            maxY = Math.max(y, maxY)
          }
      if (!Number.isFinite(minX)) return
      const k = Math.min(
        (w - 66) / Math.max(1, maxX - minX),
        (h - 49) / Math.max(1, maxY - minY),
      )
      const pixel = ([x, y]: Point) => [
        w / 2 + (x - (minX + maxX) / 2) * k,
        h / 2 - (y - (minY + maxY) / 2) * k,
      ]
      for (const o of shapes.sort(
        (a, b) => Number(a.point) - Number(b.point),
      )) {
        c.beginPath()
        if (o.point) {
          const [x, y] = pixel(o.sets[0][0])
          const r = scene.entities.length > 100 ? 1.9 : 4.5
          c.fillStyle = o.kind === 'tree' ? '#b7d29c' : '#e9c197'
          c.strokeStyle = o.kind === 'tree' ? '#658f72' : '#c8a97a'
          c.lineWidth = 1
          c.arc(x, y, r, 0, Math.PI * 2)
          c.fill()
          c.stroke()
        } else {
          c.strokeStyle =
            o.kind === 'path'
              ? '#ead6a3'
              : o.kind === 'planting_area'
                ? '#8eaf85'
                : '#bdd0bb'
          c.lineWidth = o.kind === 'path' ? 2.4 : 1.1
          for (const ring of o.sets) {
            ring.forEach((p, i) => {
              const [x, y] = pixel(p)
              if (i) c.lineTo(x, y)
              else c.moveTo(x, y)
            })
            if (o.polygon) c.closePath()
          }
          if (o.polygon) {
            c.fillStyle =
              o.kind === 'planting_area' ? '#416a50' : 'rgba(149,185,153,0.09)'
            c.fill('evenodd')
          }
          c.stroke()
        }
      }
    }
    const observer = new ResizeObserver(draw)
    observer.observe(el)
    draw()
    return () => observer.disconnect()
  }, [scene])
  return (
    <div className="overview-plan">
      <div className="plan-caption">
        <span className="live-dot" />
        {scene.synthetic ? '합성 장면' : '저장 장면'} · 평면 배치
      </div>
      <canvas
        ref={canvas}
        aria-label={'저장된 객체 ' + scene.entities.length + '개의 평면 위치'}
      />
      {scene.entities.length === 0 && (
        <div className="empty-site">아직 배치한 객체가 없습니다.</div>
      )}
      <div className="plan-key">
        <span>식재</span>
        <span>선·경계</span>
        <span>시설·참조</span>
      </div>
    </div>
  )
}
const actionLabels: Record<string, string> = {
  approved_for_planning: '기획 승인',
  approved_with_conditions: '조건부 승인',
  changes_requested: '수정 요청',
  rejected: '반려',
}
const reportNames: Record<string, string> = {
  design: '종합 설계 검토',
  impact: '변경 영향·경제성',
  alternatives: '대안 비교',
  as_built: '현장·준공 검토',
}
const statusNames: Record<string, string> = {
  queued: '대기',
  running: '생성 중',
  succeeded: '생성 완료',
  failed: '실패',
  cancelled: '취소',
}
export function ProjectOverview({
  project,
  branch,
}: {
  project: string
  branch: string
}) {
  const head = useWorkspaceVersion(project, branch)
  const cid = head.data?.branch.active_review_context_id
  const path = { project_id: project }
  const current = useQuery({
    queryKey: ['briefing', project, branch, cid],
    enabled: !!cid,
    retry: false,
    queryFn: () =>
      api
        .GET('/projects/{project_id}/briefing', {
          params: {
            path,
            query: { branch_id: branch, review_context_id: cid! },
          },
        })
        .then(read),
  })
  const docs = useQuery({
    queryKey: ['dashboard-sources', project],
    queryFn: () => sources(path),
    retry: false,
  })
  const exports = useQuery({
    queryKey: ['dashboard-exports', project, branch],
    queryFn: async () => {
      const list = read(
        await api.GET('/projects/{project_id}/exports', {
          params: { path, query: { branch_id: branch, limit: 3 } },
        }),
      )
      return Promise.all(
        list.items.map(async (j) => ({
          job: j,
          artifact:
            j.status === 'succeeded'
              ? read(
                  await api.GET(
                    '/projects/{project_id}/artifacts/{artifact_id}',
                    {
                      params: {
                        path: { ...path, artifact_id: j.result_id || j.job_id },
                      },
                    },
                  ),
                )
              : null,
        })),
      )
    },
    retry: false,
  })
  const s = current.data?.snapshot
  const link = (view: string, query?: Record<string, string>) =>
    workspaceURL(
      project,
      view,
      ['sources', 'requirements', 'impact', 'field'].includes(view)
        ? 'branch_main'
        : branch,
      query,
    )
  const error = head.error || current.error
  if (error)
    return (
      <main>
        <h1>프로젝트 홈</h1>
        <p role="alert" className="alert">
          {error.message}{' '}
          <button
            onClick={() => (head.isError ? head.refetch() : current.refetch())}
          >
            다시 불러오기
          </button>
        </p>
      </main>
    )
  if (!s || !head.data)
    return (
      <main aria-busy="true">
        <h1>프로젝트 홈</h1>
        <p role="status">현재 판본의 자료와 검토 결과를 읽는 중…</p>
      </main>
    )
  const scene = s.docs.scene,
    req = s.docs.requirement_set.requirements
  const latestCheck = s.spatial.find(
    (r) =>
      s.available.check_run_ids.includes(r.id) && r.result.findings != null,
  )
  const hard = latestCheck?.result.findings?.filter(
    (f) => f.enforcement === 'hard',
  )
  const violation = hard?.filter((f) => f.outcome === 'fail').length
  const uncertain = hard?.filter((f) => f.outcome === 'unknown').length
  const issues = s.issues.filter(
    (i) => i.issue.status === 'open' || i.issue.status === 'acknowledged',
  )
  const approvals = s.records.approvals
  const latestImpact = (
    s.records.impacts as Domain['ChangeImpactRun'][] | undefined
  )?.[0]
  const latestAsBuilt = (
    s.records.as_built as Domain['AsBuiltReviewRun'][] | undefined
  )?.[0]
  const fields = (s.records.field_changes || []) as {
    field_id: string
    application?: unknown
    decisions: Domain['FieldChangeDecision'][]
  }[]
  const requests = new Set(fields.map((f) => f.field_id))
  const applied = new Set(
    fields.filter((f) => f.application).map((f) => f.field_id),
  )
  const reviewResult = approvals[0]
  const reader = head.data.member.role === 'viewer'
  const next = reader
    ? [
        'meeting',
        '검토 기록 조회',
        '승인 조건과 원문을 고정 판본에서 확인하세요.',
      ]
    : !docs.isError && docs.data?.length === 0
      ? ['sources', '원본 자료 반입', '검토에 사용할 파일을 등록하세요.']
      : !req.length
        ? [
            'requirements',
            '요구사항 검수',
            '원문과 대조한 요구사항을 확정하세요.',
          ]
        : !scene.entities.length
          ? ['studio', '첫 객체 배치', '설계 스튜디오에서 배치를 시작하세요.']
          : !latestCheck
            ? [
                'checks',
                '현재 장면 검사',
                '검사·수량에서 필수 조건을 확인하세요.',
              ]
            : violation || uncertain || issues.length
              ? [
                  'meeting',
                  '검토할 항목 확인',
                  '문제 위치와 원문을 확인하고 담당자에게 조치를 요청하세요.',
                ]
              : !reviewResult
                ? [
                    'meeting',
                    '승인 요청',
                    '판정과 근거를 검토자에게 전달하세요.',
                  ]
                : [
                    'exports',
                    '고정 판본 출력',
                    '선택한 장면과 검토 기록을 파일로 보관하세요.',
                  ]
  return (
    <main className="gc-overview" data-testid="project-overview">
      <div className="overview-heading">
        <div>
          <div className="gc-eyebrow">프로젝트 홈</div>
          <h1>{head.data.project.name}</h1>
        </div>
        <a className="gc-primary" href={link('studio')}>
          스튜디오 열기 <Icon name="arrow" size={16} />
        </a>
      </div>
      <InspectionSummary
        project={project}
        branch={branch}
        context={head.data.branch.active_review_context_id}
      />
      <div className="gc-metrics">
        {(
          [
            [
              'sources',
              '프로젝트 원본 판본',
              docs.isError ? '조회 실패' : (docs.data?.length ?? '조회 중'),
              '개',
            ],
            ['studio', '저장 객체', scene.entities.length, '개'],
            ['requirements', '확정 요구', req.length, '건'],
            ['meeting', '필수 조건 위반', violation ?? '검사 전', '건'],
          ] as const
        ).map(([view, title, v, unit]) => (
          <a key={title} href={link(view)}>
            <span>{title}</span>
            <strong>
              {v}
              <small>{typeof v === 'number' ? unit : ''}</small>
            </strong>
          </a>
        ))}
      </div>
      <div className="overview-grid">
        <section className="gc-overview-panel">
          <div className="panel-title">
            <h2>현재 배치</h2>
            <span>
              {head.data.branch.name} · v{head.data.branch.branch_version}
            </span>
          </div>
          <SitePreview scene={scene} />
          <div className="scene-foot">
            <span>
              교목·수목{' '}
              <strong>
                {scene.entities.filter((e) => e.kind === 'tree').length}
              </strong>
            </span>
            <span>
              식재 면{' '}
              <strong>
                {
                  scene.entities.filter((e) => e.kind === 'planting_area')
                    .length
                }
              </strong>
            </span>
            <span>
              시설물{' '}
              <strong>
                {scene.entities.filter((e) => e.kind === 'facility').length}
              </strong>
            </span>
          </div>
        </section>
        <section className="gc-overview-panel overview-next">
          <div className="panel-title">
            <h2>다음 업무</h2>
          </div>
          <div className="next-action">
            <h3>{next[1]}</h3>
            <p>{next[2]}</p>
            <a href={link(next[0])}>
              {next[1]} 열기 <Icon name="arrow" size={15} />
            </a>
          </div>
          <div className="overview-line">
            <span>필수 조건 미확인</span>
            <strong>
              {uncertain === undefined ? '검사 전' : uncertain + '건'}
            </strong>
          </div>
          <div className="overview-line">
            <span>처리 대기 이슈</span>
            <strong>{issues.length}건</strong>
          </div>
          <div className="overview-line">
            <span>검토 결정</span>
            <strong>
              {reviewResult
                ? actionLabels[reviewResult.decision] || reviewResult.decision
                : '등록 전'}
            </strong>
          </div>
        </section>
      </div>
      <div className="overview-grid">
        <section className="gc-overview-panel">
          <div className="panel-title">
            <h2>판본별 검토 현황</h2>
            <span>현재 기준</span>
          </div>
          {(
            [
              [
                'alternatives',
                '대안 비교',
                s.available.comparisons.length
                  ? s.available.comparisons.length + '회 비교'
                  : '비교 전',
              ],
              [
                'impact',
                '연관 부재·발주 규격',
                latestImpact
                  ? runFreshness[latestImpact.freshness] +
                    ' · 불일치 ' +
                    latestImpact.graph.findings.filter(
                      (f) => f.status === 'mismatch',
                    ).length +
                    '건'
                  : '분석 전',
              ],
              [
                'field',
                '현장 변경',
                requests.size + '건 · 설계 반영 ' + applied.size + '건',
              ],
              [
                'field',
                '준공도서 검토',
                latestAsBuilt
                  ? (latestAsBuilt.freshness === 'current' ? '현재' : '과거') +
                    ' · 불일치 ' +
                    latestAsBuilt.findings.filter(
                      (f) => f.status === 'mismatch',
                    ).length +
                    '건'
                  : '검토 전',
              ],
              [
                'meeting',
                '공동 검토 요청',
                s.available.review_request_ids.length + '건',
              ],
            ] as const
          ).map(([view, title, value]) => (
            <a
              key={title}
              className="overview-line"
              href={link(
                view,
                title === '준공도서 검토'
                  ? { area: 'asbuilt' }
                  : view === 'impact'
                    ? { tab: 'runs' }
                    : {},
              )}
            >
              <span>{title}</span>
              <strong>{value}</strong>
              <Icon name="arrow" size={13} />
            </a>
          ))}
        </section>
        <section className="gc-overview-panel">
          <div className="panel-title">
            <h2>최근 출력</h2>
            <a href={link('exports')}>출력 센터 열기</a>
          </div>
          {exports.isError ? (
            <p className="overview-note" role="alert">
              출력 이력을 읽지 못했습니다.{' '}
              <button onClick={() => exports.refetch()}>다시 조회</button>
            </p>
          ) : !exports.data ? (
            <p className="overview-note">출력 이력을 읽는 중…</p>
          ) : exports.data.length === 0 ? (
            <p className="overview-note">
              이 분기에서 생성한 출력물이 없습니다.
            </p>
          ) : (
            exports.data.map(({ job, artifact }) => (
              <a
                key={job.job_id}
                className="overview-line"
                href={link(
                  'exports',
                  job.review_context_id
                    ? { context: job.review_context_id }
                    : {},
                )}
              >
                <span>
                  {artifact
                    ? reportNames[artifact.report_type || 'design'] +
                      ' · ' +
                      artifact.format.toUpperCase()
                    : '출력 작업'}
                </span>
                <strong>
                  {job.review_context_id !== cid ? '과거 판본 · ' : ''}
                  {statusNames[job.status]}
                </strong>
              </a>
            ))
          )}
          <div className="panel-title sub">
            <h2>원본 판본</h2>
          </div>
          {docs.isError ? (
            <p className="overview-note" role="alert">
              자료 목록 조회 실패{' '}
              <button onClick={() => docs.refetch()}>다시 조회</button>
            </p>
          ) : docs.data?.length ? (
            docs.data.slice(0, 3).map((d) => (
              <a
                className="overview-line"
                key={d.source_version_id}
                href={link('sources', { source: d.source_version_id })}
              >
                <span>{d.name}</span>
                <strong>
                  {d.revision_label} · {d.synthetic ? '합성' : '제공 자료'}
                </strong>
              </a>
            ))
          ) : (
            <p className="overview-note">
              {docs.data ? '등록된 원본이 없습니다.' : '읽는 중…'}
            </p>
          )}
        </section>
      </div>
    </main>
  )
}
