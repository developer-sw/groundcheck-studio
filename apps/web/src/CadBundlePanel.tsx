import { instanceReader } from './cadEdition'
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, loadStudio, read, uniqueHeader } from './api'
import { allPages, jobs, sources } from './sourceApi'

type Drawing = Domain['CadBundleDrawing']
type Bundle = Domain['CadBundle']
const id = () => crypto.randomUUID()

function HandleLookup({
  audit,
}: {
  audit: Domain['CadConversion']['handle_audit']
}) {
  const [input, setInput] = useState('')
  const key = input.trim().toUpperCase()
  const same = (handle: string) => handle.toUpperCase() === key
  const pair =
    key && audit.changed.find((p) => same(p.original) || same(p.derived))
  let result = '대조 범위에서 찾을 수 없습니다.'
  if (key && audit.unchanged.some(same))
    result = '원본과 변환본의 handle이 같습니다.'
  else if (pair) result = `원본 ${pair.original} → 변환본 ${pair.derived}`
  else if (key && audit.missing.some(same)) result = '원본에서만 확인했습니다.'
  else if (key && audit.added.some(same)) result = '변환본에서만 확인했습니다.'
  return (
    <div>
      <label>
        원본·변환본 handle 검색{' '}
        <input
          value={input}
          maxLength={32}
          onChange={(e) => setInput(e.target.value)}
        />
      </label>
      {key && <output>{result}</output>}
    </div>
  )
}

type PlacementPin = NonNullable<
  Domain['CadBundleRequest']['placement_calibrations']
>[number]

function PlacementReview({
  bundle,
  reference,
  options,
  busy,
  save,
}: {
  bundle: Bundle
  reference: Bundle['placements'][number]
  options: string[]
  busy: boolean
  save: (pins: PlacementPin[], tolerance: number) => void
}) {
  const [calibration, setCalibration] = useState('')
  const [tolerance, setTolerance] = useState(
    String(bundle.registration_tolerance_m ?? ''),
  )
  const target = reference.target_source_version_id
  if (
    !target ||
    reference.space !== 'model' ||
    !['resolved', 'registration_required'].includes(reference.status)
  )
    return null
  return (
    <details>
      <summary>이 배치의 기준점 지정</summary>
      <p>해당 참조 위치에서 검수한 대상 도면의 보정 판본을 선택하세요.</p>
      <label>
        배치별 보정 판본{' '}
        <select
          value={calibration}
          onChange={(e) => setCalibration(e.target.value)}
        >
          <option value="">보정 선택</option>
          {options.map((key) => (
            <option key={key}>{key}</option>
          ))}
        </select>
      </label>
      <label>
        허용오차(m){' '}
        <input
          type="number"
          min="0"
          step="any"
          value={tolerance}
          onChange={(e) => setTolerance(e.target.value)}
        />
      </label>
      <button
        disabled={
          busy ||
          !calibration ||
          !tolerance ||
          !Number.isFinite(Number(tolerance)) ||
          Number(tolerance) < 0
        }
        onClick={() => {
          const pin = {
            owner_source_version_id: reference.owner_source_version_id,
            target_source_version_id: target,
            insert_path: reference.insert_path,
            calibration_version_id: calibration,
          }
          const pins = (bundle.placement_calibrations ?? []).filter(
            (p) =>
              p.owner_source_version_id !== pin.owner_source_version_id ||
              JSON.stringify(p.insert_path) !== JSON.stringify(pin.insert_path),
          )
          save([...pins, pin], Number(tolerance))
        }}
      >
        이 배치 보정을 사용한 새 묶음 생성
      </button>
    </details>
  )
}

