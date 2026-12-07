import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { EvidenceLinks, runFreshness } from './AnalysisResults'
import { sceneURL } from './SceneArchive'
import { sourcesURL } from './SourcesScreen'
import {
  analyzerNames,
  type Analyzer,
  type Feature,
  type PhysicalRun,
  type Profile,
} from './environmentApi'

const verdicts = {
  computed: '산출',
  pass: '충족',
  fail: '미달',
  unknown: '확인 필요',
  not_applicable: '해당 없음',
}
const valueStates = { computed: '계산값', assumed: '가정값', unknown: '미확인' }
export function analysisSceneURL(
  project: string,
  run: PhysicalRun,
  feature: Feature,
  entity?: string,
) {
  if (!run.context) return null
  const url = new URL(
    sceneURL(
      project,
      run.context.scene_revision_id,
      entity ?? feature.entity_ids[0],
    ),
    location.href,
  )
  url.searchParams.set('analysisRun', run.analysis_run_id)
  url.searchParams.set('feature', feature.feature_id)
  return url.search
}
function numberText(n: number | null, unit: string) {
  if (n === null) return '미확인'
  return (
    new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 5 }).format(n) +
    ' ' +
    unit
  )
}
function MetricValue({
  metric,
  reported = false,
}: {
  metric: Domain['Metric']
  reported?: boolean
}) {
  return (
    <p className="environment-value">
      <strong>{numberText(metric.value, metric.unit)}</strong>
      <span>
        {reported && metric.value !== null
          ? '보고값'
          : valueStates[metric.state]}
      </span>
    </p>
  )
}
function provenanceURL(
  project: string,
  p: NonNullable<Feature['external_provenance']>,
  evidence?: string,
) {
  const url = new URL(
    sourcesURL(project, p.source_version_id, evidence ?? null),
    location.href,
  )
  url.searchParams.set('record', p.locator)
  return url.search
}
function ExternalOrigin({
  project,
  feature,
}: {
  project: string
  feature: Feature
}) {
  const p = feature.external_provenance
  if (!p) return null
  return (
    <section className="environment-origin" data-testid="external-provenance">
      <h5>외부 전문 결과</h5>
      <p>
        {p.provider} · {p.method} · 보고 {p.reported_at}
      </p>
      <dl>
        <dt>원본 버전</dt>
        <dd>{p.source_version_id}</dd>
        <dt>원본 SHA-256</dt>
        <dd>{p.source_sha256}</dd>
        <dt>보고 장면 / 좌표계</dt>
        <dd>
          {p.scene_revision_id} / {p.frame_version_id}
        </dd>
        <dt>공간 범위</dt>
        <dd>{p.scope_entity_id}</dd>
      </dl>
      <a
        target="_blank"
        rel="noreferrer"
        href={provenanceURL(project, p, feature.evidence_ids[0])}
        data-record={p.locator}
      >
        전문 결과 원문 {p.locator}
      </a>
    </section>
  )
}
export function EnvironmentFeatures({
  project,
  run,
  profile,
  visible,
  entities,
  onFocus,
  onSelect,
}: {
  project: string
  run: PhysicalRun
  profile?: Profile
  visible: boolean
  entities: Domain['SceneEntity'][]
  onFocus: (feature: Feature) => void
  onSelect: (feature: Feature, entity: string) => void
}) {
  const [stamp, setStamp] = useState('')
  const [focusedId, setFocusedId] = useState<string | null>(null)
  const features = run.features ?? []
  function focus(feature: Feature, id?: string) {
    setFocusedId(feature.feature_id)
    if (id) onSelect(feature, id)
    else onFocus(feature)
  }
  const times = Array.from(
    new Set(features.flatMap((f) => (f.observed_at ? [f.observed_at] : []))),
  ).sort()
  const filtered = stamp
    ? features.filter((f) => f.observed_at === stamp)
    : features
  return (
    <section
      data-testid="environment-result"
      data-analysis-run-id={run.analysis_run_id}
      data-context-id={run.review_context_id}
      data-freshness={run.freshness}
    >
      <h3>{analyzerNames[run.analyzer_key as Analyzer] ?? run.analyzer_key}</h3>
      <p>
        <strong>
          {run.freshness ? runFreshness[run.freshness] : '실행 당시 기준'}
        </strong>{' '}
        · {run.fingerprint.engine} {run.fingerprint.engine_version}
      </p>
      <details>
        <summary>실행 입력과 가정</summary>
        <dl>
          <dt>검토 기준</dt>
          <dd>{run.review_context_id}</dd>
          <dt>장면</dt>
          <dd>{run.context?.scene_revision_id}</dd>
          <dt>프로필</dt>
          <dd>{run.context?.analysis_profile_version_id}</dd>
          <dt>근거 자료 버전</dt>
          <dd>{run.context?.source_manifest_version_id}</dd>
          <dt>입력 SHA-256</dt>
          <dd>{run.fingerprint.input_sha256}</dd>
        </dl>
        {profile && (
          <>
            <p>시간대 {profile.timezone}</p>
            {profile.assumptions.map((v, i) => (
              <p key={i}>{v}</p>
            ))}
            <pre>{JSON.stringify(profile, null, 2)}</pre>
          </>
        )}
      </details>
      {times.length > 0 && (
        <label>
          관측 시각
          <select
            aria-label="관측 시각"
            value={stamp}
            onChange={(e) => {
              const next = e.target.value
              setStamp(next)
              const layer = features.filter(
                (f) =>
                  f.observed_at === next && (f.geometry || f.overlays.length),
              )
              const previous = features.find((f) => f.feature_id === focusedId)
              const related =
                previous &&
                layer.find(
                  (f) =>
                    f.metric.key === previous.metric.key &&
                    f.entity_ids[0] === previous.entity_ids[0],
                )
              const shape =
                related ??
                layer.find((f) => f.metric.key === 'shadow_area_m2') ??
                layer[0]
              if (visible && shape) focus(shape)
            }}
          >
            <option value="">전체 시각</option>
            {times.map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
      )}
      {!features.length && (
        <>
          <p>이 실행에는 위치별 결과가 없습니다.</p>
          {run.metrics.map((m, i) => (
            <article key={i}>
              <h4>{m.key}</h4>
              <MetricValue metric={m} />
              <p>{m.definition}</p>
              {m.missing_inputs.join(' · ')}
            </article>
          ))}
        </>
      )}
      {filtered.map((f) => {
        const archive = analysisSceneURL(project, run, f)
        const labels = f.entity_ids.map((id) => ({
          id,
          name: entities.find((e) => e.entity_id === id)?.label ?? id,
        }))
        return (
          <article
            className="environment-feature"
            key={f.feature_id}
            data-testid="analysis-feature"
            data-feature-id={f.feature_id}
            data-metric-key={f.metric.key}
            data-outcome={f.outcome}
            data-observed-at={f.observed_at ?? ''}
            data-origin={f.external_provenance ? 'specialist' : 'screening'}
          >
            <header>
              <span>
                {f.external_provenance ? '외부 전문 결과' : '초기 검토'} ·{' '}
                {f.external_provenance
                  ? f.outcome === 'unknown'
                    ? '현 기준 확인 필요'
                    : '원본 보고'
                  : verdicts[f.outcome]}
              </span>
              <h4>{f.label}</h4>
            </header>
            <MetricValue metric={f.metric} reported={!!f.external_provenance} />
            <p>{f.metric.definition}</p>
            {f.threshold_value !== null && (
              <p>설계 기준 {numberText(f.threshold_value, f.metric.unit)}</p>
            )}
            {f.observed_at && (
              <p>
                관측 시각 <time>{f.observed_at}</time>
              </p>
            )}
            {f.metric.missing_inputs.length > 0 && (
              <p className="environment-missing">
                확인할 입력 · {f.metric.missing_inputs.join(' · ')}
              </p>
            )}
            {f.assumptions.length > 0 && (
              <ul>
                {f.assumptions.map((a, i) => (
                  <li key={i}>{a}</li>
                ))}
              </ul>
            )}
            <ExternalOrigin project={project} feature={f} />
            {!f.external_provenance && (
              <EvidenceLinks
                project={project}
                ids={f.evidence_ids}
                label="분석 원문 근거"
              />
            )}
            {(f.geometry ||
              f.overlays.length > 0 ||
              f.entity_ids.length > 0) && (
              <nav className="analysis-links">
                {visible && (
                  <button type="button" onClick={() => focus(f)}>
                    분석 위치 보기
                  </button>
                )}
                {archive && (
                  <a href={archive} target="_blank" rel="noreferrer">
                    실행 당시 장면
                  </a>
                )}
                {labels.map(({ id, name }) =>
                  visible ? (
                    <button
                      type="button"
                      key={id}
                      data-entity-id={id}
                      onClick={() => focus(f, id)}
                    >
                      {name}
                    </button>
                  ) : (
                    <a
                      key={id}
                      data-entity-id={id}
                      target="_blank"
                      rel="noreferrer"
                      href={analysisSceneURL(project, run, f, id) ?? undefined}
                    >
                      {id}
                    </a>
                  ),
                )}
              </nav>
            )}
          </article>
        )
      })}
    </section>
  )
}
