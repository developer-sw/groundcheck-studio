import { useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { api, read } from './api'
import { original, sources, upload } from './sourceApi'
import { roleNames } from './siteModel'
import {
  parseBinding,
  roles,
  sourceField,
  type Binding,
  type Connection,
} from './siteQueries'
import './siteConnection.css'

export function reopenSaved() {
  const url = new URL(location.href)
  for (const key of ['site', 'sitePick']) url.searchParams.delete(key)
  location.assign(url)
}

function priorHint(project: string) {
  // Old clients persisted one set per project, including unapproved previews.
  // Never resolve a revision from it, even on a legacy user's first visit.
  try {
    return parseBinding(localStorage.getItem('groundcheck/site/' + project))
  } catch {
    return undefined
  }
}

type Props = {
  current: Connection
  etag?: string
  suggested?: Binding
  compare: (checked: Connection) => void
  editing: (dirty: boolean) => void
}

function DrawingProof({
  current,
  role,
}: {
  current: Connection
  role: keyof Binding
}) {
  const file = current.drawings?.find((s) => s.role === role)
  const proof = current.checks?.find((c) => c.role === role)
  const download = useMutation({
    mutationFn: async () => {
      const raw = await original(current.project_id, file!.source_version_id)
      const a = document.createElement('a')
      a.href = URL.createObjectURL(new Blob([raw]))
      a.download = file!.name
      a.click()
      window.setTimeout(() => URL.revokeObjectURL(a.href), 30000)
    },
  })
  if (!file || !proof) return null
  return (
    <section
      className="site-role-evidence"
      data-role={role}
      data-check={proof.status}
    >
      <strong>{proof.reason}</strong>
      <div>
        {proof.sheet} ·{' '}
        {[...proof.numbers, ...proof.markers].join(' / ') || '독립 표제 없음'}
      </div>
      <details>
        <summary>
          {file.name} · {file.sha256.slice(0, 12)} · 판본과 원문
        </summary>
        <p>
          원본 ID {file.source_version_id}
          <br />
          SHA-256 {file.sha256}
        </p>
        <p>
          공통 참조 {proof.xref} · 원본 1단위 = {proof.metres_per_unit} m<br />
          모델·도달 정의의 판독 단서 · 수목 속성 {proof.tree_records} · 해치{' '}
          {proof.hatches} · 삽입 {proof.inserts} · 폴리라인 {proof.polylines}{' '}
          (배치 수량과 구분)
        </p>
        <button
          type="button"
          disabled={download.isPending}
          onClick={() => download.mutate()}
        >
          원본 DXF 받기
        </button>
        {download.error && <span role="alert">{download.error.message}</span>}
      </details>
    </section>
  )
}

export function SiteConnectionPanel({
  current,
  suggested,
  etag,
  compare,
  editing,
}: Props) {
  const {
    project_id: project,
    branch_id: branch,
    review_context_id: context,
    scene_revision_id: revision,
  } = current
  const [hint] = useState(() => priorHint(project))
  const [form, set] = useState<Binding>(
    suggested ??
      current.binding ?? { green: '', primary: '', planting: '', facility: '' },
  )
  const [reason, explain] = useState('')
  const [verified, show] = useState<Connection>()
  const [detaching, detach] = useState(false)
  const keys = useRef(new Map<string, string>())
  const files = useQuery({
    queryKey: ['site-files', project],
    queryFn: () => sources({ project_id: project }),
  })
  const changed =
    !current.binding || sourceField(current.binding) !== sourceField(form)
  const shown = verified ?? (!changed ? current : undefined)
  const editable = !!etag && !!branch && !!context
  const complete = roles.every((k) => !!form[k])
  const repeated =
    complete && new Set(Object.values(form)).size !== roles.length
  const canCommit = verified?.status === 'candidate' && !!verified.proof_sha256
  function edit(next: Binding) {
    show(undefined)
    explain('')
    detach(false)
    set(next)
    check.reset()
    editing(true)
  }
  const register = useMutation({
    mutationFn: async ({
      role,
      file,
    }: {
      role: keyof Binding
      file: File
    }) => ({ role, file: await upload(project, file, false, false) }),
    onSuccess: async (result) => {
      await files.refetch()
      edit({ ...form, [result.role]: result.file.source_version_id })
    },
  })
  const check = useMutation({
    mutationFn: async (action: Domain['SiteLinkRequest']['action']) => {
      if (!branch || !context)
        throw new Error('저장된 분기와 검토 판본을 선택하세요.')
      const body: Domain['SiteLinkRequest'] = {
        action,
        branch_id: branch,
        base_review_context_id: context,
        ...(action !== 'disconnect' ? { binding: form } : {}),
        ...(action === 'connect'
          ? { proof_sha256: verified?.proof_sha256 }
          : {}),
        ...(action !== 'check' ? { reason: reason.trim() } : {}),
      }
      const token = JSON.stringify(body)
      if (!keys.current.has(token)) keys.current.set(token, crypto.randomUUID())
      const result = read(
        await api.POST(
          '/projects/{project_id}/scenes/{revision_id}/landscape-binding',
          {
            params: {
              path: { project_id: project, revision_id: revision },
              header: {
                'Idempotency-Key': keys.current.get(token)!,
                'If-Match': etag,
              },
            },
            body,
          },
        ),
      )
      return result
    },
    onSuccess: (result) => {
      if ('receipt_id' in result) {
        // Leave a historical link to the prior context intact. Only the active
        // project route is reopened, without any old site or selection hints.
        reopenSaved()
      } else show(result)
    },
  })
  const busy = register.isPending || check.isPending
  const failure = register.error || check.error || files.error
  return (
    <section
      className="site-bind site-connection"
      aria-label="조경 연결 검토"
      data-testid="connection-panel"
    >
      <header>
        <strong>도면 판본과 역할</strong>
        <span>
          장면 {revision.slice(0, 8)} · 검토{' '}
          {context?.slice(0, 8) ?? '선택 필요'}
        </span>
      </header>
      <p>
        도면명과 본문을 함께 확인합니다. 도면을 바꾸면 장면 형상은 유지하고 새
        검토 판본을 만듭니다.
      </p>
      {current.available_reader && (
        <p data-testid="reader-update">
          저장 판본은 {current.dependencies?.reader}입니다. 새 판독기{' '}
          {current.available_reader}는 맞춤선의 표시점과 제어점을 구분하고 교목
          중심에서 원문과 채택 경계의 판정을 따로 보여줍니다. 같은 도면으로
          ‘도면 역할 확인’ 후 저장 없이 비교할 수 있습니다. 연결하면 새 검토
          판본이 생기며 이전 승인과 발급본은 그대로 유지됩니다.
        </p>
      )}
      {hint &&
        !suggested &&
        (!current.binding ||
          sourceField(hint) !== sourceField(current.binding)) && (
          <button type="button" disabled={busy} onClick={() => edit(hint)}>
            이 브라우저의 이전 선택을 후보로 불러오기
          </button>
        )}
      <fieldset disabled={busy || detaching}>
        {roles.map((k) => (
          <div key={k} className="site-role">
            <strong>{roleNames[k]}</strong>
            <select
              aria-label={roleNames[k] + ' 판본'}
              value={form[k]}
              onChange={(e) => edit({ ...form, [k]: e.target.value })}
            >
              <option value="">자료 선택</option>
              {form[k] &&
                !files.data?.some((f) => f.source_version_id === form[k]) && (
                  <option value={form[k]}>{form[k]} · 조회 확인 필요</option>
                )}
              {files.data
                ?.filter(
                  (f) =>
                    f.kind === 'dxf' && f.data_policy !== 'external_ai_allowed',
                )
                .map((f) => (
                  <option key={f.source_version_id} value={f.source_version_id}>
                    {f.name} · {f.sha256.slice(0, 12)} ·{' '}
                    {f.source_version_id.slice(0, 8)}
                  </option>
                ))}
            </select>
            {editable && (
              <label>
                DXF 등록
                <input
                  type="file"
                  aria-label={roleNames[k] + ' DXF 등록'}
                  accept=".dxf"
                  onChange={(e) => {
                    const file = e.target.files?.[0]
                    if (file) register.mutate({ role: k, file })
                    e.target.value = ''
                  }}
                />
              </label>
            )}
            {shown && <DrawingProof current={shown} role={k} />}
          </div>
        ))}
      </fieldset>
      {shown?.excluded_tree_moves?.length ? (
        <details role="alert">
          <summary>
            과거 이동 {shown.excluded_tree_moves.length}건 제외 · 변경 번호 보기
          </summary>
          <p>
            당시 도면 역할 또는 직전 위치를 확인할 수 없습니다. 원래 기록을
            보존하고, 확인된 마지막 위치부터 다시 검토합니다.
          </p>
          {shown.excluded_tree_moves.map((id) => (
            <div key={id}>{id}</div>
          ))}
        </details>
      ) : null}
      {shown?.dependencies && (
        <details>
          <summary>
            검토 근거 ·{' '}
            {shown.origin === 'export'
              ? '기존 발급본'
              : shown.origin === 'receipt'
                ? '승인 영수증'
                : shown.origin === 'manual'
                  ? '검토자 연결'
                  : '현재 후보'}
            {shown.inherited ? ' · 이전 판본에서 계승' : ''}
          </summary>
          <p>
            보정 {shown.calibration_id} · {shown.dependencies.reader} · 역할
            판독 v{shown.dependencies.role_reader}
            <br />
            매핑 {shown.dependencies.mapping_profiles.join(' · ')} · 반입{' '}
            {shown.dependencies.imports.join(' · ')}
            <br />
            {shown.evidence?.join(' · ')}
            <br />
            검토 지문 {shown.proof_sha256 ?? '확정 전'}
          </p>
        </details>
      )}
      {repeated && (
        <p role="alert">같은 도면을 두 역할에 배정할 수 없습니다.</p>
      )}
      {verified && (
        <p role={canCommit ? 'status' : 'alert'}>{verified.message}</p>
      )}
      <div>
        {!detaching && (
          <button
            type="button"
            data-testid="connection-check"
            disabled={busy || repeated || !complete || !branch || !context}
            onClick={() => {
              show(undefined)
              editing(true)
              check.mutate('check')
            }}
          >
            도면 역할 확인
          </button>
        )}
        {canCommit && !detaching && (
          <button
            type="button"
            disabled={busy}
            onClick={() => compare(verified!)}
          >
            저장 없이 비교
          </button>
        )}
        {editable && current.status === 'linked' && (
          <button
            type="button"
            disabled={busy}
            className="site-secondary"
            onClick={() => {
              editing(true)
              detach(!detaching)
              explain('')
            }}
          >
            {detaching ? '해제 취소' : '연결 해제 검토'}
          </button>
        )}
      </div>
      {editable &&
        (detaching ||
          (verified &&
            (changed ||
              current.status !== 'linked' ||
              !!current.available_reader))) && (
          <div className="site-link-save">
            <label>
              {detaching
                ? '새 판본에서만 조경 연결을 해제합니다.'
                : '선택한 네 원본을 새 검토 판본에 연결합니다.'}
              <input
                aria-label="연결 변경 사유"
                placeholder="검토 사유"
                value={reason}
                maxLength={2000}
                onChange={(e) => explain(e.target.value)}
              />
            </label>
            <button
              type="button"
              data-testid="connection-commit"
              disabled={busy || !reason.trim() || (!detaching && !canCommit)}
              onClick={() => check.mutate(detaching ? 'disconnect' : 'connect')}
            >
              {detaching ? '해제 · 새 판본 저장' : '연결 · 새 판본 저장'}
            </button>
          </div>
        )}
      {!editable && (
        <p>
          읽기 전용입니다. 현재 분기에서 편집 권한으로 연결을 변경할 수
          있습니다.
        </p>
      )}
      {busy && <p role="status">원본 판본과 역할을 확인하고 있습니다…</p>}
      {failure && (
        <p role="alert">
          {failure.message}{' '}
          <button type="button" onClick={() => location.reload()}>
            최신 판본 다시 열기
          </button>
        </p>
      )}
    </section>
  )
}
