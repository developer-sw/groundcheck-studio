import { useLayoutEffect, useRef, useState } from 'react'
import { signed } from './inspectionApi'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { evidence } from './api'
import {
  anchor as cellAnchor,
  candidates,
  exactCandidate,
  original,
  report,
} from './sourceApi'
import { DrawingSource } from './DrawingSource'
import { DocumentSource } from './DocumentSource'

export type Reading = Domain['InspectionValue']
type Link = { label: string; value: Reading }

async function locate(project: string, v: Reading) {
  const { anchor, source } = await evidence(project, v.evidence_id!)
  if (
    source.source_version_id !== v.source_version_id ||
    source.sha256 !== v.source_sha256 ||
    anchor.locator !== v.locator ||
    anchor.quote !== v.quote ||
    !anchor.import_result_id ||
    !anchor.candidate_id
  )
    throw Error('원문 판본과 검사 시점의 인용이 다릅니다.')
  const id = anchor.import_result_id
  if (source.kind === 'pdf') {
    const [candidate, bytes] = await Promise.all([
      exactCandidate(project, id, anchor.candidate_id),
      original(project, v.source_version_id),
    ])
    const attrs = candidate?.feature?.attributes
    if (
      !attrs ||
      !Array.isArray(attrs.bbox) ||
      !attrs.bbox.every((n) => typeof n === 'number')
    )
      throw Error('원문 영역을 확인할 수 없습니다.')
    return {
      kind: source.kind,
      bytes,
      box: attrs.bbox as number[],
      w: Number(attrs.page_width),
      h: Number(attrs.page_height),
    }
  }
  const all = await candidates(project, id)
  const item = all.find((c) => c.candidate_id === anchor.candidate_id)
  if (!item?.feature || item.feature.evidence_id !== anchor.evidence_id)
    throw Error('해당 원문 요소를 찾을 수 없습니다.')
  if (source.kind === 'dxf')
    return {
      kind: source.kind,
      all,
      selected: item.candidate_id,
      unit: (await report(project, id)).source_unit,
    }
  if (source.kind !== 'csv') throw Error('지원되지 않는 자료입니다.')
  const row = item.feature.attributes.row
  const cells = all
    .filter(
      (c) =>
        c.feature?.attributes.row === row &&
        c.feature?.attributes.column != null,
    )
    .sort(
      (a, b) =>
        Number(a.feature?.attributes.column) -
        Number(b.feature?.attributes.column),
    )
  const headers = item.feature.attributes.headers as string[]
  const quotes = await Promise.all(
    cells.map((c) => cellAnchor(project, c.feature!.evidence_id)),
  )
  return { kind: source.kind, cells, headers, quotes }
}
function Original({
  project,
  link: { label, value: v },
}: {
  project: string
  link: Link
}) {
  const result = useQuery({
    queryKey: [
      'inspection-original',
      project,
      v.source_version_id,
      v.source_sha256,
      v.evidence_id,
    ],
    queryFn: () => locate(project, v),
    retry: false,
  })
  const data = result.data
  return (
    <article
      data-testid="inspection-original"
      data-source-version-id={v.source_version_id}
      data-evidence-id={v.evidence_id}
    >
      <h3>
        {label} · {v.name}
      </h3>
      <div className="ins-file">
        {v.page ? v.page + '쪽 · ' : ''}
        {v.locator} {v.row_key} {v.column}
      </div>
      <blockquote>
        {v.quote || '빈 셀'}
        {v.mm !== null && (
          <small>
            {v.raw}
            {v.unit} ·{' '}
            {v.delta_mm === null
              ? '검토 기준'
              : '승인 대비 ' + signed(v.delta_mm)}
          </small>
        )}
      </blockquote>
      <details>
        <summary>원본 판본 {v.source_version_id.slice(0, 8)}</summary>
        <code>
          {v.source_version_id}
          <br />
          SHA-256 {v.source_sha256}
        </code>
      </details>
      {result.isError ? (
        <p role="alert">
          {result.error.message}{' '}
          <button onClick={() => result.refetch()}>다시 열기</button>
        </p>
      ) : !data ? (
        <p role="status">원문 위치를 확인하고 있습니다…</p>
      ) : data.kind === 'pdf' ? (
        <DocumentSource
          bytes={data.bytes}
          kind="pdf"
          page={v.page || 1}
          bbox={data.box}
          pageWidth={data.w}
          pageHeight={data.h}
        />
      ) : data.kind === 'dxf' ? (
        <DrawingSource
          candidates={data.all}
          selected={data.selected}
          onSelect={() => {}}
          kind="dxf"
          projectId={project}
          sourceId={v.source_version_id}
          sourceUnit={data.unit}
          focusEvidence
          pinnedQuote={v.quote || v.locator || undefined}
        />
      ) : (
        <table aria-label="검사한 원문 행">
          <thead>
            <tr>
              <th>열</th>
              <th>원문 값</th>
            </tr>
          </thead>
          <tbody>
            {data.cells.map((c, i) => (
              <tr
                key={c.candidate_id}
                data-hit={c.feature?.evidence_id === v.evidence_id}
              >
                <th>{data.headers[i]}</th>
                <td>{data.quotes[i]?.quote || '빈 셀'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </article>
  )
}
export function InspectionOriginal({
  project,
  links,
  close,
}: {
  project: string
  links: Link[]
  close: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [index, set] = useState(0)
  useLayoutEffect(() => {
    const el = ref.current!
    el.showModal()
    return () => el.close()
  }, [])
  return (
    <dialog
      className="ins-source ins"
      ref={ref}
      onCancel={(event) => {
        event.stopPropagation()
        event.preventDefault()
        close()
      }}
      aria-label="검사 근거 대조"
    >
      <header>
        <h2>{links.length > 1 ? '원문 나란히 보기' : '원문 위치'}</h2>
        <button data-testid="inspection-close-source" autoFocus onClick={close}>
          검사로 돌아가기
        </button>
      </header>
      {links.length > 1 && (
        <nav>
          {links.map(({ label }, i) => (
            <button
              aria-pressed={i === index}
              onClick={() => set(i)}
              key={label}
            >
              {label}
            </button>
          ))}
        </nav>
      )}
      <div className="ins-originals">
        {links.map((link, i) => (
          <div key={link.value.evidence_id} data-active={i === index}>
            <Original project={project} link={link} />
          </div>
        ))}
      </div>
    </dialog>
  )
}
