import {
  createContext,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useQueryClient } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read, StudioError, uniqueHeader } from './api'
import type { Entity, XY } from './model'
import { type Site, type Tree, type Landscape } from './siteModel'
import { Comparison, TreeHistory } from './TreeComparison'
import { primeSite, siteBinding } from './siteQueries'
import { FixedDocument } from './FixedDocument'
import { BoundaryCaption, marks, type Probe } from './BoundaryEvidence'
import './treeReview.css'

type Review = Domain['TreeReview']
type Move = Domain['TreeMove']
type Action = Domain['TreeDecision']['action']
type Conflict = { branchId: string; etag: string; path: string }
type Overlay = {
  tree: Tree
  target: XY
  review?: Review
  probe?: Probe
  locked: boolean
  drag: (p: XY, done: boolean) => void
}
const Draft = createContext<Overlay | null>(null)
export const useTreePreview = () => useContext(Draft)

function cad(m: number[], [x, y]: XY, reverse = false): XY {
  const s = Math.hypot(m[0], m[1]),
    a = m[0] / s,
    b = ((reverse ? -1 : 1) * m[1]) / s
  return [a * x + b * y, -b * x + a * y]
}
type FormProps = {
  project: string
  entities: Entity[]
  site: Site
  tree: Tree
  branchId: string
  contextId: string
  etag: string
  close: () => void
  zoom: (points?: [XY, ...XY[]]) => void
  probe?: Probe
  setProbe: (p?: Probe) => void
}
type DeskProps = Partial<Pick<FormProps, 'contextId' | 'branchId' | 'etag'>> &
  Pick<FormProps, 'project' | 'entities' | 'close' | 'zoom'> & {
    state: Landscape | null
    open: boolean
    children: ReactNode
  }
export function TreeDesk({
  children,
  open,
  state,
  etag,
  branchId,
  contextId,
  ...rest
}: DeskProps) {
  const [draft, set] = useState<Overlay | null>(null)
  const [probe, setProbe] = useState<Probe>()
  // The editor is remounted on a new revision. Keep the rejected command's
  // notice here so that the refreshed scene cannot look like our own save.
  const [conflict, setConflict] = useState<Conflict>()
  const t = state?.active?.tree
  const enabled = open && state?.on && t && etag && branchId && contextId
  const stale =
    !!conflict && conflict.branchId === branchId && conflict.etag === etag
  useLayoutEffect(() => {
    // Replacing the drawings clears the selection and unmounts the editor.
    // The message still belongs to this branch until the reviewer dismisses it.
    if (conflict && branchId !== conflict.branchId) setConflict(undefined)
  }, [conflict, branchId])
  const overlay = enabled && !stale && draft?.tree === t ? draft : null
  const active = probe && overlay?.review === probe.review ? probe : undefined
  return (
    <Draft.Provider value={overlay ? { ...overlay, probe: active } : null}>
      {conflict &&
        conflict.branchId === branchId &&
        (!enabled || t?.path !== conflict.path) && (
          <p role="alert" className="tree-conflict tree-notice">
            판본이 바뀌어 교목 {conflict.path} 검토는 저장되지 않았습니다.{' '}
            {stale ? (
              <button onClick={() => location.reload()}>
                최신 판본 다시 열기
              </button>
            ) : (
              <>
                연결된 도면과 저장 위치를 다시 확인하세요.{' '}
                <button onClick={() => setConflict(undefined)}>확인</button>
              </>
            )}
          </p>
        )}
      <div className={enabled ? 'tree-desk' : 'tree-pass'}>
        <div className="tree-views">
          {active && (
            <BoundaryCaption
              probe={active}
              clear={() => setProbe(undefined)}
              drawing={
                state?.site.drawings.find((d) => d.role === active.plot.drawing)
                  ?.name
              }
            />
          )}
          {children}
        </div>
        {open && state?.on && t && etag && branchId && contextId && (
          <Editor
            key={[
              t.path,
              state.site.scene_revision_id,
              contextId,
              etag,
              ...state.site.drawings.map((s) => s.source_version_id),
            ].join('|')}
            {...rest}
            probe={active}
            setProbe={setProbe}
            {...{ tree: t, site: state.site, contextId, branchId, etag, set }}
            conflict={
              conflict?.path === t.path && conflict.branchId === branchId
            }
            stale={stale}
            setConflict={setConflict}
          />
        )}
      </div>
    </Draft.Provider>
  )
}

