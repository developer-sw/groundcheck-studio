import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Entity, XY } from './model'
import { useFacade } from './FacadeWorkspace'
import { facadeQuery } from './siteQueries'
import { BuildingLinePlan, LineLoupe } from './BuildingLinePlan'
import { BuildingLineModel, type Lens, type View } from './BuildingLineModel'
import BuildingLineProof from './BuildingLineProof'
import {
  buildingLinesQuery,
  color,
  frame as createFrame,
  metres,
  names,
  pathName,
  primary,
  roles,
  segments,
  target,
  type Capture,
  type Drawing,
  type Mode,
  type Role,
  type Target,
} from './buildingLines'
import './buildingLines.css'

type Scope = {
  project: string
  revision: string
  entities: Entity[]
  initial: string | null
  band: string | null
  guided?: { path: string; support: number }
  shared?: boolean
  onClose: () => void
}
const views = { front: '앞면', opposite: '반대편', side: '측면', top: '위에서' }
const modes = { shell: '외벽', plane: '기준면', section: '수평 단면' }
function sight(t: Target, view: View = 'linked'): Lens {
  const { path, edge } = t
  const link = t.link ?? primary(path)
  const line = t.link?.wall ?? path.edges[edge].points
  const point: XY = [
    (line[0][0] + line.at(-1)![0]) / 2,
    (line[0][1] + line.at(-1)![1]) / 2,
  ]
  return { view, link, point }
}

