import { useLandscape } from './siteModel'
import {
  createContext,
  lazy,
  Suspense,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { facadeQuery } from './siteQueries'
import { useUI, type FacadePart, type Entity } from './model'
import { CampusContext, useCampusEvidence } from './campusEvidence'
import { CampusTools, CampusProof } from './CampusTools'
import { WallContext, useWallStudy } from './wallStudy'
import { WallProof, WallTools } from './WallTools'
import './facade.css'

const BuildingLineDesk = lazy(() => import('./BuildingLineDesk'))

export type Band = Domain['FacadeBand']
export type Piece = Domain['FacadePiece']
export type FacadeSegment = {
  entity: string
  band: Band
  piece: Piece
  withheld: number
}
export const minimumPanel = 0.72
export const canFit = (p: Piece) =>
  p.end_m - p.start_m >= minimumPanel && p.floor_height_m >= 1.8
export const finishes = { glass: '유리·창틀', rail: '난간', trim: '외벽 마감' }
type Finish = keyof typeof finishes
export type FinishOptions = Record<Finish, boolean>
const omissions: string[] = []
const defaults: FinishOptions = { glass: true, rail: true, trim: true }
type Inspection = {
  openLines?: () => void
  active: boolean
  source?: Band
  segments: FacadeSegment[]
  current: FacadeSegment | undefined
  options: FinishOptions
  select: (s: FacadeSegment, part?: FacadePart) => void
  hidden: string[]
  focus: string | null
}
const Presentation = createContext<Inspection | null>(null)
export const useFacade = () => useContext(Presentation)
const metres = (n: number) => Number(n.toFixed(6)) + ' m'
const mm = (n: number) => Number((1000 * n).toFixed(3)) + ' mm'
const ord = (p: Piece) =>
  Math.abs(p.normal[0]) > Math.abs(p.normal[1])
    ? p.normal[0] > 0
      ? '+X'
      : '−X'
    : p.normal[1] > 0
      ? '+Y'
      : '−Y'

export function FacadeWorkspace({
  project,
  revision,
  entities,
  children,
  disabled = false,
  preview = false,
}: {
  project: string
  revision: string
  entities: Entity[]
  children: ReactNode
  disabled?: boolean
  preview?: boolean
}) {
  const { selected, facade, pickFacade } = useUI()
  const available =
    !disabled &&
    entities.some((e) => e.cad_class === 'building' && !e.derived_mesh_asset_id)
  const landscape = useLandscape()
  const [show, setShow] = useState<boolean>()
  // Session-only display options. A change of scene never inherits omissions.
  const [prefs, change] = useState<{
    key: string
    hidden: string[]
    options: FinishOptions
  }>()
  const key = project + '/' + revision
  const [desk, setDesk] = useState<string>()
  const openLines = available && !preview ? () => setDesk(key) : undefined
  const settings =
    prefs?.key === key ? prefs : { key, hidden: omissions, options: defaults }
  const { hidden, options } = settings
  const enabled = available && (show ?? !!landscape)
  const result = useQuery({ ...facadeQuery(project, revision), enabled })
  const data =
    result.data?.scene_revision_id === revision ? result.data : undefined
  const campus = useCampusEvidence(
    project,
    revision,
    entities,
    data,
    available && !preview,
  )
  const walls = useWallStudy(
    project,
    revision,
    entities,
    !!openLines && !campus.study,
  )
  const link = walls.hit?.kind === 'wall' ? walls.hit : undefined
  const withheldFor = (b: Domain['FacadeBuilding']) =>
    Math.max(0, ...(b.pilotis ?? []).map((n) => n.withheld_floors))
  const visibleIds = entities.map((e) => e.entity_id).join(',')
  const segments = useMemo(() => {
    const ids = new Set(visibleIds.split(','))
    return (
      data?.buildings
        .filter((b) => ids.has(b.entity_id))
        .flatMap((b) =>
          b.bands.flatMap((band) =>
            band.pieces
              .filter((p) => canFit(p) && p.floors > withheldFor(b))
              .map((piece) => ({
                entity: b.entity_id,
                band,
                piece,
                withheld: withheldFor(b),
              })),
          ),
        ) ?? []
    )
  }, [data, visibleIds])
  // Bound the area and subdivision loops before allocating matrices. Drawing
  // scale and repeated floors are source inputs, not trusted render budgets.
  const tooDense =
    segments.reduce(
      (sum, { piece: p, band, withheld }) =>
        sum +
        (p.floors - withheld) *
          (p.end_m - p.start_m + Math.max(4, band.breaks_m.length + 1) * 2),
      0,
    ) > 32_000
  const active = enabled && !!data && !tooDense
  const focus = facade?.revision === revision ? facade.band : null
  const building = data?.buildings.find((b) => b.entity_id === selected)
  const withheld = building ? withheldFor(building) : 0
  const band = building?.bands.find((b) => b.band_id === focus)
  const current = segments.find(
    (s) =>
      s.entity === selected &&
      s.band.band_id === focus &&
      s.piece.piece_id === facade?.piece,
  )
  const select = (
    { entity, band: b, piece }: FacadeSegment,
    part?: FacadePart,
  ) =>
    pickFacade(entity, piece.zone_id, revision, b.band_id, piece.piece_id, part)
  const included = band && !hidden.includes(band.band_id)
  const supported =
    band?.pieces.reduce((t, p) => t + p.end_m - p.start_m, 0) ?? 0
  const displayed =
    band?.pieces
      .filter((p) => canFit(p) && p.floors > withheld)
      .reduce((t, p) => t + p.end_m - p.start_m, 0) ?? 0
  const context: Inspection = {
    openLines,
    active,
    source: walls.study ? undefined : band,
    segments,
    current: walls.study ? undefined : current,
    options,
    select,
    hidden,
    focus,
  }
  return (
    <Presentation.Provider value={context}>
      <CampusContext.Provider value={campus}>
        <WallContext.Provider value={walls}>
          {openLines && desk === key && (
            <Suspense fallback={<span role="status">원선 검토 열기…</span>}>
              <BuildingLineDesk
                key={key}
                project={project}
                revision={revision}
                entities={entities}
                shared={!!walls.study}
                initial={walls.study?.tower ?? campus.b?.id ?? selected}
                band={walls.study ? null : focus}
                guided={link && { path: link.path.id, support: link.index }}
                onClose={() => setDesk(undefined)}
              />
            </Suspense>
          )}
          {available && !walls.study && (
            <section
              className="facade-tools"
              data-testid="facade-tools"
              data-ready={active}
              data-count={segments.length}
              data-band={focus ?? ''}
              data-part={focus ? facade?.part : undefined}
              data-piece={current?.piece.piece_id ?? ''}
            >
              <div className="facade-row">
                <div className="facade-switch" aria-label="건물 표현">
                  <button
                    type="button"
                    aria-pressed={!enabled}
                    onClick={() => setShow(false)}
                  >
                    높이 모델
                  </button>
                  <button
                    type="button"
                    aria-pressed={enabled}
                    onClick={() => setShow(true)}
                  >
                    외관 예시
                  </button>
                </div>
                {openLines && (
                  <button
                    type="button"
                    onClick={openLines}
                    data-testid="open-building-lines"
                  >
                    건물 원선 검토
                  </button>
                )}
                {enabled && (
                  <>
                    <b className="facade-tag">표시 가정 · 표준 출력 제외</b>
                    {tooDense && (
                      <span role="alert">
                        상세 표시 한도를 넘어 높이 모델을 유지합니다. 도면
                        축척과 반복 층수를 확인하세요.
                      </span>
                    )}
                    {result.isFetching && (
                      <span role="status">원본 배치와 외벽 대조 중…</span>
                    )}
                    {result.isError && (
                      <button onClick={() => result.refetch()}>
                        판독 실패 · 다시 시도
                      </button>
                    )}
                    {active &&
                      (Object.keys(finishes) as Finish[]).map((k) => (
                        <label key={k}>
                          <input
                            type="checkbox"
                            checked={options[k]}
                            onChange={() =>
                              change({
                                ...settings,
                                options: { ...options, [k]: !options[k] },
                              })
                            }
                          />
                          {finishes[k]}
                        </label>
                      ))}
                  </>
                )}
              </div>
              {active && (
                <div className="facade-row strip">
                  <strong>
                    {entities.find((e) => e.entity_id === selected)?.label ??
                      '건물 선택'}
                  </strong>
                  {building?.bands.map((b, i) => {
                    const piece = b.pieces.find(
                      (p) => canFit(p) && p.floors > withheld,
                    )
                    return (
                      <button
                        key={b.band_id}
                        data-band={b.band_id}
                        title={b.handle}
                        aria-pressed={b === band}
                        onClick={() =>
                          pickFacade(
                            building.entity_id,
                            piece?.zone_id ?? null,
                            revision,
                            b.band_id,
                            piece?.piece_id ?? null,
                          )
                        }
                      >
                        {i + 1} ·{' '}
                        {piece
                          ? hidden.includes(b.band_id)
                            ? '제외'
                            : b.floors + 'F'
                          : '보류'}
                      </button>
                    )
                  })}
                  {focus && facade?.part && (
                    <strong>
                      입체 선택 ·{' '}
                      {
                        {
                          glass: '유리',
                          frame: '창틀',
                          rail: '난간',
                          trim: '마감',
                        }[facade.part]
                      }
                    </strong>
                  )}
                  {band && displayed > 0 && (
                    <label>
                      <input
                        type="checkbox"
                        checked={!!included}
                        onChange={() =>
                          change({
                            ...settings,
                            hidden: included
                              ? [...hidden, band.band_id]
                              : hidden.filter((x) => x !== band.band_id),
                          })
                        }
                      />
                      이 구간 표시
                    </label>
                  )}
                  {!band && (
                    <span>
                      {building?.warnings.join(' ') ||
                        (segments.length
                          ? '평면의 외벽 선 또는 입체 창호를 선택하세요.'
                          : '판독 가능한 띠가 없습니다.')}
                    </span>
                  )}
                </div>
              )}
            </section>
          )}
          {walls.study && openLines ? (
            <WallTools w={walls} desk={openLines} />
          ) : (
            <CampusTools c={campus} />
          )}
          {children}
          {walls.study ? <WallProof w={walls} /> : <CampusProof c={campus} />}
          {active && !campus.study && !walls.study && (
            <aside
              className="facade-info"
              data-testid="facade-info"
              data-entity={building?.entity_id ?? ''}
              data-handle={band?.handle ?? ''}
            >
              {building?.pilotis?.map((x) => (
                <p key={x.evidence_id}>
                  <a
                    href={
                      '?' +
                      new URLSearchParams({
                        project,
                        view: 'sources',
                        evidence: x.evidence_id,
                      })
                    }
                    target="_blank"
                    rel="noreferrer"
                  >
                    필로티 주석 · {x.handle} ↗
                  </a>{' '}
                  범위 미확정 · 이 동의 하부 {withheld}개 층은 예시 반복에서
                  제외합니다.
                </p>
              ))}
              {band && (
                <>
                  <div className="facade-facts">
                    <div>
                      <small>원본 평면 · +{band.axis} 순서</small>
                      <strong>
                        {band.handle}　{metres(band.source_width_m)}
                      </strong>
                      <a
                        target="_blank"
                        rel="noreferrer"
                        href={
                          '?' +
                          new URLSearchParams({
                            project,
                            view: 'sources',
                            evidence: band.evidence_id,
                          })
                        }
                      >
                        INSERT {band.insert_handle} ↗
                      </a>{' '}
                      · 정의 {band.block_handle} · 레코드 {band.definition_id}
                    </div>
                    <div>
                      <small>
                        원본 층수 {band.floor_handle || '귀속 보류'} ·{' '}
                        {band.floors ? band.floors + 'F' : '미확인'}
                      </small>
                      <strong>
                        {band.breaks_m.length
                          ? '안쪽 꺾임 ' + band.breaks_m.map(metres).join(' / ')
                          : '내부 분할 가정'}
                      </strong>
                      층수 문자 위치는 창 중심으로 사용하지 않습니다.
                    </div>
                    <div>
                      <small>
                        {band.pieces.length
                          ? '외벽 지지 ' + metres(supported)
                          : '외벽 적용 보류'}
                      </small>
                      <strong>표시 {metres(included ? displayed : 0)}</strong>
                      제외{' '}
                      {mm(
                        Math.max(
                          0,
                          band.source_width_m - (included ? displayed : 0),
                        ),
                      )}
                    </div>
                  </div>
                  <div className="facade-row fragments">
                    {band.pieces.map((piece) => (
                      <button
                        key={piece.piece_id}
                        disabled={!canFit(piece) || piece.floors <= withheld}
                        aria-pressed={current?.piece === piece}
                        onClick={() =>
                          select({
                            entity: building!.entity_id,
                            band,
                            piece,
                            withheld,
                          })
                        }
                      >
                        {ord(piece)} · {metres(piece.end_m - piece.start_m)} ·{' '}
                        {withheld ? withheld + 1 + '–' : ''}
                        {piece.floors}층 × {piece.floor_height_m} m ·{' '}
                        {Math.abs(piece.gap_m) < 1e-6
                          ? '외벽 일치'
                          : '원본에서 ' +
                            (piece.gap_m > 0 ? '바깥' : '안') +
                            '쪽으로 ' +
                            mm(Math.abs(piece.gap_m)) +
                            ' 투영'}{' '}
                        {!canFit(piece) && '· 폭 또는 층고 부족'}
                      </button>
                    ))}
                  </div>
                  {band.warnings.map((w, i) => (
                    <p key={i}>{w}</p>
                  ))}
                </>
              )}
              <details>
                <summary>원본 근거와 외관 가정</summary>
                <p>
                  도면의 닫힌 띠와 외벽을 대조합니다. 같은 벽에 지지된 구간만
                  외벽으로 투영하고 높이 구역마다 자릅니다. 적용을 보류한 원본은
                  선택 시 평면에 점선으로만 표시됩니다. 0.72 m보다 좁은 조각과
                  층고 1.8 m 미만은 표시하지 않습니다.
                </p>
                <p>
                  큰 창 하단과 난간은 충분한 폭과 층고를 가진 칸에만 가정합니다.
                  멀리서는 윤곽과 분할 위주로 단순화합니다. 창
                  개수·폭·색상·유리·난간·줄눈·층별 반복은 검토용 예시입니다.
                  꺾임이 없는 띠의 내부 분할도 가정입니다. 원문 근거가 없는 면,
                  코어, 출입구, 필로티와 옥탑은 상세화를 보류했습니다. 연장된
                  구역과 돌출부의 실제 높이는 미확정입니다.
                </p>
                <p>
                  원문 외관 예시는 검토용 상세 GLB에 포함됩니다. 화면 표시
                  설정은 판본·분석·수량·비용·일조·표준 GLB를 바꾸지 않습니다.
                </p>
                {building?.warnings.map((w, i) => (
                  <p key={i}>{w}</p>
                ))}
              </details>
            </aside>
          )}
        </WallContext.Provider>
      </CampusContext.Provider>
    </Presentation.Provider>
  )
}