async function activate(project_id: string, bundle: Bundle) {
  const snapshot = await loadStudio(project_id),
    { context, branch, etag } = snapshot
  const path = { project_id }
  const old = read(
    await api.GET(
      '/projects/{project_id}/source-manifests/{source_manifest_version_id}',
      {
        params: {
          path: {
            project_id,
            source_manifest_version_id: context.source_manifest_version_id,
          },
        },
      },
    ),
  )
  const relevant = new Set(bundle.drawings.map((d) => d.source_version_id))
  const previous = await Promise.all(
    (old.cad_bundle_ids ?? []).map((bundle_id) =>
      api
        .GET('/projects/{project_id}/cad/bundles/{bundle_id}', {
          params: { path: { project_id, bundle_id } },
        })
        .then(read),
    ),
  )
  const keep = previous.filter(
    (b) => !b.drawings.some((d) => relevant.has(d.source_version_id)),
  )
  const replace = new Set(
    bundle.drawings
      .filter((d) => d.calibration_version_id)
      .map((d) => d.source_version_id),
  )
  const cals = await Promise.all(
    old.calibration_version_ids.map((calibration_version_id) =>
      api
        .GET('/projects/{project_id}/calibrations/{calibration_version_id}', {
          params: { path: { project_id, calibration_version_id } },
        })
        .then(read),
    ),
  )
  const document = read(
    await api.POST('/projects/{project_id}/source-manifests', {
      params: { path, header: uniqueHeader() },
      body: {
        ...old,
        source_manifest_version_id: id(),
        source_version_ids: [
          ...new Set([...old.source_version_ids, ...relevant]),
        ],
        calibration_version_ids: [
          ...new Set([
            ...cals
              .filter((c) => !replace.has(c.source_version_id))
              .map((c) => c.calibration_version_id),
            ...bundle.drawings.flatMap((d) =>
              d.calibration_version_id ? [d.calibration_version_id] : [],
            ),
          ]),
        ],
        cad_bundle_ids: [...keep.map((b) => b.bundle_id), bundle.bundle_id],
      },
    }),
  )
  read(
    await api.PUT('/projects/{project_id}/branches/{branch_id}/context', {
      params: {
        path: { project_id, branch_id: branch.branch_id },
        header: { ...uniqueHeader(), 'If-Match': etag },
      },
      body: {
        base_review_context_id: context.review_context_id,
        scene_revision_id: context.scene_revision_id,
        rule_pack_version_id: context.rule_pack_version_id,
        catalog_version_id: context.catalog_version_id,
        requirement_set_version_id: context.requirement_set_version_id,
        analysis_profile_version_id: context.analysis_profile_version_id,
        source_manifest_version_id: document.source_manifest_version_id,
      },
    }),
  )
}

