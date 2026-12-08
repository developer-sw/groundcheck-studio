import { useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { api, read, uniqueHeader, type Studio } from './api'
import { sceneURL } from './SceneArchive'

export function MergeReview({
  project,
  studio,
  branches,
  history,
}: {
  project: string
  studio: Studio
  branches: Domain['Branch'][]
  history: { context_id: string; scene_revision_id: string }[]
}) {
  const [source, from] = useState(''),
    [base, pin] = useState(studio.context.review_context_id),
    [comparison, show] = useState<Domain['MergePreview'] | null>(null),
    [picked, pick] = useState<string[]>([]),
    [resolve, choose] = useState<Record<string, 'current' | 'candidate'>>({}),
    [message, set] = useState(''),
    [busy, lock] = useState(false)
  const target = studio.branch.branch_id
  async function compare(prepare: boolean) {
    lock(true)
    set('')
    try {
      const r = read(
        await api.POST('/projects/{project_id}/merge-previews', {
          params: {
            path: { project_id: project },
            header: { ...uniqueHeader(), 'If-Match': studio.etag },
          },
          body: {
            base_review_context_id: base,
            source_branch_id: source,
            target_branch_id: target,
            ...(prepare && comparison
              ? {
                  source_version: comparison.source_version,
                  target_version: comparison.target_version,
                  selected_entity_ids: picked,
                  resolutions: resolve,
                }
              : {}),
          },
        }),
      )
      show(r)
      if (!prepare) {
        choose({})
        pick(
          (r.entity_changes || [])
            .filter((d) => !d.changes.includes('target_only'))
            .map((d) => d.entity_id),
        )
      }
    } catch (e) {
      show(null)
      set((e as Error).message)
    } finally {
      lock(false)
    }
  }
  async function apply() {
    const p = comparison?.preview
    if (!p || !comparison?.change_set_id) return
    lock(true)
    try {
      const r = read(
        await api.POST(
          '/projects/{project_id}/branches/{branch_id}/change-sets/{change_set_id}/apply',
          {
            params: {
              path: {
                project_id: project,
                branch_id: target,
                change_set_id: comparison.change_set_id,
              },
              header: { ...uniqueHeader(), 'If-Match': studio.etag },
            },
            body: {
              base_review_context_id: p.base_review_context_id,
              preview_id: p.preview_id,
              payload_sha256: p.payload_sha256,
              candidate_sha256: p.candidate_sha256,
              acknowledged_finding_ids: [],
            },
          },
        ),
      )
      set('통합 Apply 영수증 ' + r.receipt_id)
      show(null)
    } catch (e) {
      set((e as Error).message)
    } finally {
      lock(false)
    }
  }
  return (
    <details>
      <summary>분기 비교와 통합</summary>
      <fieldset disabled={busy}>
        <label>
          후보 분기{' '}
          <select
            value={source}
            onChange={(e) => {
              from(e.target.value)
              show(null)
            }}
          >
            <option value="">선택</option>
            {branches
              .filter((b) => b.branch_id !== target)
              .map((b) => (
                <option value={b.branch_id} key={b.branch_id}>
                  {b.name}
                </option>
              ))}
          </select>
        </label>
        <label>
          공통 기준 판본{' '}
          <select
            value={base}
            onChange={(e) => {
              pin(e.target.value)
              show(null)
            }}
          >
            {history.map((h) => (
              <option key={h.context_id}>{h.context_id}</option>
            ))}
          </select>
        </label>
        <button disabled={!source} onClick={() => compare(false)}>
          분기 비교
        </button>
        {comparison && (
          <>
            {comparison.warnings.map((w) => (
              <p key={w}>{w}</p>
            ))}
            {comparison.criteria_changes?.map((v) => (
              <p key={v.key}>
                {v.key} · {v.base} → {v.current} / {v.candidate}
              </p>
            ))}
            {comparison.entity_changes?.map((d) => (
              <details key={d.entity_id}>
                <summary>
                  {d.entity_id} · {d.conflict ? '상충' : d.changes.join(', ')}
                </summary>
                <pre>
                  {JSON.stringify(
                    { 기준: d.base, 현재: d.current, 후보: d.candidate },
                    null,
                    2,
                  )}
                </pre>
                <label>
                  <input
                    type="checkbox"
                    disabled={!!comparison.preview}
                    checked={picked.includes(d.entity_id)}
                    onChange={(e) =>
                      pick(
                        e.target.checked
                          ? [...picked, d.entity_id]
                          : picked.filter((v) => v !== d.entity_id),
                      )
                    }
                  />
                  통합에 포함
                </label>
                {d.conflict && (
                  <select
                    disabled={!!comparison.preview}
                    value={resolve[d.entity_id] || ''}
                    onChange={(e) =>
                      choose({
                        ...resolve,
                        [d.entity_id]: e.target.value as
                          | 'current'
                          | 'candidate',
                      })
                    }
                  >
                    <option value="">해결 선택</option>
                    <option value="current">현재 유지</option>
                    <option value="candidate">후보 채택</option>
                  </select>
                )}
              </details>
            ))}
            {comparison.review_differences?.map((d) => (
              <details key={d.group + '/' + d.item}>
                <summary>
                  {d.group} · {d.item}
                </summary>
                <p>현재 {d.current.join('\n') || '자료 없음'}</p>
                <p>후보 {d.candidate.join('\n') || '자료 없음'}</p>
              </details>
            ))}
            {!comparison.preview && (
              <button onClick={() => compare(true)}>
                선택한 변경 미리보기
              </button>
            )}
            {comparison.preview && (
              <>
                <a
                  href={sceneURL(
                    project,
                    comparison.preview.candidate_scene_revision_id,
                    undefined,
                    undefined,
                    comparison.preview.candidate_review_context_id,
                  )}
                >
                  통합 후보 장면
                </a>
                <button
                  disabled={!!comparison.preview.blocking_errors.length}
                  onClick={apply}
                >
                  통합 승인 및 저장
                </button>
              </>
            )}
          </>
        )}
      </fieldset>
      {message && <p role="status">{message}</p>}
    </details>
  )
}