function Comparison({
  entity,
  drawing,
  band,
  guided,
  project,
  revision,
}: Pick<Scope, 'guided' | 'band' | 'project' | 'revision'> & {
  entity: Entity
  drawing: Drawing
}) {
  const frame = useMemo(() => createFrame(entity, drawing), [entity, drawing])
  const { paths, source } = drawing
  const [layers, setLayers] = useState(roles)
  const [mark, setMark] = useState(true)
  const [finish, setFinish] = useState(false)
  const [labels, setLabels] = useState(true)
  const [cut, setCut] = useState(Math.min(1.2, frame.height))
  const facade = useFacade()
  const inspection = useQuery(
    facadeQuery(project, revision),
  ).data?.buildings.find((b) => b.entity_id === entity.entity_id)
  const [mode, setMode] = useState<Mode>('shell')
  const [capture, setCapture] = useState<Capture | undefined>(() => {
    if (guided) {
      const path = paths.find((p) => p.id === guided.path)
      const link = path?.supports[guided.support]
      if (path && link)
        return { hits: [target(path, link.edge, link)], index: 0 }
    }
    const path = band && paths.find((p) => p.band_id === band)
    return path ? { hits: [target(path)], index: 0 } : undefined
  })
  const selected = capture?.hits[capture.index]
  const [lens, setLens] = useState<Lens>(() =>
    selected ? sight(selected) : { view: 'opposite' },
  )
  const visible = useMemo(
    () => paths.filter((p) => layers.includes(p.role)),
    [paths, layers],
  )
  const items = useMemo(() => segments(visible), [visible])
  const clear = () => setCapture(undefined)
  function activate(selection: Capture, fromModel = false) {
    const t = selection.hits[selection.index]
    setCapture(selection)
    setLayers((prev) =>
      prev.includes(t.path.role) ? prev : [...prev, t.path.role],
    )
    if (fromModel) return
    setLens(sight(t))
    if (mode !== 'section') setMode(t.link ? 'shell' : 'plane')
  }
  const choose = (t: Target) => activate({ hits: [t], index: 0 })
  function pick(hits: Target[], fromModel?: boolean) {
    if (!hits.length) return clear()
    activate({ hits, index: 0 }, fromModel)
  }
  function toggle(role: Role) {
    if (layers.includes(role)) {
      setLayers(layers.filter((r) => r !== role))
      if (selected?.path.role === role) clear()
      else if (selected) setCapture({ hits: [selected], index: 0 })
    } else setLayers([...layers, role])
  }
  const [fit, setFit] = useState(0)
  const height = frame.height
  const hasLines = !!paths.length
  const align = () => setLens(selected ? sight(selected) : { view: 'opposite' })
  return (
    <div
      className="bl-comparison"
      data-testid="line-desk"
      data-entity={entity.entity_id}
      data-version={drawing.version_id}
      data-insert={source?.insert_path.join('/')}
      data-selected={selected?.path.id}
    >
      <div className="bl-paper">
        <section className="bl-box bl-left">
          <header>
            <b>
              <i>2D</i> 원본 평면
            </b>
            <button aria-pressed={labels} onClick={() => setLabels(!labels)}>
              층수 문자 {drawing.floor_labels.length}
            </button>
            <span>
              {visible.length} / {paths.length} 경로
            </span>
          </header>
          <div className="bl-filters">
            {roles.map((r) => (
              <button
                key={r}
                data-layer={r}
                style={{ '--ink-line': color[r] } as React.CSSProperties}
                aria-pressed={layers.includes(r)}
                onClick={() => toggle(r)}
              >
                <i />
                {names[r]}{' '}
                <span>{paths.filter((s) => s.role === r).length}</span>
              </button>
            ))}
          </div>
          <BuildingLinePlan
            key={fit}
            frame={frame}
            labels={labels}
            items={items}
            selected={selected}
            pick={pick}
            onFit={() => setFit((n) => n + 1)}
          />
          {selected ? (
            <LineLoupe
              frame={frame}
              selected={selected}
              showHatch={layers.includes('hatch')}
              choose={(edge) => choose(target(selected.path, edge))}
            />
          ) : (
            <div className="bl-hint">
              <b>기준면의 원선과 승인 외벽을 대조합니다.</b>
              <p>
                {hasLines
                  ? '선을 선택하면 해치 루프와의 차이를 변별로 확대합니다.'
                  : '이 배치의 판독 보류 사유를 확인하세요.'}
              </p>
            </div>
          )}
        </section>
        <section className="bl-box bl-right">
          <header>
            <b>
              <i>3D</i> {entity.label} · 한 동 보기
            </b>
            <div className="bl-switch">
              {(Object.keys(modes) as Mode[]).map((m) => (
                <button
                  key={m}
                  data-mode-button={m}
                  disabled={m === 'section' && !height}
                  aria-pressed={mode === m}
                  onClick={() => setMode(m)}
                >
                  {modes[m]}
                </button>
              ))}
            </div>
          </header>
          <div className="bl-poses">
            {(Object.keys(views) as (keyof typeof views)[]).map((k) => (
              <button
                key={k}
                data-orbit={k}
                disabled={k !== 'top' && !frame.direction}
                onClick={() => setLens({ view: k })}
              >
                {views[k]}
              </button>
            ))}
            <button onClick={align}>맞춤</button>
            <button
              disabled={!selected}
              onClick={() => selected && setLens(sight(selected, 'close'))}
            >
              근접
            </button>
          </div>
          <div className="bl-stage">
            <BuildingLineModel
              {...{
                frame,
                mode,
                cut,
                items,
                visible,
                selected,
                pick,
                lens,
                finish,
                mark,
              }}
            />
            <div className="bl-tag">
              {mode === 'shell'
                ? selected && selected.path.supports.length && mark
                  ? '주황 · 외벽 지지 구간'
                  : '채택 본체'
                : mode === 'plane'
                  ? '기준면 · 본체 숨김'
                  : '하단 +' + metres(cut) + ' · 임시 단면'}
            </div>
            {selected && (
              <span className="bl-pin">
                {names[selected.path.role]}　{pathName(selected.path)}
              </span>
            )}
          </div>
          {mode === 'section' && (
            <div className="bl-section">
              <label>
                하단부터{' '}
                <input
                  type="number"
                  aria-label="단면 높이"
                  step="0.01"
                  min={0}
                  max={height}
                  value={Number(cut.toFixed(4))}
                  onChange={(e) =>
                    setCut(Math.min(height, Math.max(0, +e.target.value)))
                  }
                />{' '}
                m
              </label>
              <input
                aria-label="단면 조절"
                type="range"
                min={0}
                max={height}
                value={cut}
                step={0.01}
                onChange={(e) => setCut(+e.target.value)}
              />
            </div>
          )}
          <footer>
            {mode === 'shell' ? (
              <>
                <label>
                  <input
                    type="checkbox"
                    checked={mark}
                    onChange={() => setMark(!mark)}
                  />{' '}
                  지지 구간
                </label>
                <label>
                  <input
                    type="checkbox"
                    disabled={!facade?.active}
                    checked={!!facade?.active && finish}
                    onChange={() => setFinish(!finish)}
                  />{' '}
                  외관 예시 · 가정
                </label>
              </>
            ) : (
              <b>
                {mode === 'plane'
                  ? '기준면의 원선을 선택하세요.'
                  : '윗부분을 가린 승인 본체입니다.'}
              </b>
            )}
            <span>드래그 회전 · 휠 확대</span>
          </footer>
        </section>
      </div>
      <BuildingLineProof
        frame={frame}
        inspection={inspection}
        capture={capture}
        choose={choose}
        clear={clear}
        cycle={(step) =>
          capture &&
          activate({
            ...capture,
            index:
              (capture.index + step + capture.hits.length) %
              capture.hits.length,
          })
        }
      />
    </div>
  )
}

