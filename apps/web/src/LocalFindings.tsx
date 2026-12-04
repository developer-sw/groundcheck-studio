import type { Domain } from '@groundcheck/contracts'

export function LocalFindings({
  preview,
  saved = false,
}: {
  preview: Domain['ChangePreview']
  saved?: boolean
}) {
  const findings = preview.local_findings ?? []
  if (!findings.length) return null
  return (
    <section
      className="local-findings"
      data-testid="local-findings"
      data-preview-id={preview.preview_id}
      data-context-id={preview.candidate_review_context_id}
    >
      <h4>{saved ? '저장한 폭 검사' : '후보 폭 검사'}</h4>
      {findings.map((f) => (
        <p
          key={f.finding_id}
          data-evaluator-key={f.evaluator_key}
          data-outcome={f.outcome}
          data-entity-ids={f.entity_ids.join(',')}
        >
          <strong>
            {
              {
                pass: '충족',
                fail: '위반',
                unknown: '확인 필요',
                not_applicable: '해당 없음',
              }[f.outcome]
            }
          </strong>{' '}
          · {f.message}
          {f.measured_value != null && (
            <span>
              {' '}
              · 계산값 {f.measured_value} {f.unit}
            </span>
          )}
          {f.threshold_value != null && (
            <span>
              {' '}
              · 기준 {f.threshold_value} {f.unit}
            </span>
          )}
          {f.missing_inputs.length > 0 && (
            <span> · 필요한 자료 {f.missing_inputs.join(', ')}</span>
          )}
        </p>
      ))}
    </section>
  )
}