export function CadBundlePanel({
  projectId: project_id,
  canWrite,
}: {
  projectId: string
  canWrite: boolean
}) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false),
    [selected, setSelected] = useState<Record<string, Drawing>>({})
  const [busy, setBusy] = useState(false),
    [message, setMessage] = useState(''),
    [tolerance, setTolerance] = useState('')
  const [conversion, setConversion] = useState<Domain['CadConversionRequest']>()
  const path = { project_id }
  const query = useQuery({
    queryKey: ['cad-review', project_id],
    enabled: open,
    queryFn: async () => {
      const [files, runs, conversions, bundles] = await Promise.all([
        sources(path),
        jobs(path),
        allPages((cursor) =>
          api
            .GET('/projects/{project_id}/cad/conversions', {
              params: { path, query: { cursor, limit: 100 } },
            })
            .then(read),
        ),
        allPages((cursor) =>
          api
            .GET('/projects/{project_id}/cad/bundles', {
              params: { path, query: { cursor, limit: 100 } },
            })
            .then(read),
        ),
      ])
      return {
        files,
        runs,
        conversions: conversions as Domain['CadConversion'][],
        bundles: bundles as Bundle[],
      }
    },
  })
  async function action(f: () => Promise<void>, success: string) {
    setBusy(true)
    setMessage('')
    try {
      await f()
      setMessage(success)
      await queryClient.invalidateQueries({
        queryKey: ['cad-review', project_id],
      })
      await Promise.all(
        ['studio', 'sources', 'manifest-inputs'].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key, project_id] }),
        ),
      )
    } catch (e) {
      setMessage(e instanceof Error ? e.message : 'CAD 검수 요청 실패')
    } finally {
      setBusy(false)
    }
  }
  const data = query.data
  return (
    <details
      onToggle={(e) => setOpen(e.currentTarget.open)}
      className="cad-bundle-panel"
    >
      <summary>CAD 원본·변환 기록과 외부참조 정합</summary>
      {query.isError && <p role="alert">{String(query.error)}</p>}
      {data && (
        <>
          <h3>DWG → DXF 변환 이력</h3>
          {data.conversions.map((c) => (
            <details key={c.conversion_id}>
              <summary>
                {
                  data.files.find(
                    (f) => f.source_version_id === c.derived_source_version_id,
                  )?.name
                }{' '}
                · {c.tool} {c.tool_version}
              </summary>
              <p>
                원본 SHA-256 <code>{c.original_sha256}</code>
                <br />
                변환본 SHA-256 <code>{c.derived_sha256}</code>
              </p>
              <p>
                {c.handle_audit.assessed_scope} · 유지{' '}
                {c.handle_audit.unchanged.length} · 변경{' '}
                {c.handle_audit.changed.length} · 누락{' '}
                {c.handle_audit.missing.length} · 추가{' '}
                {c.handle_audit.added.length}
              </p>
              <p>
                {c.source_unit} · {c.coordinate_note}
              </p>
              <p>
                변환 시각{' '}
                <time dateTime={c.converted_at}>{c.converted_at}</time> · 옵션{' '}
                <code>{c.options.join(' ')}</code>
              </p>
              <HandleLookup audit={c.handle_audit} />
              {c.warnings.map((w, i) => (
                <p key={i}>{w}</p>
              ))}
            </details>
          ))}
          {canWrite && (
            <fieldset disabled={busy}>
              <legend>로컬 변환 기록 등록</legend>
              <label>
                검토한 변환 기록 JSON{' '}
                <input
                  type="file"
                  accept=".json"
                  onChange={async (e) => {
                    setConversion(undefined)
                    const f = e.target.files?.[0]
                    if (!f) return
                    try {
                      if (f.size > 8 * 1024 * 1024)
                        throw Error('8 MiB 이하의 변환 기록을 선택하세요.')
                      const v = JSON.parse(await f.text())
                      if (
                        !v ||
                        typeof v.tool !== 'string' ||
                        !data.files.some(
                          (s) =>
                            s.kind === 'dwg' &&
                            s.source_version_id ===
                              v.original_source_version_id &&
                            s.sha256 === v.original_sha256,
                        ) ||
                        !data.files.some(
                          (s) =>
                            s.kind === 'dxf' &&
                            s.source_version_id ===
                              v.derived_source_version_id &&
                            s.sha256 === v.derived_sha256,
                        )
                      )
                        throw Error(
                          '이 프로젝트에서 보관한 DWG와 DXF의 판본 ID 및 해시를 확인하세요.',
                        )
                      setConversion(v)
                      setMessage('')
                    } catch (err) {
                      setMessage(String(err))
                    }
                  }}
                />
              </label>
              {conversion && (
                <p>
                  {conversion.tool} {conversion.tool_version} ·{' '}
                  {conversion.coordinate_note}
                </p>
              )}
              <button
                disabled={!conversion}
                onClick={() =>
                  action(async () => {
                    if (!conversion) return
                    read(
                      await api.POST('/projects/{project_id}/cad/conversions', {
                        params: { path, header: uniqueHeader() },
                        body: conversion,
                      }),
                    )
                    setConversion(undefined)
                  }, '변환 기록을 등록했습니다.')
                }
              >
                변환 기록 등록
              </button>
            </fieldset>
          )}
          <h3>프로젝트에서 승인할 도면 묶음</h3>
          {canWrite && (
            <fieldset disabled={busy}>
              <legend>도면과 참조 파일명</legend>
              {data.files
                .filter((f) => f.kind === 'dxf')
                .map((f) => {
                  const sid = f.source_version_id,
                    matches = data.runs.filter(
                      (j) =>
                        j.source_version_id === sid &&
                        instanceReader(j.adapter_version) &&
                        j.status === 'succeeded',
                    )
                  const s = selected[sid]
                  return (
                    <div key={sid}>
                      <label>
                        <input
                          type="checkbox"
                          checked={!!s}
                          disabled={!matches.length}
                          onChange={(e) =>
                            setSelected((prev) => {
                              const next = { ...prev }
                              if (e.target.checked) {
                                const conv = data.conversions.find(
                                  (c) => c.derived_source_version_id === sid,
                                )
                                next[sid] = {
                                  source_version_id: sid,
                                  alias:
                                    data.files.find(
                                      (f) =>
                                        f.source_version_id ===
                                        conv?.original_source_version_id,
                                    )?.name ?? f.name,
                                  import_result_id: matches[0].job_id,
                                  calibration_version_id:
                                    matches[0].calibration_version_id ??
                                    undefined,
                                  ...(conv
                                    ? { conversion_id: conv.conversion_id }
                                    : {}),
                                }
                              } else delete next[sid]
                              return next
                            })
                          }
                        />
                        {f.name}
                      </label>
                      {s && (
                        <>
                          <label>
                            참조명{' '}
                            <input
                              value={s.alias}
                              onChange={(e) =>
                                setSelected({
                                  ...selected,
                                  [sid]: { ...s, alias: e.target.value },
                                })
                              }
                            />
                          </label>
                          <label>
                            검수한 반입 판본{' '}
                            <select
                              value={s.import_result_id}
                              onChange={(e) => {
                                const j = matches.find(
                                  (v) => v.job_id === e.target.value,
                                )!
                                setSelected({
                                  ...selected,
                                  [sid]: {
                                    ...s,
                                    import_result_id: j.job_id,
                                    calibration_version_id:
                                      j.calibration_version_id ?? undefined,
                                  },
                                })
                              }}
                            >
                              {matches.map((j) => (
                                <option key={j.job_id} value={j.job_id}>
                                  {j.job_id} ·{' '}
                                  {j.calibration_version_id
                                    ? '보정 있음'
                                    : '원본 좌표'}
                                </option>
                              ))}
                            </select>
                          </label>
                        </>
                      )}
                    </div>
                  )
                })}
              <label>
                정합 허용오차(m){' '}
                <input
                  type="number"
                  min="0"
                  step="any"
                  value={tolerance}
                  onChange={(e) => setTolerance(e.target.value)}
                />
              </label>
              <button
                disabled={!Object.keys(selected).length}
                onClick={() =>
                  action(async () => {
                    read(
                      await api.POST('/projects/{project_id}/cad/bundles', {
                        params: { path, header: uniqueHeader() },
                        body: {
                          bundle_id: id(),
                          drawings: Object.values(selected),
                          ...(tolerance !== ''
                            ? { registration_tolerance_m: Number(tolerance) }
                            : {}),
                        },
                      }),
                    )
                  }, '참조 해석과 잔차를 기록했습니다.')
                }
              >
                참조 검토본 생성
              </button>
            </fieldset>
          )}
          {data.bundles.map((b) => (
            <details key={b.bundle_id}>
              <summary>
                {b.bundle_id} ·{' '}
                {b.registration_status === 'confirmed'
                  ? '정합 확인'
                  : '정합 검수 필요'}
              </summary>
              <ul>
                {b.placements.map((p, i) => (
                  <li key={i}>
                    {p.reference_name} · {p.layout} · {p.insert_path.join('/')}{' '}
                    · {p.status}
                    {p.display_transform && (
                      <small>
                        {' '}
                        · 후보 변환 [
                        {p.display_transform
                          .map((x) => Number(x.toPrecision(6)))
                          .join(', ')}
                        ]
                      </small>
                    )}
                    {p.registration_error_m != null && (
                      <span> · 잔차 {p.registration_error_m} m</span>
                    )}
                    {canWrite && (
                      <PlacementReview
                        bundle={b}
                        reference={p}
                        busy={busy}
                        options={[
                          ...new Set(
                            data.runs.flatMap((j) =>
                              j.source_version_id ===
                                p.target_source_version_id &&
                              j.status === 'succeeded' &&
                              instanceReader(j.adapter_version) &&
                              j.calibration_version_id
                                ? [j.calibration_version_id]
                                : [],
                            ),
                          ),
                        ]}
                        save={(pins, m) =>
                          action(async () => {
                            read(
                              await api.POST(
                                '/projects/{project_id}/cad/bundles',
                                {
                                  params: { path, header: uniqueHeader() },
                                  body: {
                                    bundle_id: id(),
                                    drawings: b.drawings,
                                    registration_tolerance_m: m,
                                    placement_calibrations: pins,
                                  },
                                },
                              ),
                            )
                          }, '배치별 기준점으로 새 도면 묶음을 검토했습니다.')
                        }
                      />
                    )}
                  </li>
                ))}
              </ul>
              {b.registration_status !== 'confirmed' && (
                <p>
                  원본과 참조 도면에서 같은 모서리나 경계점의 좌표를 짝지어
                  보정하고, 떨어진 제3점과 알려진 치수로 잔차를 확인하세요.
                </p>
              )}
              {canWrite && (
                <button
                  disabled={busy}
                  onClick={() =>
                    action(
                      () => activate(project_id, b),
                      '현재 장면을 유지하고 새 검토 기준을 활성화했습니다.',
                    )
                  }
                >
                  현재 검토 기준에 적용
                </button>
              )}
            </details>
          ))}
        </>
      )}
      {message && <p role="status">{message}</p>}
    </details>
  )
}
