import { useMemo } from 'react'
import type { Domain } from '@groundcheck/contracts'

export function SpecialistDocument({
  bytes,
  pointer,
}: {
  bytes: Uint8Array
  pointer: string | null
}) {
  const report = useMemo(() => {
    try {
      const raw = JSON.parse(
        new TextDecoder('utf-8', { fatal: true }).decode(bytes),
      )
      return raw?.schema_version === 'groundcheck.specialist.v1' &&
        Array.isArray(raw.features)
        ? (raw as Domain['SpecialistReport'])
        : null
    } catch {
      return null
    }
  }, [bytes])
  if (!report)
    return (
      <p role="alert">
        전문 결과 원본에서 groundcheck.specialist.v1 문서를 읽을 수 없습니다.
      </p>
    )
  const index =
    pointer && /^\/features\/(0|[1-9]\d*)$/.test(pointer)
      ? Number(pointer.split('/')[2])
      : -1
  const record = report.features[index]
  return (
    <section className="source-card" data-testid="specialist-source">
      <h3>전문 결과 원본</h3>
      <p>
        {report.provider} · {report.method} · {report.reported_at}
      </p>
      <dl>
        <dt>분석 종류</dt>
        <dd>{report.analyzer_key}</dd>
        <dt>장면 / 좌표계</dt>
        <dd>
          {report.scene_revision_id} / {report.frame_version_id}
        </dd>
      </dl>
      {pointer ? (
        <>
          {record ? (
            <article
              className="environment-origin"
              data-testid="specialist-record"
              data-record={pointer}
            >
              <h4>
                {record.label} · {pointer}
              </h4>
              <p>
                {record.value} {record.unit} · {record.observed_at}
              </p>
              <pre>{JSON.stringify(record, null, 2)}</pre>
            </article>
          ) : (
            <p role="alert">이 원본에는 지정된 레코드가 없습니다.</p>
          )}
        </>
      ) : (
        <p>전문 결과 {report.features.length}개</p>
      )}
      <details>
        <summary>원본 전체 레코드</summary>
        <pre>{JSON.stringify(report, null, 2)}</pre>
      </details>
    </section>
  )
}
