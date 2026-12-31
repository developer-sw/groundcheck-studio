import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read } from './api'
import { resolveBuilding } from './buildingHeight'
import { buildingLinesQuery } from './buildingLines'
import { inDetailExport, canopyOf } from './siteCanopy'
import { canFit } from './FacadeWorkspace'
import { siteQuery, useSiteConnection } from './siteQueries'

type Detail = NonNullable<Domain['CreateExport']['detail_glb']>

export function DetailExport({
  project,
  contextId,
  branch,
  scene,
  submit,
}: {
  project: string
  branch: string
  contextId: string
  scene: Domain['MeetingSnapshot']['docs']['scene']
  submit: (detail: Detail) => void
}) {
  const revision = scene.scene_revision_id
  const path = { project_id: project, revision_id: revision }
  const buildings = scene.entities.filter(
    (b) => b.cad_class === 'building' && b.geometry.type === 'polygon',
  )
  const unresolved = buildings.filter(
    (b) => !b.height_zones && (resolveBuilding(b).heightM ?? 0) <= 0,
  )
  const linked = useSiteConnection(
    project,
    revision,
    branch,
    contextId,
    buildings.length > 0,
  )
  const { binding, connection } = linked
  const [exclude, setExclude] = useState(false)
  const include = !!binding && !exclude
  const [showLines, setShowLines] = useState(false)
  const lines = useQuery({
    ...buildingLinesQuery(project, revision),
    enabled: showLines,
  })
  const traces = lines.data?.buildings.reduce(
    (n, row) => n + row.paths.length,
    0,
  )
  const basis = include ? connection?.proof_sha256 : 'buildings-only'
  const review =
    basis &&
    JSON.stringify([
      project,
      revision,
      contextId,
      basis,
      showLines,
      showLines && lines.data?.edition,
    ])
  const [confirmedFor, confirm] = useState<string>()
  const facades = useQuery({
    queryKey: ['facades', project, revision],
    enabled: buildings.length > 0,
    retry: false,
    queryFn: async ({ signal }) =>
      read(
        await api.GET('/projects/{project_id}/scenes/{revision_id}/facades', {
          params: { path },
          signal,
        }),
      ),
  })
  const site = useQuery(
    siteQuery(
      project,
      revision,
      include ? binding : undefined,
      branch,
      contextId,
      connection?.proof_sha256,
    ),
  )
  const drawing =
    include && !site.isError && site.data?.scene_revision_id === revision
      ? site.data
      : undefined
  const confirmed = !!review && confirmedFor === review
  const layers = drawing?.layers
  const rows =
    facades.data?.scene_revision_id === revision
      ? facades.data.buildings
      : undefined
  const count = rows?.reduce((n, b) => {
    const held = Math.max(0, ...(b.pilotis ?? []).map((p) => p.withheld_floors))
    return (
      n +
      b.bands.filter((band) =>
        band.pieces.some((p) => canFit(p) && p.floors > held),
      ).length
    )
  }, 0)
  const ready =
    !linked.query.isLoading &&
    !!rows &&
    !facades.isError &&
    !facades.isFetching &&
    (!include || (!!drawing && !site.isError && !site.isFetching)) &&
    buildings.length > 0 &&
    !unresolved.length &&
    (!showLines || (!!traces && !lines.isError && !lines.isFetching))
  const error =
    facades.error ||
    (include ? site.error : null) ||
    (showLines ? lines.error : null)
  const trees = layers?.trees.filter(
    (t) => (t.height_m ?? 0) > 0 && (t.width_m || t.symbol_m || 0) > 0,
  )
  const fixtures = layers?.fixtures.filter(inDetailExport)
  const roofs = layers?.fixtures.filter((f) => f.kind === 'pergola')
  return (
    <div
      className="detail-export"
      data-testid="detail-export"
      data-revision={revision}
    >
      <header>
        <strong>검토용 상세 GLB</strong>
        <span>저장 장면 {revision.slice(0, 8)} · 미터 · Y-up</span>
      </header>
      {!buildings.length ? (
        <p role="alert">
          이 판본에 채택한 CAD 건물이 없습니다. 건물 높이 GLB를 사용하거나
          반입을 먼저 검수하세요.
        </p>
      ) : (
        <>
          <p>
            채택 CAD 건물 {buildings.length}동 · 판독 외관 {count ?? '확인 중'}
            개
          </p>
          {unresolved.length > 0 && (
            <p role="alert">
              높이 검수가 필요합니다.{' '}
              {unresolved.map((b) => b.entity_id).join(', ')}
            </p>
          )}
          {linked.query.isLoading && (
            <p>판본에 고정된 도면을 조회하고 있습니다…</p>
          )}
          {!binding && !linked.query.isLoading && (
            <p role="status">
              {linked.conflict
                ? '링크의 도면이 저장 판본과 다릅니다.'
                : (linked.query.error?.message ?? connection?.message)}{' '}
              조경을 포함하려면 Studio에서 저장 판본을 다시 확인하세요.
              {linked.query.isError && (
                <button type="button" onClick={() => linked.query.refetch()}>
                  연결 다시 조회
                </button>
              )}
            </p>
          )}
          {binding && (
            <label>
              <input
                type="checkbox"
                checked={include}
                onChange={(e) => {
                  setExclude(!e.target.checked)
                  confirm(undefined)
                }}
              />
              이 판본의 좌표 기준으로 연결 도면 포함
            </label>
          )}
          {layers && drawing ? (
            <>
              <div className="detail-counts">
                <span>
                  교목 <b>{trees?.length}</b>주
                </span>
                <span>
                  표면 원문 <b>{layers.areas.length}</b>개
                </span>
                <span>
                  시설 입체 기호 <b>{fixtures?.length}</b>개
                </span>
              </div>
              {!!layers.annex?.items.length && (
                <p data-testid="detail-annex">
                  부대시설 대조 · 평면 원선{' '}
                  {layers.annex.items.filter((v) => !v.label).length}개 · 해치
                  면{' '}
                  {
                    layers.annex.items.filter(
                      (v) => v.hatch && v.area_m2 && v.source.closed,
                    ).length
                  }
                  개 · 문자 근거{' '}
                  {layers.annex.items.filter((v) => v.label).length}건. 선을
                  지원하는 뷰어에서 확인하세요. 문자는 정렬점과 원문으로
                  기록하며 용도와 높이를 확정하지 않습니다.
                </p>
              )}
              {!!roofs?.length && (
                <p>
                  파고라 평면 기호 {roofs.length}곳 중 원선과 대응하는{' '}
                  {roofs.filter((f) => canopyOf(f)).length}곳을 입체로
                  표시합니다. 상세 구역 안의 기호도 포함하며, 수량표와 별도로
                  대조하세요.
                </p>
              )}
              <ul>
                {drawing.drawings.map((v) => (
                  <li key={v.role}>
                    {v.name} · <code>{v.source_version_id}</code>
                  </li>
                ))}
              </ul>
              <p>
                비교도는 대조에만 씁니다. 원문 규격이 부족한 수관은 기호
                지름으로 표시하며 시설의 외형은 가정입니다.
              </p>
            </>
          ) : include ? (
            <p>판본과 도면의 공통 원점·축척을 확인하고 있습니다.</p>
          ) : (
            <p>
              조경 제외 ·{' '}
              {binding
                ? '도면 포함을 해제했습니다.'
                : '포함할 조경 근거가 확인되지 않았습니다.'}{' '}
              채택한 건물과 판독 가능한 외관만 출력합니다.
            </p>
          )}
          <label>
            <input
              type="checkbox"
              data-testid="include-building-lines"
              checked={showLines}
              onChange={(e) => {
                setShowLines(e.target.checked)
                confirm(undefined)
              }}
            />
            검토용 건물 원선 포함 · 기준면에 별도 선 노드
            {include && ' · 외부 원선과 점자블록 기호 포함'}
          </label>
          {showLines && !lines.isError && (
            <p role="status">
              {lines.isFetching
                ? '저장 판본의 원선 확인 중…'
                : traces
                  ? '경로 ' +
                    traces +
                    '개 · 원선과 변, 단차 구간, 층별 근거 ID를 연결합니다. 선택 강조와 임시 단면은 제외합니다.'
                  : '이 판본에는 출력할 수 있는 건물 원선이 없습니다.'}
            </p>
          )}
          {showLines &&
            lines.data?.buildings.map(
              (b) =>
                b.warnings.length > 0 && (
                  <p key={b.entity_id}>
                    {buildings.find((e) => e.entity_id === b.entity_id)?.label}{' '}
                    · {b.warnings.join(' ')}
                  </p>
                ),
            )}
          {error && (
            <p role="alert">
              {error.message}{' '}
              <button
                onClick={() => {
                  if (facades.isError) void facades.refetch()
                  if (showLines && lines.isError) void lines.refetch()
                  if (include && site.isError) void site.refetch()
                }}
              >
                근거 다시 확인
              </button>
            </p>
          )}
          <p>
            층고·기준면과 창호·난간의 깊이는 표시용 가정을 포함합니다. 보류
            구간과 일시적인 선택·일조·주석·편집 후보는 제외합니다.
          </p>
          {!!rows?.some((b) => b.warnings.length) && (
            <details>
              <summary>동별 보류와 원문 해석</summary>
              {rows.map((b) =>
                b.warnings.length ? (
                  <p key={b.entity_id}>
                    {b.entity_id} · {b.warnings.join(' ')}
                  </p>
                ) : null,
              )}
            </details>
          )}
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => confirm(e.target.checked ? review : undefined)}
              disabled={!ready}
            />
            {include
              ? '선택 판본과 위 도면 판본을 확인했습니다'
              : '조경을 제외한 건물 판본을 확인했습니다'}
          </label>
          <button
            data-testid="detail-request"
            disabled={!ready || !confirmed}
            onClick={() =>
              submit({
                scene_revision_id: revision,
                ...(include ? { landscape: binding } : {}),
                ...(showLines ? { building_lines: true } : {}),
              })
            }
          >
            상세 GLB 생성 또는 기존 결과 열기
          </button>
        </>
      )}
    </div>
  )
}
