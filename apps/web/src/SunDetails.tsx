import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import type { SunOverlay } from './sunContext'
import { roleNames, rawXY, type Landscape } from './siteModel'
import { createIssue, issues } from './analysisApi'
import { EvidenceLinks } from './AnalysisResults'
type Result = Domain['SunResult']
type Contact = Domain['SunContact']
type Props = {
  source: Domain['SceneEntity'][]
  heightNote: string
  project: string
  branchId?: string
  contextId?: string
  sun: SunOverlay
  body: Domain['SunRequest']
  landscape: Landscape
  select: (key: string) => void
}
const status = {
  blocked: '차폐',
  clear: '직사 가능',
  night: '고도 ≤ 0°',
  unknown: '자료 부족',
}
const dist = (x: number) => x.toFixed(4) + ' m'
const area = (x: number | null) =>
  x?.toLocaleString('ko-KR', { maximumFractionDigits: 2 }) + ' ㎡'
const blocked = (x: string) => x.includes('/')
const zone = (r: Result, c: Contact) =>
  r.zones.find((z) => z.entity_id === c.entity_id && z.zone_id === c.zone_id)!
export function resultTitle(r: Result) {
  return (
    { zones: '채택 구역', maximum: '최고층 일괄 대조', reference: '비교 판본' }[
      r.mode
    ] +
    ' · ' +
    new Set(r.zones.map((x) => x.entity_id)).size +
    '동 / ' +
    r.zones.length +
    '구역'
  )
}
export function raySummary(r: Result, i: number) {
  const ray = r.rays[i],
    c = ray.hit
  return c ? zone(r, c).label + ' · ' + c.roof_m + ' m 차폐' : status[ray.state]
}

function Receipt({
  project,
  branchId,
  contextId,
  sun,
  body,
  heightNote,
}: Props) {
  const [note, setNote] = useState('')
  const { study, model, index } = sun
  const loc = study.locations[index]
  const title = '[일조 보류] ' + loc.key
  const history = useQuery({
    queryKey: ['sun-issues', project, branchId],
    enabled: !!branchId,
    queryFn: () => issues(project, branchId!),
  })
  const entries = history.data?.filter((i) => i.title === title)
  const snapshot = {
    algorithm: study.algorithm,
    input: body,
    hash: study.input_hash,
    assumptions: [...study.assumptions, heightNote],
    location: loc,
    cad_azimuth_deg: study.cad_azimuth_deg,
    elevation_deg: study.elevation_deg,
    true_azimuth_deg: study.true_azimuth_deg,
    mode: model.mode,
    results: study.models.map((r) => ({
      summary: raySummary(r, index),
      revision: r.revision_id,
      mode: r.mode,
      ray: r.rays[index],
    })),
  }
  const save = useMutation({
    mutationFn: () =>
      createIssue(project, {
        review_context_id: contextId!,
        branch_id: branchId!,
        entity_ids: [],
        finding_ids: [],
        assignee_user_id: null,
        position: loc.xy,
        title,
        description: note.trim() + '\n' + JSON.stringify(snapshot, null, 2),
      }),
    onSuccess: () => {
      setNote('')
      return history.refetch()
    },
  })
  return (
    <div className="sun-receipt">
      {branchId && contextId && (
        <div className="sunbar">
          <input
            aria-label="일조 보류 이유"
            maxLength={480}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="보류 이유와 필요한 자료"
          />
          <button
            disabled={!note.trim() || save.isPending}
            onClick={() => save.mutate()}
          >
            일조 보류 저장
          </button>
          <span>광원·판본·접점과 가정을 함께 기록합니다.</span>
        </div>
      )}
      {(save.error || history.error) && (
        <p role="alert">{(save.error || history.error)?.message}</p>
      )}
      {entries?.map((i) => (
        <details key={i.issue_id} data-sun-record>
          <summary>
            {i.review_context_id === contextId ? '현재' : '이전'} 검토 기록 ·{' '}
            {i.description.split('\n')[0]}
          </summary>
          <pre>{i.description.slice(i.description.indexOf('\n') + 1)}</pre>
        </details>
      ))}
    </div>
  )
}

