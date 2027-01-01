import { useEffect, useRef, useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { api, read } from './api'
import { studioFetch } from './auth'
import { checkIssued, expectedBytes } from './issuedDetail'
import { readScene, releaseScene, mount } from './issuedScene'
import './issued-view.css'

type Receipt = Domain['Artifact']
async function fetchIssued(a: Receipt, signal: AbortSignal) {
  const size = expectedBytes(a)
  const path = { project_id: a.project_id, artifact_id: a.artifact_id }
  const link = read(
    await api.GET('/projects/{project_id}/artifacts/{artifact_id}/download', {
      params: { path },
      signal,
    }),
  )
  const r = await studioFetch(link.download_url, { signal })
  if (!r.ok || !r.body)
    throw Error(
      '발급 파일을 불러오지 못했습니다. 접근 권한과 판본을 확인하세요.',
    )
  const body = new Uint8Array(size)
  const stream = r.body.getReader()
  let n = 0
  try {
    while (true) {
      const { value, done } = await stream.read()
      if (done) break
      if (n + value.length > size) throw Error('발급 크기를 초과했습니다.')
      body.set(value, n)
      n += value.length
    }
  } finally {
    await stream.cancel().catch(() => {})
  }
  if (n !== size) throw Error('발급 파일을 끝까지 받지 못했습니다.')
  await checkIssued(body.buffer, a)
  signal.throwIfAborted()
  return readScene(body.buffer)
}

export default function IssuedView({
  receipt,
  close,
}: {
  receipt: Receipt
  close: () => void
}) {
  const panel = useRef<HTMLDialogElement>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [view, setView] = useState<ReturnType<typeof mount>>()
  const [error, fail] = useState('')
  const [id, select] = useState('')
  const [only, isolate] = useState(false)
  const [bias, adjust] = useState(true)
  useEffect(() => {
    const d = panel.current!,
      controller = new AbortController()
    d.showModal()
    let dispose: (() => void) | undefined
    fetchIssued(receipt, controller.signal)
      .then((scene) => {
        if (controller.signal.aborted) {
          releaseScene(scene)
          return
        }
        dispose = () => releaseScene(scene)
        const model = mount(canvas.current!, scene)
        dispose = () => {
          model.dispose()
          releaseScene(scene)
        }
        setView(model)
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(e.message)
      })
    return () => {
      controller.abort()
      dispose?.()
      d.close()
    }
  }, [receipt])
  useEffect(() => {
    view?.layers(bias, only, id)
  }, [view, only, bias, id])
  const plans = !!view?.targets.length
  return (
    <dialog
      className="issued-view"
      ref={panel}
      onCancel={close}
      aria-label="상세 GLB 발급본 확인"
    >
      <header>
        <strong>상세 GLB 발급본 확인</strong>
        <span>
          저장 장면 {receipt.scene_revision_id?.slice(0, 8)} · 읽기 전용
        </span>
        <button type="button" onClick={close}>
          닫기
        </button>
      </header>
      {!view &&
        (error ? (
          <p role="alert">{error}</p>
        ) : (
          <p role="status">파일 지문과 판본을 대조하고 있습니다…</p>
        ))}
      {view && (
        <div>
          {plans && (
            <select
              aria-label="발급 도면에서 찾기"
              value={id}
              onChange={(e) => {
                select(e.target.value)
                view.fit(e.target.value, false)
              }}
            >
              <option value="">전체 단지</option>
              {view.targets.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.label}
                </option>
              ))}
            </select>
          )}
          <button type="button" onClick={() => view.fit(id, false)}>
            사선 맞춤
          </button>
          <button type="button" onClick={() => view.fit(id, true)}>
            위에서 보기
          </button>
          {plans && (
            <label>
              <input
                type="checkbox"
                checked={only}
                onChange={(e) => isolate(e.target.checked)}
              />
              지면과 시설 원선만
            </label>
          )}
          <label>
            <input
              type="checkbox"
              checked={bias}
              onChange={(e) => adjust(e.target.checked)}
            />
            지면과 겹친 선 보호
          </label>
        </div>
      )}
      <canvas ref={canvas} aria-label="발급된 GLB 입체 보기" />
      {view && (
        <footer>
          <span>끌어 회전 · 우클릭 이동 · 휠 확대</span>
          <span>
            {bias
              ? '표시 깊이만 보정합니다. 파일 좌표는 유지됩니다.'
              : '원래 깊이로 표시하면 같은 면의 선이 끊겨 보일 수 있습니다.'}
          </span>
          <span title={receipt.sha256}>
            SHA-256 일치 · {receipt.sha256.slice(0, 12)}
          </span>
        </footer>
      )}
      <small>
        {only &&
          '포장·수경을 선택하면 발급 면의 외곽과 구멍을 강조하고 주변 지면은 유지합니다. 시설끼리 공유하는 원선은 시설 밖으로 이어지는 부분도 보입니다. '}
        지면은 상대 기준입니다. 원선에서 높이를 추론하지 않으며 식재·외관 등
        입체 표현에는 표시 가정이 포함됩니다.
      </small>
    </dialog>
  )
}
