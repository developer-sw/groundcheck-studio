import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { api, evidence, read } from './api'
import { useQuery } from '@tanstack/react-query'
import { packId } from './impactApi'
import { sourcesURL } from './SourcesScreen'
import { createProvenance, reviewProvenance } from './impactApi'
import { PinLink, statuses, type PanelProps } from './ImpactGraphs'

const classes = {
  public_reference: '공개 참고자료',
  authorized_project: '사용 승인 프로젝트 자료',
  synthetic: '합성 자료',
  test_assumption: '시험 가정',
}
const labels: Record<string, string> = {
  tree: '수목',
  support: '지주대',
  facility: '시설물',
  paving: '포장재',
  utility: '관로',
  planting_space: '식재 공간',
  species: '수종',
  height_m: '높이(m)',
  root_collar_diameter_cm: '근원직경(cm)',
  dbh_cm: '흉고직경(cm)',
  canopy_radius_m: '수관 반경(m)',
  rootball_depth_m: '근분 깊이(m)',
  support_type: '지주 유형',
  specification: '규격',
  linked_tree_entity_id: '연결 수목',
  criterion_requirement_id: '적용 요구',
  facility_type: '시설 유형',
  installation_scope: '설치 범위',
  material_type: '재료',
  quantity_unit: '산출 단위',
  pipe_type: '관종',
  diameter_mm: '관경(mm)',
  depth_m: '깊이(m)',
  protection_width_m: '보호 폭(m)',
  soil_depth_m: '토심(m)',
  slab_depth_limit_m: '슬래브 토심 상한(m)',
  quantity_source_ref: '산출 근거',
  price_provenance_id: '단가 출처',
}
function safeUrl(value: string | null) {
  try {
    const u = new URL(value ?? '')
    return ['http:', 'https:'].includes(u.protocol) ? u.href : undefined
  } catch {
    return undefined
  }
}
export function ImpactSources({
  studio,
  data,
  busy,
  act,
  review,
  write,
}: PanelProps) {
  const [kind, setKind] =
    useState<Domain['DataProvenance']['data_class']>('synthetic')
  const [focus, setFocus] = useState('')
  const [pin, setPin] = useState(''),
    [edition, setEdition] = useState(''),
    [scope, setScope] = useState(''),
    [license, setLicense] = useState('')
  const [date, setDate] = useState(''),
    [url, setUrl] = useState('')
  const project = studio.project.project_id
  const pack = useQuery({
    queryKey: ['installed-data-pack', project, packId],
    queryFn: async () => {
      const response = await api.GET('/projects/{project_id}/data-packs/{pack_id}', {
        params: { path: { project_id: project, pack_id: packId } },
      })
      return response.response.status === 404 ? null : read(response)
    },
    staleTime: Infinity,
    retry: false,
  })
  const selected =
    data.provenances.find((p) => p.provenance_id === focus) ?? data.provenances[0]
  return (
    <section>
      {pack.error && <p role="alert">{pack.error.message}</p>}
      {pack.data && (
        <details className="impact-editor">
          <summary>데이터팩 원본 {pack.data.files.length}개</summary>
          <p>
            매니페스트 SHA-256 · <code>{pack.data.manifest_sha256}</code>
          </p>
          <ul>
            {pack.data.files.map((f) => (
              <li key={f.source_version_id}>
                <a
                  href={sourcesURL(project, f.source_version_id)}
                  target="_blank"
                  rel="noreferrer"
                >
                  {f.name}
                </a>
                <small>{f.sha256}</small>
              </li>
            ))}
          </ul>
        </details>
      )}
      <h2>출처 기록</h2>
      {write && (
        <details className="impact-editor">
          <summary>출처 입력</summary>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              act(async () => {
                const a = await evidence(project, pin.trim())
                const p = await createProvenance(project, {
                  provenance_id: crypto.randomUUID(),
                  data_class: kind,
                  source: {
                    evidence_id: a.anchor.evidence_id,
                    source_version_id: a.source.source_version_id,
                    source_sha256: a.source.sha256,
                  },
                  edition: edition.trim(),
                  issued_on: date || null,
                  valid_from: null,
                  valid_until: null,
                  license: license.trim(),
                  scope: scope.trim(),
                  external_transfer: 'denied',
                  origin_url: url.trim() || null,
                  uncertainty: [],
                  missing_inputs: [],
                })
                setFocus(p.provenance_id)
              })
            }}
          >
            <label>
              자료 등급
              <select
                value={kind}
                onChange={(e) => setKind(e.target.value as typeof kind)}
              >
                {Object.entries(classes).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <label>
              원문 근거 ID
              <input
                required
                list="impact-pins"
                value={pin}
                onChange={(e) => setPin(e.target.value)}
              />
            </label>
            <label>
              자료 판본
              <input
                required
                value={edition}
                onChange={(e) => setEdition(e.target.value)}
              />
            </label>
            <label>
              발행일
              <input
                type="date"
                value={date}
                onChange={(e) => setDate(e.target.value)}
              />
            </label>
            <label>
              자료 적용 범위
              <input
                required
                value={scope}
                onChange={(e) => setScope(e.target.value)}
              />
            </label>
            <label>
              이용 조건
              <input
                required
                value={license}
                onChange={(e) => setLicense(e.target.value)}
              />
            </label>
            <label>
              공식 자료 URL (선택)
              <input
                type="url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
              />
            </label>
            <button disabled={busy}>외부 전송 금지로 출처 등록</button>
          </form>
        </details>
      )}
      {selected ? (
        <>
          <label>
            출처 버전
            <select
              value={selected.provenance_id}
              onChange={(e) => setFocus(e.target.value)}
            >
              {data.provenances.map((p) => (
                <option key={p.provenance_id} value={p.provenance_id}>
                  {classes[p.data_class]} · {p.edition} · {p.provenance_id}
                </option>
              ))}
            </select>
          </label>
          <dl>
            <dt>판본 · 검수</dt>
            <dd>
              {selected.edition} · {statuses[selected.review_status]} ·{' '}
              {selected.reviewer} {selected.reviewed_at}
            </dd>
            <dt>적용 범위</dt>
            <dd>{selected.scope}</dd>
            <dt>발행 · 유효 기간</dt>
            <dd>
              {selected.issued_on ?? '미확인'} · {selected.valid_from ?? '미확인'} ~{' '}
              {selected.valid_until ?? '미확인'}
            </dd>
            <dt>이용 · 전송</dt>
            <dd>
              {selected.license} ·{' '}
              {selected.external_transfer === 'denied'
                ? '외부 전송 금지'
                : '프로젝트별 승인 필요'}
            </dd>
            <dt>원문 근거</dt>
            <dd>
              <PinLink pin={selected.source} project={project} />{' '}
              {safeUrl(selected.origin_url) && (
                <a
                  href={safeUrl(selected.origin_url)}
                  target="_blank"
                  rel="noreferrer"
                >
                  공식 자료 열기
                </a>
              )}
              <small>
                {selected.source.source_version_id} · {selected.source.source_sha256}
              </small>
            </dd>
            <dt>불확실성 · 누락</dt>
            <dd>
              {[...selected.uncertainty, ...selected.missing_inputs].join(' · ') ||
                '기록 없음'}
            </dd>
          </dl>
          {review &&
            selected.review_status === 'candidate' &&
            (['verified', 'rejected'] as const).map((s) => (
              <button
                key={s}
                disabled={busy}
                onClick={() =>
                  act(async () => {
                    const p = await reviewProvenance(
                      project,
                      selected.provenance_id,
                      s,
                    )
                    setFocus(p.provenance_id)
                  })
                }
              >
                {s === 'verified' ? '출처 확인' : '출처 반려'}
              </button>
            ))}
        </>
      ) : (
        <p>등록한 출처가 없습니다.</p>
      )}
      <h2>조경 부재</h2>
      {data.records.length === 0 ? (
        <p>등록한 부재 자료가 없습니다.</p>
      ) : (
        <div className="impact-records">
          {data.records.map((r) => (
            <details key={r.record_id}>
              <summary>
                {labels[r.attributes.kind]} · {r.target.id}
              </summary>
              <small>
                대상 버전 {r.target.version_id} · 검토 맥락 {r.review_context_id}
              </small>
              <dl>
                {Object.entries(r.attributes)
                  .filter(([k]) => k !== 'kind')
                  .map(([k, v]) => (
                    <div key={k}>
                      <dt>{labels[k] ?? k}</dt>
                      <dd>
                        {v === null
                          ? '미확인'
                          : typeof v === 'object'
                            ? v.id
                            : String(v)}
                      </dd>
                    </div>
                  ))}
              </dl>
              {r.provenance_ids.map((id) => (
                <button key={id} onClick={() => setFocus(id)}>
                  출처 보기 · {id}
                </button>
              ))}
            </details>
          ))}
        </div>
      )}
    </section>
  )
}