function ContactInfo({
  source,
  model,
  c,
  label,
  project,
}: {
  source: Domain['SceneEntity'][]
  model: Result
  c: Contact
  label: string
  project: string
}) {
  const z = zone(model, c)
  const original = source.find((e) => e.entity_id === c.entity_id)
  const part = original?.height_zones?.zones.find(
    (p) => p.zone_id === c.zone_id,
  )
  const [open, show] = useState(false)
  return (
    <div className="sun-contact">
      <b>
        {label} · {z.label} · {c.roof_m} m 구역
        {part &&
          ' · ' +
            (model.mode === 'maximum' ? '원 구역 ' : '') +
            part.floors +
            '층 × ' +
            part.floor_height_m +
            ' m 가정'}
      </b>
      <span>
        수평 {dist(c.distance_m)}　광선 {dist(c.ray_m)}　지붕 {dist(c.roof_m)}
      </span>
      <details onToggle={(e) => show(e.currentTarget.open)}>
        <summary>접점과 구역 원문</summary>
        장면 XY {c.xy.map(dist).join(' / ')} · {z.entity_id} ·{' '}
        {z.zone_id ?? '전체 외곽'}
        {open && (
          <>
            {part && (
              <EvidenceLinks
                project={project}
                ids={part.evidence_ids}
                label="선택 구역의 층수 근거"
              />
            )}
            <EvidenceLinks
              project={project}
              ids={z.evidence_ids.filter(
                (id) => !part?.evidence_ids.includes(id),
              )}
              label="건물 원문"
            />
          </>
        )}
      </details>
    </div>
  )
}
function SectionPlot({ sun }: { sun: SunOverlay }) {
  const { model, index, study } = sun,
    ray = model.rays[index]
  const contacts = [...ray.passed, ...(ray.hit ? [ray.hit] : [])]
  if (!contacts.length) return null
  const d = contacts.at(-1)!.distance_m,
    h = Math.max(...contacts.map((c) => Math.max(c.ray_m, c.roof_m)), 1) * 1.2
  const x = (v: number) => 24 + Math.min(v / Math.max(d, 1e-8), 1) * 231,
    y = (v: number) => 108 - (88 * v) / h
  return (
    <svg
      className="sun-section"
      viewBox="0 0 330 132"
      role="img"
      aria-label="검토점에서 광원 쪽으로 본 지붕과 광선 높이"
    >
      <path d="M14 108H318" stroke="#77948f" />
      {contacts.map((c, i) => (
        <g key={i}>
          <rect
            x={x(c.distance_m)}
            width="26"
            y={y(c.roof_m)}
            height={108 - y(c.roof_m)}
            fill={ray.hit === c ? '#57748d' : '#92b6b1'}
          />
          <text
            x={x(c.distance_m) + 12}
            y={y(c.roof_m) - 5}
            textAnchor="middle"
          >
            {c.roof_m} m
          </text>
          <circle
            cx={x(c.distance_m)}
            cy={y(c.ray_m)}
            r="4"
            fill={ray.hit === c ? '#da5442' : '#14816d'}
          />
        </g>
      ))}
      <path
        d={'M24 108L' + x(d) + ' ' + y(contacts.at(-1)!.ray_m)}
        stroke="#ec921b"
        strokeWidth="2.5"
        fill="none"
      />
      <circle cx="24" cy="108" r="4" fill="#0b725c" />
      <text x="12" y="16">
        광선 단면 · {study.elevation_deg.toFixed(1)}°
      </text>
      <text x="16" y="125">
        밑동
      </text>
      <text x="251" y="125" textAnchor="middle">
        {dist(d)}
      </text>
    </svg>
  )
}

