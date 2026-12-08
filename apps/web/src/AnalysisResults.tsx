import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { sceneURL } from './SceneArchive'
import { sourcesURL } from './SourcesScreen'
import type { Check, Takeoff, Finding } from './analysisApi'
import { api, read } from './api'
import { anchor as getAnchor } from './sourceApi'

export const evaluatorNames: Record<string, string> = {
  path_width: '보행로 유효 폭',
  entity_count: '객체 수량',
  required_facility: '필수 시설',
  site_boundary: '부지 경계',
  forbidden_overlap: '금지 구역 중첩',
  planar_utility_clearance: '관로 평면 이격',
  utility_vertical_clearance: '관로 수직 이격',
  facility_clearance: '시설 이격',
  object_spacing: '객체 간격',
  path_connectivity: '보행로 연결',
  soil_depth: '식재 토심',
}
const outcomes: Record<Finding['outcome'], string> = {
  pass: '충족',
  fail: '위반',
  unknown: '확인 필요',
  not_applicable: '해당 없음',
}
export const runFreshness = {
  current: '현재 저장 기준',
  candidate: '승인 전 후보 기준',
  stale: '과거 기준',
}
function formatted(
  value: number | null | undefined,
  unit?: string | null,
  signed = false,
) {
  if (value == null) return '미확인'
  const n = new Intl.NumberFormat('ko-KR', {
    maximumFractionDigits: 5,
    signDisplay: signed ? 'exceptZero' : 'auto',
  }).format(value)
  return unit ? n + ' ' + unit : n
}
function EvidenceLink({
  project,
  id,
  entity,
  property,
}: {
  project: string
  id: string
  entity?: string
  property?: string
}) {
  const anchor = useQuery({
    queryKey: ['evidence-anchor', project, id],
    queryFn: () => getAnchor(project, id),
    staleTime: Infinity,
    retry: false,
  })
  const sourceId = anchor.data?.source_version_id
  const source = useQuery({
    queryKey: ['analysis-evidence-source', project, sourceId],
    enabled: !!sourceId,
    staleTime: Infinity,
    retry: false,
    queryFn: () =>
      api
        .GET('/projects/{project_id}/sources/{source_version_id}', {
          params: {
            path: { project_id: project, source_version_id: sourceId! },
          },
        })
        .then(read),
  })
  const url = new URL(sourcesURL(project, null, id), location.href)
  if (entity && property) {
    url.searchParams.set('entity', entity)
    url.searchParams.set('property', property)
  }
  return (
    <a
      data-evidence-id={id}
      data-source-version-id={sourceId}
      href={url.search}
      target="_blank"
      rel="noreferrer"
    >
      {source.data?.name ?? sourceId ?? id}
      {anchor.data?.locator_type === 'dxf_entity'
        ? ' · DXF 요소 ' + anchor.data.locator
        : ''}
    </a>
  )
}
export function EvidenceLinks({
  project,
  ids,
  label = '원문 근거',
  basis,
  entity,
  property,
}: {
  project: string
  ids: string[]
  label?: string
  basis?: string
  entity?: string
  property?: string
}) {
  const [page, setPage] = useState(0)
  const unique = Array.from(new Set(ids))
  const pageSize = 24,
    pageStart =
      Math.min(page, Math.max(0, Math.ceil(unique.length / pageSize) - 1)) *
      pageSize
  return (
    ids.length > 0 && (
      <nav
        aria-label={label}
        className="analysis-links"
        data-evidence-basis={basis}
      >
        <strong>{label}</strong>
        {unique.slice(pageStart, pageStart + pageSize).map((id) => (
          <EvidenceLink
            project={project}
            key={id}
            id={id}
            entity={entity}
            property={property}
          />
        ))}
        {unique.length > pageSize && (
          <div className="source-controls">
            <button
              disabled={pageStart === 0}
              onClick={() => setPage(pageStart / pageSize - 1)}
            >
              이전 근거
            </button>
            <span>
              {pageStart + 1}–{Math.min(unique.length, pageStart + pageSize)} /{' '}
              {unique.length}
            </span>
            <button
              disabled={pageStart + pageSize >= unique.length}
              onClick={() => setPage(pageStart / pageSize + 1)}
            >
              다음 근거
            </button>
          </div>
        )}
      </nav>
    )
  )
}
function FindingEvidence({
  project,
  finding,
  requirements,
}: {
  project: string
  finding: Finding
  requirements: Domain['Requirement'][]
}) {
  const cited = new Set(
    requirements
      .filter((r) => finding.requirement_ids?.includes(r.requirement_id))
      .flatMap((r) => [
        ...r.evidence_ids,
        ...r.values.flatMap((v) => v.evidence_ids),
      ]),
  )
  return (
    <>
      <EvidenceLinks
        project={project}
        label="확정 기준 원문"
        basis="requirement"
        ids={finding.evidence_ids.filter((id) => cited.has(id))}
      />
      <EvidenceLinks
        project={project}
        label="검사 입력 근거"
        basis="finding"
        ids={finding.evidence_ids.filter((id) => !cited.has(id))}
      />
    </>
  )
}
function FormulaEvidence({
  project,
  row,
}: {
  project: string
  row: Domain['QuantityRow']
}) {
  const basis = row.evidence_basis
  if (!basis)
    return (
      <div>
        <p>
          이전 실행입니다. 산식 입력별 근거를 보려면 같은 기준에서 수량을 다시
          산출하세요.
        </p>
        <EvidenceLinks project={project} ids={row.evidence_ids} />
      </div>
    )
  return (
    <section aria-label="산식 근거" data-testid="formula-evidence">
      <h4>산식 근거</h4>
      <EvidenceLinks
        project={project}
        label="설계 폭 (width_m)"
        basis="width_m"
        ids={basis.width_evidence_ids}
        entity={row.entity_ids?.length === 1 ? row.entity_ids[0] : undefined}
        property="width_m"
      />
      <EvidenceLinks
        project={project}
        label="객체·형상 근거"
        basis="geometry"
        ids={basis.geometry_evidence_ids}
      />
      <EvidenceLinks
        project={project}
        label="카탈로그 근거"
        basis="catalog"
        ids={basis.catalog_evidence_ids}
      />
      {!basis.width_evidence_ids.length &&
        !basis.geometry_evidence_ids.length &&
        !basis.catalog_evidence_ids.length && <p>기록된 원문 근거 없음</p>}
    </section>
  )
}
export function RunContext({
  run,
  active,
}: {
  run: Check | Takeoff
  active: string
}) {
  return (
    <details className="run-context">
      <summary>실행 기준과 버전</summary>
      <p>
        결과 기준 <code>{run.review_context_id}</code>
        {run.review_context_id === active && ' · 화면과 동일'}
      </p>
      <p>
        비교 기준 <code>{run.baseline_review_context_id ?? '없음'}</code>
      </p>
      <dl>
        {Object.entries(run.context ?? {})
          .filter(([key]) => !['project_id', 'review_context_id'].includes(key))
          .map(([key, id]) => (
            <div key={key}>
              <dt>
                {(
                  {
                    scene_revision_id: '장면',
                    requirement_set_version_id: '확정 요구',
                    rule_pack_version_id: '규칙 팩',
                    catalog_version_id: '카탈로그',
                    source_manifest_version_id: '원본 자료',
                    analysis_profile_version_id: '분석 프로필',
                  } as Record<string, string>
                )[key] ?? key}
              </dt>
              <dd>
                <code>{id}</code>
              </dd>
            </div>
          ))}
        <div>
          <dt>평가 엔진</dt>
          <dd>
            {run.fingerprint.engine} · {run.fingerprint.engine_version}
          </dd>
        </div>
        <div>
          <dt>입력 SHA-256</dt>
          <dd>
            <code>{run.fingerprint.input_sha256}</code>
          </dd>
        </div>
      </dl>
    </details>
  )
}
export function CheckResults({
  project,
  run,
  active,
  focus,
  makeIssue,
  requirements,
}: {
  project: string
  run: Check
  active: string
  focus: (finding: Finding) => void
  makeIssue?: (finding: Finding) => void
  requirements: Domain['Requirement'][]
}) {
  const [filter, setFilter] = useState('all')
  const hard = run.findings.filter(
    (f) => f.enforcement === 'hard' && f.outcome === 'fail',
  ).length
  const unresolved = run.findings.filter(
    (f) => f.enforcement === 'hard' && f.outcome === 'unknown',
  ).length
  const sceneId = run.context?.scene_revision_id
  return (
    <section
      className="analysis-result"
      data-testid="check-result"
      data-run-id={run.check_run_id}
      data-freshness={run.freshness}
      data-context-id={run.review_context_id}
    >
      <header>
        <h3>공간 검사 결과</h3>
        <span>
          {run.freshness ? runFreshness[run.freshness] : '기준 확인 중'}
        </span>
      </header>
      <p className={hard ? 'analysis-warning' : 'analysis-summary'}>
        {hard
          ? '설계 승인 차단 · 필수 규칙 위반 ' + hard + '건'
          : unresolved
            ? '필수 규칙 확인 필요 ' + unresolved + '건'
            : '필수 규칙 위반 0건'}
      </p>
      <RunContext run={run} active={active} />
      <label>
        판정 필터{' '}
        <select
          aria-label="판정 필터"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="all">전체 판정</option>
          {Object.entries(outcomes).map(([key, label]) => (
            <option key={key} value={key}>
              {label} · {run.findings.filter((f) => f.outcome === key).length}
            </option>
          ))}
        </select>
      </label>
      {run.findings
        .filter((f) => filter === 'all' || f.outcome === filter)
        .map((f) => (
          <article
            key={f.finding_id}
            className={'analysis-finding ' + f.outcome}
            data-testid="finding"
            data-finding-id={f.finding_id}
            data-evaluator-key={f.evaluator_key}
            data-outcome={f.outcome}
            data-entity-ids={f.entity_ids.join(',')}
            data-enforcement={f.enforcement}
          >
            <header>
              <strong>
                {evaluatorNames[f.evaluator_key ?? ''] ?? f.rule_id}
              </strong>
              <span>
                {outcomes[f.outcome]} ·{' '}
                {f.enforcement === 'hard' ? '필수' : '참고'}
              </span>
            </header>
            <p>{f.message}</p>
            {(f.measured_value != null ||
              f.threshold_value != null ||
              f.delta != null) && (
              <p>
                계산값 {formatted(f.measured_value, f.unit)} · 기준{' '}
                {formatted(f.threshold_value, f.unit)} · 차이{' '}
                {formatted(f.delta, f.unit, true)}
              </p>
            )}
            {!!f.missing_inputs.length && (
              <p>필요한 자료 · {f.missing_inputs.join(', ')}</p>
            )}
            {!!f.requirement_ids?.length && (
              <ul>
                {f.requirement_ids.map((id) => (
                  <li key={id}>
                    확정 요구 ·{' '}
                    {requirements.find((r) => r.requirement_id === id)?.text ??
                      id}
                  </li>
                ))}
              </ul>
            )}
            {!!f.entity_ids.length && (
              <small>대상 · {f.entity_ids.join(', ')}</small>
            )}
            <div className="analysis-links">
              {(f.entity_ids.length > 0 || f.geometry) &&
                active === run.review_context_id && (
                  <button className="action" onClick={() => focus(f)}>
                    대상 객체 보기
                  </button>
                )}
              {sceneId && (
                <a
                  href={sceneURL(project, sceneId, f.entity_ids[0], {
                    runId: run.check_run_id,
                    findingId: f.finding_id,
                  })}
                  target="_blank"
                  rel="noreferrer"
                >
                  검사 시점 장면
                </a>
              )}
              {makeIssue && (
                <button className="action" onClick={() => makeIssue(f)}>
                  이슈 만들기
                </button>
              )}
            </div>
            <FindingEvidence
              project={project}
              finding={f}
              requirements={requirements}
            />
          </article>
        ))}
      {!run.findings.length && <p>이 실행의 검사 항목이 없습니다.</p>}
    </section>
  )
}
const categoryNames: Record<string, string> = {
  path_paving: '보행로 포장 면적',
  path_length: '보행로 중심선 길이',
  tree: '수목',
  facility: '시설',
  lawn: '잔디',
  planting_area: '식재 면적',
  shrubs: '관목',
  utility: '관로',
  tree_count: '수목 수량',
  facility_count: '시설 수량',
}
export function Quantities({
  project,
  run,
  active,
  select,
}: {
  project: string
  run: Takeoff
  active: string
  select: (id: string) => void
}) {
  return (
    <section
      className="analysis-result"
      data-testid="quantity-result"
      data-run-id={run.quantity_run_id}
      data-freshness={run.freshness}
      data-context-id={run.review_context_id}
    >
      <header>
        <h3>수량·개략 비용</h3>
        <span>
          {run.freshness ? runFreshness[run.freshness] : '기준 확인 중'}
        </span>
      </header>
      <RunContext run={run} active={active} />
      {run.path_area_method && (
        <p data-testid="quantity-policy-method">
          포장면적 산식 ·{' '}
          {run.path_area_method === 'polygon_only'
            ? '폴리곤 실면적만'
            : '중심선 × 설계 폭 / 폴리곤 실면적'}
        </p>
      )}
      {!!run.excluded_entity_ids?.length && (
        <p data-testid="quantity-policy-excluded">
          산출 제외 · {run.excluded_entity_ids.join(', ')} ·{' '}
          {run.exclusion_reason}
        </p>
      )}
      {run.metrics.length > 0 && (
        <dl className="analysis-metrics">
          {run.metrics.map((m) => (
            <div key={m.key} data-metric-key={m.key}>
              <dt>{m.definition}</dt>
              <dd>
                {formatted(m.value, m.unit)}
                {m.state === 'assumed' ? ' · 가정' : ''}
              </dd>
              {m.missing_inputs.length > 0 && (
                <small>{m.missing_inputs.join(', ')}</small>
              )}
            </div>
          ))}
        </dl>
      )}
      {run.rows.map((r, i) => (
        <article
          key={i}
          className="quantity-row"
          data-testid="quantity-row"
          data-category={r.category}
          data-unit={r.unit}
          data-catalog-item-id={r.catalog_item_id ?? ''}
          data-quantity={r.quantity ?? 'null'}
          data-delta={r.delta ?? 'null'}
        >
          <header>
            <strong>{categoryNames[r.category] ?? r.category}</strong>
            <span>{formatted(r.quantity, r.unit)}</span>
          </header>
          <p>{r.formula}</p>
          {!!r.cad_measured_areas?.length && (
            <details>
              <summary>
                CAD 경계별 개별 면적 {r.cad_measured_areas.length}건
              </summary>
              <table>
                <thead>
                  <tr>
                    <th>장면 객체</th>
                    <th>검산 면적 (m²)</th>
                  </tr>
                </thead>
                <tbody>
                  {r.cad_measured_areas.map(({ entity_id, area_m2 }) => (
                    <tr key={entity_id}>
                      <td>
                        {active === run.review_context_id ? (
                          <button
                            className="text-tool"
                            onClick={() => select(entity_id)}
                          >
                            {entity_id}
                          </button>
                        ) : run.context ? (
                          <a
                            href={sceneURL(
                              project,
                              run.context.scene_revision_id,
                              entity_id,
                            )}
                            target="_blank"
                            rel="noreferrer"
                          >
                            {entity_id}
                          </a>
                        ) : (
                          entity_id
                        )}
                      </td>
                      <td>
                        {area_m2.toLocaleString('ko-KR', {
                          maximumFractionDigits: 6,
                        })}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          )}
          {!!r.warnings?.length && (
            <ul className="analysis-warning" aria-label="산출 주의사항">
              {r.warnings.map((warning, i) => (
                <li key={i}>{warning}</li>
              ))}
            </ul>
          )}
          <p>
            비교 기준 {formatted(r.baseline_quantity, r.unit)} · 증감{' '}
            {formatted(r.delta, r.unit, true)}
          </p>
          {r.catalog_item_id && <p>카탈로그 · {r.catalog_item_id}</p>}
          {(r.entity_ids ?? []).length > 0 && (
            <div className="analysis-links">
              대상 객체{' '}
              {(r.entity_ids ?? []).map((id) =>
                active === run.review_context_id ? (
                  <button
                    key={id}
                    className="text-tool"
                    onClick={() => select(id)}
                  >
                    {id}
                  </button>
                ) : run.context ? (
                  <a
                    key={id}
                    target="_blank"
                    rel="noreferrer"
                    href={sceneURL(project, run.context.scene_revision_id, id)}
                  >
                    {id}
                  </a>
                ) : (
                  <span key={id}>{id}</span>
                ),
              )}
            </div>
          )}
          {!!run.baseline_review_context_id && (
            <p>
              {(
                [
                  ['이동', r.moved_entity_ids],
                  ['추가', r.added_entity_ids],
                  ['삭제', r.removed_entity_ids],
                ] as const
              )
                .map(
                  ([label, ids]) =>
                    label +
                    ' ' +
                    (ids?.length ?? 0) +
                    (ids?.length ? ' (' + ids.join(', ') + ')' : ''),
                )
                .join(' · ')}
            </p>
          )}
          <p>
            {r.subtotal == null
              ? '비용 미산정 · 합계 제외 · ' +
                (r.excluded_reason ?? '가격 근거 미확인')
              : '개략 금액 ' + formatted(r.subtotal, r.currency)}
          </p>
          {r.unit_price != null && (
            <p>
              단가 {formatted(r.unit_price, r.currency)} / {r.unit}
            </p>
          )}
          {(r.price_source || r.price_date || r.price_scope) && (
            <p>
              가격 근거 ·{' '}
              {[r.price_source, r.price_date, r.price_scope]
                .filter(Boolean)
                .join(' · ')}
            </p>
          )}
          <FormulaEvidence project={project} row={r} />
        </article>
      ))}
      {!run.rows.length && <p>산출할 객체가 없습니다.</p>}
    </section>
  )
}