const slots = ['A', 'B', 'C']
const empty = () => ({ dx: '0', dy: '0', reason: '' })
const brief = (p: XY) => p.map((n) => n.toFixed(4)).join(' / ')
function Editor({
  site,
  tree,
  project,
  contextId,
  branchId,
  etag,
  close,
  zoom,
  probe,
  setProbe,
  entities,
  set,
  conflict,
  stale,
  setConflict,
}: FormProps & {
  set: (d: Overlay | null) => void
  conflict: boolean
  stale: boolean
  setConflict: (conflict?: Conflict) => void
}) {
  const history = (site.tree_moves ?? []).filter(
    (d) => d.review.move.path === tree.path,
  )
  const last = history.find((d) => d.id === tree.move_id)
  const landscape = siteBinding(site)
  const displaced =
    tree.source_xy &&
    Math.hypot(tree.xy[0] - tree.source_xy[0], tree.xy[1] - tree.source_xy[1]) >
      1e-8
  const inverseLabel =
    last?.review.move.inverse_of && last.review.move.label === '실행 취소'
      ? '재적용'
      : '실행 취소'
  const [values, update] = useState(() => slots.map(empty))
  const [slot, choose] = useState(0)
  const [inverse, undo] = useState(false)
  const [moving, dragging] = useState(false)
  const [fixed, mode] = useState(true)
  const [az, azimuth] = useState('0'),
    [el, elevation] = useState('45')
  const [date, setDate] = useState(''),
    [clock, tick] = useState('12:00')
  const [lat, latitude] = useState(''),
    [lon, longitude] = useState('')
  const [more1, set1] = useState(''),
    [more2, set2] = useState('')
  const bearings = (site.layers.bearings ?? []).filter(
    (v) => v.role === 'base' && v.space === 'model',
  )
  const bearing = bearings.length === 1 ? bearings[0].cad_azimuth_deg : null
  const [angle, rotate] = useState(bearing?.toString() ?? '')
  const [pending, busy] = useState(false),
    [error, fail] = useState(''),
    [notice, say] = useState('')
  const [retry, bump] = useState(0)
  const lock = useRef(false),
    keys = useRef(new Map<string, string>()),
    client = useQueryClient()
  const [answer, response] = useState<{
    key: string
    review?: Review
    message?: string
  }>()
  const { dx, dy, reason } = values[slot]
  function patch(value: Partial<ReturnType<typeof empty>>) {
    if (lock.current) return
    if ('dx' in value || 'dy' in value) undo(false)
    update((list) =>
      list.map((old, i) => (slot === i ? { ...old, ...value } : old)),
    )
    fail('')
    say('')
  }
  const [h, m] = clock.split(':').map(Number)
  const light: Move['light'] = fixed
    ? { mode: 'fixed', azimuth_deg: +az, elevation_deg: +el }
    : {
        mode: 'date',
        day: date,
        minute: h * 60 + m,
        latitude: +lat,
        longitude: +lon,
        timezone: 'Asia/Seoul',
        basis: bearing === +angle ? 'drawing' : 'custom',
        north_deg: +angle,
      }
  const valid =
    !!(dx && dy && (fixed ? az && el : date && clock && lat && lon && angle)) &&
    [dx, dy].every((v) => Number.isFinite(+v))
  const change: Move = {
    branch_id: branchId,
    base_review_context_id: contextId,
    base_scene_revision_id: site.scene_revision_id,
    drawing_ids: site.drawings.map((d) => d.source_version_id),
    calibration_id: site.calibration_id,
    path: tree.path,
    label: inverse ? inverseLabel : slots[slot],
    delta_m: [+dx, +dy],
    light,
    days: fixed
      ? []
      : Array.from(new Set([date, more1, more2].filter(Boolean))),
    inverse_of: inverse ? (tree.move_id ?? null) : null,
  }
  const key = JSON.stringify(change)
  const current = valid && !moving && answer?.key === key ? answer : undefined
  const review = current?.review
  const path = { project_id: project, revision_id: site.scene_revision_id }
  useLayoutEffect(() => {
    // A → B → A, drag abort and retry all need a fresh confirmation.
    response(undefined)
    if (!valid || moving || stale) return
    const controller = new AbortController()
    const timer = setTimeout(() => {
      api
        .POST('/projects/{project_id}/scenes/{revision_id}/tree-moves', {
          params: { path, header: uniqueHeader() },
          body: {
            move: change,
            action: 'preview',
            reason: '',
            preview_sha256: null,
          },
          signal: controller.signal,
        })
        .then(read)
        .then(
          (r) => {
            if (!controller.signal.aborted) response({ key, review: r.review })
          },
          (e) => {
            if (!controller.signal.aborted)
              response({ key, message: String(e.message) })
          },
        )
    }, 85)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [key, valid, moving, retry, stale])
  useLayoutEffect(() => {
    const [x, y] = cad(site.matrix, [Number(dx) || 0, Number(dy) || 0])
    set({
      tree,
      target: review?.target_xy ?? [tree.xy[0] + x, tree.xy[1] + y],
      review,
      locked: pending || stale,
      drag: ([px, py], end) => {
        const [a, b] = cad(
          site.matrix,
          [px - tree.xy[0], py - tree.xy[1]],
          true,
        )
        dragging(!end)
        patch({ dx: a.toFixed(5), dy: b.toFixed(5) })
      },
    })
    return () => set(null)
  }, [tree, dx, dy, review, pending, slot, stale])
  async function decide(action: Action) {
    if (stale || lock.current || !review || !reason.trim()) return
    lock.current = true
    busy(true)
    setConflict()
    fail('')
    const body = {
      move: change,
      action,
      reason,
      preview_sha256: review.preview_sha256,
    }
    let committed = false
    const token = JSON.stringify(body)
    if (!keys.current.has(token)) keys.current.set(token, crypto.randomUUID())
    try {
      const response = await api.POST(
        '/projects/{project_id}/scenes/{revision_id}/tree-moves',
        {
          params: {
            path,
            header: {
              'Idempotency-Key': keys.current.get(token)!,
              'If-Match': etag,
            },
          },
          body,
        },
      )
      if (
        response.error?.code === 'CONTEXT_CONFLICT' ||
        response.error?.code === 'ETAG_MISMATCH'
      ) {
        setConflict({ branchId, etag, path: tree.path })
        say('판본이 바뀌어 최신 장면을 불러오고 있습니다.')
        await client.invalidateQueries(
          { queryKey: ['studio', project, branchId] },
          { throwOnError: true },
        )
        return
      }
      const result = read(response)
      if (result.receipt) {
        committed = true
        say('서버에 저장됨 · 승인 판본과 표시 자료를 불러오고 있습니다.')
        await primeSite(
          client,
          project,
          site,
          result.receipt.scene_revision_id,
          branchId,
          result.receipt.review_context_id,
        )
        await client.invalidateQueries(
          {
            queryKey: ['studio', project, branchId],
          },
          { throwOnError: true },
        )
      } else {
        await client.invalidateQueries({
          queryKey: ['site', project, site.scene_revision_id],
        })
        say(
          (action === 'hold' ? '보류' : '폐기') + ' 기록 저장 · 현재 배치 유지',
        )
      }
    } catch (e) {
      say('')
      fail(
        committed
          ? '승인은 저장됐지만 최신 장면을 읽지 못했습니다. 판본을 다시 여세요.'
          : e instanceof StudioError && e.status < 500
            ? e.message
            : '저장 응답을 확인하지 못했습니다. 값을 바꾸지 않고 같은 작업을 다시 요청하면 기존 영수증을 확인합니다.',
      )
    } finally {
      // An approved editor is retired by its revision key. Never unlock
      // a stale editor after a successful write but failed reload.
      if (!committed) {
        busy(false)
        lock.current = false
      }
    }
  }
  const canSave = review && !pending && reason.trim()
  return (
    <aside
      className="tree-editor"
      data-testid="tree-editor"
      data-slot={slots[slot]}
    >
      <header>
        <b>{tree.species}</b> {tree.spec} · {tree.path}
        {pending && (
          <span role="status">{error || notice || '검토 결과 저장 중…'}</span>
        )}
        <button disabled={pending} onClick={close}>
          닫기
        </button>
      </header>
      {stale && !pending && (
        <p role="alert" className="tree-conflict">
          판본이 바뀌어 내 검토는 저장되지 않았습니다.{' '}
          <button onClick={() => location.reload()}>최신 판본 다시 열기</button>
        </p>
      )}
      {conflict && !stale && (
        <p role="alert" className="tree-conflict">
          판본이 바뀌어 내 검토는 저장되지 않았습니다. 결정 이력을 확인하세요.{' '}
          <button onClick={() => setConflict()}>확인</button>
        </p>
      )}
      {last && (
        <p className="tree-receipt">
          마지막 채택 · {last.actor} · {last.review.move.label}
        </p>
      )}
      <fieldset disabled={pending || stale}>
        <div className="tr-row">
          {slots.map((v, i) => (
            <button
              key={v}
              aria-pressed={slot === i && !inverse}
              onClick={() => {
                choose(i)
                undo(false)
                fail('')
                say('')
              }}
            >
              후보 {v}
            </button>
          ))}
          <button onClick={() => patch(empty())}>초기화</button>
          <button onClick={() => zoom()}>기준점 확대</button>
        </div>
        <div className="tr-row">
          {(['dx', 'dy'] as const).map((v, i) => (
            <label key={v}>
              CAD Δ{'XY'[i]} m
              <input
                aria-label={'CAD Δ' + 'XY'[i]}
                type="number"
                value={values[slot][v]}
                step="0.001"
                title="도면 축 기준 변위 · 0.001 m = 1 mm"
                onChange={(e) => patch({ [v]: e.target.value })}
              />
            </label>
          ))}
        </div>
        <div className="tr-key">
          ● 시작　<b>◎ 후보 · 평면에서 드래그</b>　외벽점 ┼
        </div>
        <small>
          원문 {brief(tree.source_xy ?? tree.xy)} m · 표{' '}
          {tree.schedule ?? '미확인'}
          {tree.match_path && ' · 비교 ' + tree.match_path}
          {tree.source_xy && (
            <>
              <br />
              직전 승인 {brief(tree.xy)} m
            </>
          )}
        </small>
        <details className="tr-light">
          <summary>
            {fixed
              ? '고정 광선 · CAD ' + az + '° / 고도 ' + el + '°'
              : date + ' ' + clock + ':30 KST'}{' '}
            · 가정 편집
          </summary>
          <div className="tr-row">
            <button aria-pressed={fixed} onClick={() => mode(true)}>
              고정각
            </button>
            <button aria-pressed={!fixed} onClick={() => mode(false)}>
              날짜별
            </button>
          </div>
          {fixed ? (
            <div className="tr-row">
              <label>
                방위각
                <input
                  type="number"
                  value={az}
                  onChange={(e) => azimuth(e.target.value)}
                />
              </label>
              <label>
                고도
                <input
                  type="number"
                  value={el}
                  onChange={(e) => elevation(e.target.value)}
                />
              </label>
            </div>
          ) : (
            <>
              <div className="tr-row">
                <label>
                  기준일
                  <input
                    type="date"
                    value={date}
                    onChange={(e) => setDate(e.target.value)}
                  />
                </label>
                <label>
                  시각
                  <input
                    type="time"
                    value={clock}
                    onChange={(e) => tick(e.target.value)}
                  />
                </label>
              </div>
              <div className="tr-row">
                <label>
                  위도
                  <input
                    type="number"
                    value={lat}
                    onChange={(e) => latitude(e.target.value)}
                  />
                </label>
                <label>
                  경도
                  <input
                    type="number"
                    value={lon}
                    onChange={(e) => longitude(e.target.value)}
                  />
                </label>
                <label>
                  진북°
                  <input
                    type="number"
                    value={angle}
                    onChange={(e) => rotate(e.target.value)}
                  />
                </label>
              </div>
              <small>
                {bearing === +angle ? '기준 도면 방위표' : '사용자 가정'} · 매분
                30초 기준
              </small>
              <div className="tr-row">
                <label>
                  추가 표본일 1
                  <input
                    type="date"
                    value={more1}
                    onChange={(e) => set1(e.target.value)}
                  />
                </label>
                <label>
                  추가 표본일 2
                  <input
                    type="date"
                    value={more2}
                    onChange={(e) => set2(e.target.value)}
                  />
                </label>
              </div>
            </>
          )}
        </details>
        {stale ? (
          <p>이전 판본의 후보는 저장할 수 없습니다.</p>
        ) : review ? (
          <Comparison
            review={review}
            entities={entities}
            active={probe}
            onFocus={(p) => {
              setProbe(p)
              if (p)
                zoom([
                  review.comparison[p.phase].xy,
                  ...marks(p).map(({ hit }) => hit.xy),
                ])
            }}
          />
        ) : current?.message ? (
          <p role="alert">
            {current.message}{' '}
            <button
              onClick={() => {
                response(undefined)
                bump((n) => n + 1)
              }}
            >
              계산 재시도
            </button>
          </p>
        ) : (
          <p role="status">
            {!valid
              ? '변위와 광원 가정을 입력하세요.'
              : moving
                ? '드래그 중 · 예상 위치'
                : '예상 위치 · 서버 계산 중…'}
          </p>
        )}
        {last && (
          <button
            data-testid="inverse-move"
            onClick={() => {
              const [u, v] = last.review.move.delta_m
              patch({ dx: String(-u), dy: String(-v), reason: '' })
              undo(true)
            }}
          >
            직전 이동 {inverseLabel} 검토
          </button>
        )}
        {inverse && (
          <p>직전 승인 전 위치로 복원합니다. 역이동 검토 후 채택하세요.</p>
        )}
        <input
          className="tree-reason"
          maxLength={1000}
          aria-label="교목 검토 사유"
          value={reason}
          placeholder="검토 사유를 입력하세요"
          onChange={(e) => patch({ reason: e.target.value })}
        />
        <div className="tr-row">
          <button disabled={!canSave} onClick={() => decide('hold')}>
            보류
          </button>
          <button disabled={!canSave} onClick={() => decide('discard')}>
            폐기
          </button>
          <button
            className="tree-apply"
            disabled={
              !canSave || !!review?.comparison.after.blocked_reasons.length
            }
            onClick={() => decide('apply')}
          >
            {pending ? '저장 중' : '채택 · 새 판본 저장'}
          </button>
        </div>
        {!pending && notice && <p role="status">{notice}</p>}
        {landscape && (
          <section
            className="tree-position-review"
            aria-label="저장된 교목 위치 검토"
            data-testid="tree-position-review"
          >
            <strong>
              {displaced
                ? '위치 변경 · 이격 및 일조 재검토'
                : tree.move_id
                  ? '원위치 복원 · 이력 보존'
                  : '도면 원위치'}
            </strong>
            <span>
              수고 {tree.height_m == null ? '미상' : tree.height_m + ' m'} ·
              수관폭 {tree.width_m == null ? '미상' : tree.width_m + ' m'}
            </span>
            <p>
              위치 검토는 규격이나 발주를 바꾸지 않습니다. 지주 규격과 준공
              여부는 별도 확인이 필요합니다.
            </p>
            <p>추가비 미산정 · 단가와 작업량 근거 부족</p>
            <small>
              저장 판본 {site.scene_revision_id.slice(0, 8)} · 검토 기록{' '}
              {history.length}건 · 편집 중인 후보 제외
            </small>
            <FixedDocument
              key={history.map((d) => d.id).join(',')}
              project={project}
              branch={branchId}
              context={contextId}
              selection={{ tree_report: { tree_path: tree.path, landscape } }}
              prefix="tree-report"
            />
          </section>
        )}
      </fieldset>
      {error && !stale && (
        <p role="alert">
          {error}{' '}
          <button onClick={() => location.reload()}>최신 판본 다시 열기</button>
        </p>
      )}
      <TreeHistory
        decisions={history}
        entities={entities}
        receipts={site.tree_receipts}
      />
    </aside>
  )
}