export function SunDetails(props: Props) {
  const { project, sun, landscape, select } = props
  const { model, study, index } = sun,
    site = landscape.site
  const n = site.layers.trees.length,
    [zones, max] = study.models
  const changes = study.trees
    .slice(0, n)
    .filter(
      (_, i) =>
        (zones.tree_states[i] === 'clear' && blocked(max.tree_states[i])) ||
        (max.tree_states[i] === 'clear' && blocked(zones.tree_states[i])),
    )
  const ray = model.rays[index],
    loc = study.locations[index],
    a = model.areas
  return (
    <>
      {ray && (
        <div className="sun-summary">
          <div>
            <strong data-state={ray.state}>{raySummary(model, index)}</strong>
            <p>
              {loc.key} · 장면 {loc.xy.map(dist).join(' / ')}
              <br />
              도면{' '}
              {rawXY(site.matrix, loc.xy)
                .map((x) => x.toFixed(4))
                .join(' / ')}
            </p>
            {ray.reason && (
              <b>
                {ray.reason === 'ON_BUILDING'
                  ? '건물 바닥 또는 경계 위'
                  : ray.reason === 'OUTSIDE_SITE'
                    ? '단지 경계 밖'
                    : '좌표 확인 필요'}
              </b>
            )}
            {ray.passed.map((c, i) => (
              <ContactInfo
                source={props.source}
                key={i}
                {...{ model, project, c }}
                label="지붕 통과"
              />
            ))}
            {ray.hit && (
              <ContactInfo
                source={props.source}
                {...{ model, project }}
                c={ray.hit}
                label="첫 차폐"
              />
            )}
            {ray.ties.map((c, i) => (
              <ContactInfo
                source={props.source}
                key={i}
                {...{ model, project, c }}
                label="동일 거리"
              />
            ))}
            {!ray.hit &&
              !ray.passed.length &&
              ray.state === 'clear' &&
              '광원까지 차폐하는 건물 구역이 없습니다.'}
          </div>
          <SectionPlot sun={sun} />
        </div>
      )}
      <div className="sun-inventory">
        <strong>교목도 차폐</strong>
        {study.models.map((r) => (
          <span key={r.mode}>
            {resultTitle(r)}　
            <b>
              {r.tree_states.slice(0, n).filter(blocked).length} / {n}주
            </b>
            {r.tree_states.slice(0, n).includes('unknown') &&
              ' · 부족 ' +
                r.tree_states.slice(0, n).filter((v) => v === 'unknown')
                  .length +
                '주'}
          </span>
        ))}
      </div>
      {changes.length > 0 && (
        <details open={changes.length <= 12}>
          <summary>
            최고층 대조 시 판정이 달라지는 위치 {changes.length}곳
          </summary>
          <div className="sunbar">
            {changes.map((key) => (
              <button
                key={key}
                data-sun-flip={key}
                aria-pressed={loc?.key === key}
                onClick={() => select(key)}
              >
                {key.slice(8)}
              </button>
            ))}
          </div>
        </details>
      )}
      <div className="sun-inventory">
        <strong>지면 · {resultTitle(model)}</strong>
        <span>직사 가능 {area(a.clear_m2)}</span>
        <span>차폐 {area(a.shadow_m2)}</span>
        {a.night_m2 > 0 && <span>고도 ≤ 0° {area(a.night_m2)}</span>}
        <span>바닥 제외 {area(a.excluded_m2)}</span>
        <span>단지 {area(a.site_m2)}</span>
      </div>
      {a.common_m2 != null && (
        <p>
          공통 지면 {area(a.common_m2)} · 이 판본만 차폐{' '}
          {area(a.only_shadow_m2)} · 상대만 차폐 {area(a.other_only_shadow_m2)}{' '}
          · 양쪽 차폐 {area(a.both_shadow_m2)} · 비교 제외 지면{' '}
          {area(a.only_ground_m2)} / {area(a.other_only_ground_m2)}. 판본에서
          보류된 건물은 해당 계산에서 제외됩니다.
        </p>
      )}
      <details>
        <summary>방위 원문 · 입력 판본 · 분석 가정</summary>
        <p>
          {study.assumptions.join(' / ')}. 법적 일조나 생육 판정에 사용할 수
          없습니다.
        </p>
        {site.layers.bearings?.map((b) => (
          <p key={b.role + b.path}>
            {roleNames[b.role]} · {b.space === 'paper' ? '배치' : '모델'} ·{' '}
            {b.path} → {b.definition} · CAD +Y 시계방향{' '}
            {b.cad_azimuth_deg.toFixed(8)}° · 삽입 회전{' '}
            {b.rotations_deg.join(' / ')}° · 뷰 회전 {b.twist_deg ?? '—'}
          </p>
        ))}
        {site.drawings.map((d) => (
          <p key={d.role}>
            {d.name} · {d.source_version_id}
          </p>
        ))}
        <p>
          {model.revision_id} · 보정 {study.calibration_id} · {study.algorithm}{' '}
          · {study.input_hash}
        </p>
      </details>
      {loc && (
        <Receipt key={study.input_hash + loc.key + model.mode} {...props} />
      )}
    </>
  )
}
