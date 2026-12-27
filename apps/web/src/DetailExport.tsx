import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read } from './api'
import { resolveBuilding } from './buildingHeight'
import { canFit } from './FacadeWorkspace'
import { pins } from './SiteWorkspace'

type Detail = NonNullable<Domain['CreateExport']['detail_glb']>

export function DetailExport({
  project,
  scene,
  submit,
}: {
  project: string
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
  const [binding] = useState(() => pins(project))
  const [include, setInclude] = useState(!!binding)
  const [confirmed, confirm] = useState(false)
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
  const site = useQuery({
    queryKey: ['site', project, revision, binding],
    enabled: include && !!binding && buildings.length > 0,
    retry: false,
    queryFn: async ({ signal }) =>
      read(
        await api.GET('/projects/{project_id}/scenes/{revision_id}/landscape', {
          params: { path, query: binding! },
          signal,
        }),
      ),
  })
  const drawing =
    include && site.data?.scene_revision_id === revision ? site.data : undefined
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
    !!rows &&
    !facades.isError &&
    !facades.isFetching &&
    (!include || (!!drawing && !site.isError && !site.isFetching)) &&
    buildings.length > 0 &&
    !unresolved.length
  const error = facades.error || (include ? site.error : null)
  const trees = layers?.trees.filter(
    (t) => (t.height_m ?? 0) > 0 && (t.width_m || t.symbol_m || 0) > 0,
  )
  const fixtures = layers?.fixtures.filter(
    (f) => !f.inside_detail && f.kind !== 'parking' && f.kind !== 'other',
  )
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
          {binding && (
            <label>
              <input
                type="checkbox"
                checked={include}
                onChange={(e) => {
                  setInclude(e.target.checked)
                  confirm(false)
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
                  상세 경계 밖 시설 <b>{fixtures?.length}</b>개
                </span>
              </div>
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
                : '연결 도면이 없습니다. Studio 조경에서 먼저 도면을 연결할 수 있습니다.'}{' '}
              채택한 건물과 판독 가능한 외관만 출력합니다.
            </p>
          )}
          {error && (
            <p role="alert">
              {error.message}{' '}
              <button
                onClick={() => {
                  if (facades.isError) void facades.refetch()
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
              onChange={(e) => confirm(e.target.checked)}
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
