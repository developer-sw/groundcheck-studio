import {
  useState,
  useEffect,
  useLayoutEffect,
  useMemo,
  type ReactNode,
} from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read, archivedScene, uniqueHeader } from './api'
import { type Landscape, limits } from './siteModel'
import { SunContext, SunCamera } from './sunContext'
import { SunDetails, resultTitle, raySummary } from './SunDetails'
import { SunTimeline } from './SunTimeline'
import { connectionQuery } from './siteQueries'
import './sun.css'

type Request = Domain['SunRequest']
type DateLight = Extract<Request['light'], { mode: 'date' }>
type Props = {
  entities: Domain['SceneEntity'][]
  onFit: (fit: boolean) => void
  project: string
  contextId?: string
  branchId?: string
  landscape: Landscape | null
  children: ReactNode
}
const formatTime = (t: number) =>
  [Math.floor(t / 60), t % 60].map((x) => String(x).padStart(2, '0')).join(':')
const pathName = (s: string) =>
  s
    .replace(/^primary\//, '교목도 ')
    .replace(/^planting\//, '비교도 ')
    .replace(/^probe:/, '')
const midnight = new Date().toISOString().slice(0, 10)
async function priorScenes(project: string, id: string, signal: AbortSignal) {
  const result: {
    id: string
    label: string
    buildings: Domain['SceneEntity'][]
  }[] = []
  let next = (await archivedScene(project, id)).scene.parent_revision_id
  while (next && result.length < 12 && !signal.aborted) {
    const { scene } = await archivedScene(project, next)
    const buildings = scene.entities.filter((e) => e.kind === 'building')
    if (!buildings.length) break
    const count = buildings.reduce(
      (s, e) => s + (e.height_zones?.zones.length ?? 1),
      0,
    )
    result.push({
      buildings,
      id: next,
      label: buildings.length + '동 · ' + count + '구역 · ' + next.slice(0, 8),
    })
    next = scene.parent_revision_id
  }
  return result
}

function useStudy(project: string, body?: Request) {
  const key = JSON.stringify(body)
  const [settled, set] = useState('')
  useEffect(() => {
    // Coalesce scrubbing within a single display frame. The full query key
    // isolates late completions even when the transport ignores cancellation.
    if (!key) return
    const frame = requestAnimationFrame(() => set(key))
    return () => cancelAnimationFrame(frame)
  }, [key])
  return useQuery({
    queryKey: ['sunlight', project, body],
    enabled: !!body && key === settled,
    retry: false,
    staleTime: 0,
    // Do not present an inactive query as current before access is rechecked.
    gcTime: 0,
    refetchOnWindowFocus: true,
    queryFn: ({ signal }) =>
      api
        .POST('/projects/{project_id}/scenes/{revision_id}/sunlight', {
          params: {
            header: uniqueHeader(),
            path: { project_id: project, revision_id: body!.scene_revision_id },
          },
          body: body!,
          signal,
        })
        .then(read),
  })
}

function plantKeys(state: Landscape | null) {
  const a = state?.active
  if (!a?.side) return []
  if (a.diff && a.diff.left.length === 1 && a.diff.right.length === 1)
    return ['primary/' + a.diff.left[0], 'planting/' + a.diff.right[0].path]
  if (a.tree?.match_path) return [a.id, 'planting/' + a.tree.match_path]
  return [a.id]
}

export function SunWorkspace({
  entities,
  onFit,
  project,
  contextId,
  branchId,
  landscape,
  children,
}: Props) {
  const site = landscape?.site
  const [enabled, toggle] = useState(false)
  const [follow, align] = useState(true)
  const [az, setAz] = useState('180'),
    [el, setEl] = useState('45')
  const [mode, change] = useState<Domain['SunResult']['mode']>('zones')
  const [calendar, dateMode] = useState(false)
  const [latitude, lat] = useState(''),
    [longitude, lon] = useState('')
  const [timezone, tz] = useState(
    Intl.DateTimeFormat().resolvedOptions().timeZone,
  )
  const [day, setDay] = useState(midnight),
    [minute, setMinute] = useState(720)
  const [basis, setBasis] = useState<DateLight['basis']>('drawing')
  const [north, rotate] = useState('')
  const [confirmed, confirm] = useState('')
  const [compare, choose] = useState({ scene: '', ref: '', selection: '' })
  const [x, setX] = useState(''),
    [y, setY] = useState('')
  const [probe, place] = useState<Request['locations'][number]>()
  const [also, swap] = useState('')
  const drawing =
    site?.layers.bearings?.filter(
      (a) => a.role === 'base' && a.space === 'model',
    ) ?? []
  const angle =
    basis === 'custom'
      ? north === ''
        ? NaN
        : +north
      : basis === 'axis'
        ? 0
        : drawing.length === 1
          ? drawing[0].cad_azimuth_deg
          : NaN
  const revision = site?.scene_revision_id ?? ''
  const identity = site?.binding_sha256 ?? revision
  const ref = compare.scene === identity ? compare.ref : ''
  // A historical scene may belong to more than one independently reviewed
  // branch or document revision. Never silently select the first one.
  const origin = useQuery({
    ...connectionQuery(project, ref),
    enabled: !!ref && enabled,
  })
  const references = origin.data?.choices ?? []
  const choice = references.find(
    (v) =>
      JSON.stringify([v.branch_id, v.review_context_id]) === compare.selection,
  )
  const reading = choice ?? (references.length ? undefined : origin.data)
  const referenceReady = !ref || (reading && !origin.isError)
  const history = useQuery({
    queryKey: ['sun-parents', project, revision],
    enabled: enabled && !!revision,
    retry: false,
    staleTime: 60000,
    queryFn: ({ signal }) => priorScenes(project, revision, signal),
  })
  const token = JSON.stringify([
    site?.calibration_id,
    latitude,
    longitude,
    timezone,
    basis,
    angle,
  ])
  const active = landscape?.active
  useEffect(() => {
    place(undefined)
    swap('')
  }, [active?.id, revision])
  const plant = plantKeys(landscape)
  const locations = probe ? [probe] : plant.map((key) => ({ key, xy: null }))
  const light: Request['light'] = calendar
    ? {
        mode: 'date',
        latitude: +latitude,
        longitude: +longitude,
        day,
        timezone,
        minute,
        basis,
        north_deg: angle,
      }
    : { mode: 'fixed', azimuth_deg: +az, elevation_deg: +el }
  const ready = calendar
    ? !!latitude &&
      !!longitude &&
      !!day &&
      !!timezone &&
      Number.isFinite(angle) &&
      confirmed === token
    : !!az && !!el
  const body: Request | undefined =
    enabled && site && ready && referenceReady
      ? {
          scene_revision_id: revision,
          calibration_id: site.calibration_id,
          drawing_ids: site.drawings.map((d) => d.source_version_id),
          branch_id: site.branch_id,
          review_context_id: site.review_context_id,
          reference_revision_id: ref || null,
          reference_branch_id: ref ? reading?.branch_id : undefined,
          reference_review_context_id: ref
            ? reading?.review_context_id
            : undefined,
          locations,
          light,
        }
      : undefined
  const query = useStudy(project, body)
  const measured =
    body &&
    !query.isError &&
    query.data?.scene_revision_id === revision &&
    query.data.calibration_id === body.calibration_id
      ? query.data
      : undefined
  const model =
    measured?.models.find((r) => r.mode === mode) ?? measured?.models[0]
  const study =
    measured && model?.sample_xy
      ? {
          ...measured,
          locations: measured.locations.map((l, i) => ({
            ...l,
            xy: model.sample_xy![i],
          })),
        }
      : measured
  const index = locations.length
    ? Math.max(
        0,
        locations.findIndex((p) => p.key === (also || active?.id)),
      )
    : -1
  const pick = (i: number) => {
    const key = locations[i]?.key
    const found = landscape?.items.find((x) => x.id === key)
    if (found) landscape?.pick(found)
    swap(key)
  }
  const focus = useMemo(() => {
    if (!follow || !study || index < 0 || !model) return
    const ray = model.rays[index],
      pt = study.locations[index].xy
    const a = (study.azimuth_deg * Math.PI) / 180
    const len =
      ray.hit?.distance_m ??
      Math.min(
        55,
        80 / Math.max(0.001, Math.tan((study.elevation_deg * Math.PI) / 180)),
      )
    const b = limits([
      ...study.locations.map((p) => p.xy),
      [pt[0] + Math.sin(a) * len, pt[1] + Math.cos(a) * len],
    ])
    const span = Math.max(b.height, b.width, 17) * 1.55
    return { ...b, width: span, height: span }
  }, [study, model, index, follow])
  const sun = study && model ? { study, model, pick, index, focus } : null
  // Retain only the framing of the same point during a time change. Without
  // it the landscape switches to close-up and remounts the building layers.
  // The result, contacts, inventory and receipt always require a fresh study.
  const cameraKey =
    body && follow && index >= 0 && !query.isError
      ? JSON.stringify([
          project,
          revision,
          body.calibration_id,
          body.drawing_ids,
          ref,
          locations,
          index,
          mode,
        ])
      : ''
  const [lastFit, remember] = useState<{ key: string; bounds: typeof focus }>()
  const camera =
    focus ??
    (cameraKey && lastFit?.key === cameraKey ? lastFit.bounds : undefined)
  useLayoutEffect(() => {
    if (focus) remember({ key: cameraKey, bounds: focus })
    else if (!cameraKey) remember(undefined)
  }, [cameraKey, focus])
  useLayoutEffect(() => {
    onFit(!!camera)
  }, [onFit, camera])
  const rows =
    model?.timeline.map((states, i) => ({
      key: locations[i].key,
      label: pathName(locations[i].key),
      states,
    })) ?? []
  const source =
    model?.mode === 'reference'
      ? (history.data?.find((h) => h.id === ref)?.buildings ?? [])
      : entities
  const storeys = new Set(
    source.flatMap(
      (e) =>
        e.height_zones?.zones.map((z) => z.floor_height_m) ??
        e.properties
          .filter((p) => p.key === 'floor_height_m')
          .map((p) => p.value),
    ),
  )
  const heightNote =
    storeys.size === 1
      ? '층고 ' + [...storeys][0] + ' m 가정'
      : '판본별 높이 가정'
  return (
    <SunContext.Provider value={sun}>
      {site && (
        <section
          data-testid="sun-tools"
          data-mode={model?.mode}
          data-input={study?.input_hash}
          data-key={study?.locations[index]?.key}
          data-status={
            study
              ? 'ready'
              : query.isError || (ref && origin.isError)
                ? 'failed'
                : enabled
                  ? 'waiting'
                  : 'off'
          }
          className="sunbox"
        >
          <div className="sunbar">
            <button
              className="sun-toggle"
              aria-label="건물 일조"
              aria-pressed={enabled}
              onClick={() => toggle(!enabled)}
            >
              건물 일조
            </button>
            {!enabled ? (
              <span>교목 밑동의 직사광과 건물 차폐를 판본별로 비교합니다.</span>
            ) : (
              <>
                <div className="sun-switch">
                  <button
                    aria-pressed={!calendar}
                    onClick={() => dateMode(false)}
                  >
                    고정 광원
                  </button>
                  <button
                    aria-pressed={calendar}
                    onClick={() => dateMode(true)}
                  >
                    날짜 가정
                  </button>
                </div>
                {!calendar ? (
                  <>
                    <label>
                      CAD 방위{' '}
                      <input
                        aria-label="광원 방위"
                        type="number"
                        min={0}
                        max={360}
                        value={az}
                        onChange={(e) => setAz(e.target.value)}
                      />
                      °
                    </label>
                    <label>
                      고도{' '}
                      <input
                        aria-label="광원 고도"
                        type="number"
                        min={-90}
                        max={90}
                        value={el}
                        onChange={(e) => setEl(e.target.value)}
                      />
                      °
                    </label>
                  </>
                ) : (
                  <>
                    <input
                      type="date"
                      aria-label="태양 날짜"
                      value={day}
                      onChange={(e) => setDay(e.target.value)}
                    />
                    <input
                      type="time"
                      aria-label="태양 시각"
                      value={formatTime(minute)}
                      onChange={(e) => {
                        if (e.target.value) {
                          const [h, m] = e.target.value.split(':').map(Number)
                          setMinute(h * 60 + m)
                        }
                      }}
                    />
                    <span>분 중점</span>
                  </>
                )}
                <select
                  aria-label="비교 장면"
                  value={ref}
                  onChange={(e) => {
                    choose({
                      scene: identity,
                      ref: e.target.value,
                      selection: '',
                    })
                    change('zones')
                  }}
                >
                  <option value="">이전 판본 비교</option>
                  {history.data?.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.label}
                    </option>
                  ))}
                </select>
                {!!ref && references.length > 0 && (
                  <select
                    aria-label="비교할 이전 검토 판본"
                    value={compare.selection}
                    onChange={(e) =>
                      choose({ ...compare, selection: e.target.value })
                    }
                  >
                    <option value="">이전 분기와 검토 판본 선택</option>
                    {references.map((v) => {
                      const k = JSON.stringify([
                        v.branch_id,
                        v.review_context_id,
                      ])
                      return (
                        <option key={k} value={k}>
                          {v.name} · {v.review_context_id.slice(0, 8)}
                        </option>
                      )
                    })}
                  </select>
                )}
                <button onClick={() => align(!follow)} aria-pressed={follow}>
                  광선 맞춤
                </button>
                <details className="sun-xy">
                  <summary>검토점 지정</summary>
                  <div className="sunbar">
                    장면 좌표 m
                    <input
                      aria-label="검토점 X"
                      placeholder="X"
                      type="number"
                      value={x}
                      onChange={(e) => setX(e.target.value)}
                    />
                    <input
                      aria-label="검토점 Y"
                      placeholder="Y"
                      type="number"
                      value={y}
                      onChange={(e) => setY(e.target.value)}
                    />
                    <button
                      disabled={!x || !y}
                      onClick={() =>
                        place({ key: 'probe:검토점', xy: [+x, +y] })
                      }
                    >
                      점 분석
                    </button>
                    <button onClick={() => place(undefined)}>
                      선택 식재로
                    </button>
                  </div>
                </details>
              </>
            )}
          </div>
          {enabled && (
            <>
              {calendar && (
                <div className="sunbar sunsettings">
                  <label>
                    위도{' '}
                    <input
                      type="number"
                      aria-label="가정 위도"
                      value={latitude}
                      onChange={(e) => lat(e.target.value)}
                    />
                  </label>
                  <label>
                    경도{' '}
                    <input
                      type="number"
                      aria-label="가정 경도"
                      value={longitude}
                      onChange={(e) => lon(e.target.value)}
                    />
                  </label>
                  <input
                    aria-label="시간대"
                    value={timezone}
                    onChange={(e) => tz(e.target.value)}
                  />
                  <select
                    aria-label="진북 가정"
                    value={basis}
                    onChange={(e) =>
                      setBasis(e.target.value as DateLight['basis'])
                    }
                  >
                    <option value="drawing">
                      도면북{' '}
                      {drawing.length === 1
                        ? drawing[0].cad_azimuth_deg.toFixed(7) + '°'
                        : '미확정'}
                    </option>
                    <option value="axis">CAD +Y</option>
                    <option value="custom">직접 각도</option>
                  </select>
                  {basis === 'custom' && (
                    <input
                      type="number"
                      aria-label="가정 북쪽 각도"
                      value={north}
                      onChange={(e) => rotate(e.target.value)}
                    />
                  )}
                  <label>
                    <input
                      type="checkbox"
                      checked={confirmed === token}
                      onChange={(e) => confirm(e.target.checked ? token : '')}
                    />{' '}
                    위치·진북 가정 확인
                  </label>
                  {study && (
                    <b>
                      진방위 {study.true_azimuth_deg?.toFixed(2)}° · CAD{' '}
                      {study.cad_azimuth_deg.toFixed(2)}° · 고도{' '}
                      {study.elevation_deg.toFixed(2)}°
                    </b>
                  )}
                </div>
              )}
              {history.error && (
                <span role="alert">{history.error.message}</span>
              )}
              {query.error && (
                <span role="alert">
                  {query.error.message}{' '}
                  <button onClick={() => query.refetch()}>다시 계산</button>
                </span>
              )}
              {!!ref && origin.error && (
                <span role="alert">
                  {origin.error.message}{' '}
                  <button onClick={() => origin.refetch()}>
                    비교 근거 다시 조회
                  </button>
                </span>
              )}
              {!!ref && references.length > 0 && !choice && (
                <span>
                  같은 장면에 여러 기록이 있습니다. 비교할 분기와 검토 판본을
                  선택하세요.
                </span>
              )}
              {!query.error && referenceReady && !study && (
                <div role="status">
                  {ready
                    ? '판본별 광선과 지면을 계산 중입니다…'
                    : '광원 입력과 가정 확인이 필요합니다.'}
                </div>
              )}
              {sun && (
                <div className="sun-picks">
                  {sun.study.models.map((r) => (
                    <button
                      key={r.mode}
                      aria-pressed={r.mode === sun.model.mode}
                      data-sun-mode={r.mode}
                      onClick={() => change(r.mode)}
                    >
                      <b>{resultTitle(r)}</b>
                      {index >= 0 && <span>{raySummary(r, index)}</span>}
                    </button>
                  ))}
                  {!locations.length ? (
                    <span>
                      평면·입체에서 나무를 선택하거나 검토점을 지정하세요.
                    </span>
                  ) : (
                    <div className="sun-locations">
                      {locations.map((l, i) => (
                        <button
                          key={l.key}
                          data-sun-pick={i}
                          data-state={sun.model.rays[i].state}
                          aria-pressed={index === i}
                          onClick={() => pick(i)}
                        >
                          <b>{pathName(l.key)}</b>
                          <span>{raySummary(sun.model, i)}</span>
                        </button>
                      ))}
                    </div>
                  )}
                  <span className="sun-basis">
                    상대 지면 0 m · {heightNote}
                    <br />
                    창·수관 제외 · 하부 불투명
                  </span>
                </div>
              )}
            </>
          )}
        </section>
      )}
      <SunCamera.Provider value={camera}>{children}</SunCamera.Provider>
      {sun && body && landscape && (
        <section className="sunbox sun-bottom" data-testid="sun-results">
          {calendar && rows.length > 0 && (
            <SunTimeline rows={rows} minute={minute} onMinute={setMinute} />
          )}
          <SunDetails
            {...{
              project,
              contextId,
              branchId,
              body,
              sun,
              landscape,
              source,
              heightNote,
            }}
            select={(key) => {
              const item = landscape.items.find((x) => x.id === key)
              if (item) {
                place(undefined)
                swap('')
                landscape.pick(item)
              }
            }}
          />
        </section>
      )}
    </SunContext.Provider>
  )
}