export default function BuildingLineDesk({
  project,
  revision,
  entities,
  initial,
  band,
  guided,
  shared = false,
  onClose,
}: Scope) {
  const dialog = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const node = dialog.current!
    node.showModal()
    return () => node.close()
  }, [])
  // The campus already owns validation of the same immutable response.
  // Switching the query key on a transient hit would clear that hit again.
  const query = useQuery({
    ...buildingLinesQuery(project, revision, shared),
    enabled: !shared,
  })
  const [id, setId] = useState(initial)
  const rows = (query.data?.buildings ?? [])
    .flatMap((d) => {
      const e = entities.find((e) => e.entity_id === d.entity_id)
      return e && e.geometry.type === 'polygon' ? [{ e, d }] : []
    })
    .sort((a, b) => a.e.label.localeCompare(b.e.label, 'ko', { numeric: true }))
  const current = rows.find((r) => r.e.entity_id === id) ?? rows[0]
  return (
    <dialog
      ref={dialog}
      className="bl-desk"
      data-revision={revision}
      aria-label="건물 원선 검토"
      onCancel={(e) => {
        e.preventDefault()
        onClose()
      }}
    >
      <div className="bl-page">
        <header className="bl-bar">
          <svg
            viewBox="0 0 36 36"
            width="34"
            height="34"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            aria-hidden="true"
          >
            <path d="M4 26 15 31 32 24 22 19Z" strokeDasharray="3 2" />
            <path d="M6 9 17 14 30 8 19 3ZM6 9V22L17 27 30 21V8M17 14V27M22 12V25" />
          </svg>
          <h2>건물 원선 검토</h2>
          <span>저장 판본 {revision.slice(0, 8)}　·　읽기 전용</span>
          <button type="button" onClick={onClose}>
            단지 시점으로 복귀　×
          </button>
        </header>
        {query.isError ? (
          <div className="bl-empty" role="alert">
            {query.error.message}
            <button onClick={() => query.refetch()}>원선 다시 읽기</button>
          </div>
        ) : query.isLoading || query.isFetching ? (
          <div className="bl-empty" role="status">
            원본 배치와 승인 외벽을 대조하고 있습니다…
          </div>
        ) : current ? (
          <>
            <nav aria-label="건물 선택">
              {rows.map(({ e }) => (
                <button
                  key={e.entity_id}
                  aria-pressed={current.e === e}
                  data-entity={e.entity_id}
                  onClick={() => setId(e.entity_id)}
                >
                  {e.label}
                </button>
              ))}
              {current.d.source && (
                <span>
                  INSERT {current.d.source.insert_path.join(' / ')}　·　정의{' '}
                  {current.d.source.definition_id}
                </span>
              )}
            </nav>
            <Comparison
              project={project}
              revision={revision}
              key={current.d.version_id}
              entity={current.e}
              drawing={current.d}
              band={current.e.entity_id === initial ? band : null}
              guided={current.e.entity_id === initial ? guided : undefined}
            />
          </>
        ) : (
          <div className="bl-empty">
            현재 표시 범위에 대조할 건물이 없습니다.
          </div>
        )}
      </div>
    </dialog>
  )
}
