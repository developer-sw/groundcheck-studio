import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type {
  PDFDocumentLoadingTask,
  PDFDocumentProxy,
  PDFPageProxy,
} from 'pdfjs-dist'
import workerURL from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import './document-source.css'

type Props = {
  bytes: Uint8Array
  kind: 'pdf' | 'image'
  page: number
  bbox?: number[]
  pageWidth?: number
  pageHeight?: number
  onPick?: (point: [number, number], page: number) => void
  onPageChange?: (page: number) => void
}
type File =
  | { kind: 'pdf'; pdf: PDFDocumentProxy }
  | { kind: 'image'; image: HTMLImageElement }
type Sheet = {
  pdf?: PDFPageProxy
  image?: HTMLImageElement
  width: number
  height: number
}

function useFile(bytes: Uint8Array, kind: Props['kind']) {
  const [state, setState] = useState<{
    bytes: Uint8Array
    file?: File
    error?: string
  }>()
  useEffect(() => {
    let active = true,
      task: PDFDocumentLoadingTask | undefined,
      objectURL: string | undefined
    async function open(): Promise<File> {
      if (kind === 'pdf') {
        const { getDocument, GlobalWorkerOptions } = await import('pdfjs-dist')
        if (!active) throw Error('closed')
        GlobalWorkerOptions.workerSrc = workerURL
        // PDF.js takes ownership of this buffer in its worker. Preserve the
        // caller's original bytes for re-selection and other views.
        task = getDocument({
          data: bytes.slice(),
          stopAtErrors: true,
          cMapUrl: '/pdf-assets/cmaps/',
          cMapPacked: true,
          standardFontDataUrl: '/pdf-assets/standard_fonts/',
          wasmUrl: '/pdf-assets/wasm/',
          iccUrl: '/pdf-assets/iccs/',
        })
        return { kind, pdf: await task.promise }
      }
      const image = new Image()
      objectURL = URL.createObjectURL(new Blob([new Uint8Array(bytes)]))
      image.src = objectURL
      await image.decode()
      return { kind, image }
    }
    open()
      .then((file) => {
        if (active) setState({ bytes, file })
      })
      .catch(() => {
        if (active)
          setState({
            bytes,
            error: '원본을 열 수 없습니다. 파일 형식과 암호 설정을 확인하세요.',
          })
      })
    return () => {
      active = false
      if (task) void task.destroy()
      if (objectURL) URL.revokeObjectURL(objectURL)
    }
  }, [bytes, kind])
  return state?.bytes === bytes ? state : undefined
}

function Paper({
  sheet,
  width,
  height,
}: {
  sheet: Sheet
  width: number
  height: number
}) {
  const host = useRef<HTMLDivElement>(null)
  const [error, setError] = useState(false)
  useLayoutEffect(() => {
    const slot = host.current!
    const canvas = document.createElement('canvas')
    // Cap the backing store even for very wide source sheets. CSS transforms
    // and hit testing continue to use the original page aspect ratio.
    const density = Math.min(
      window.devicePixelRatio || 1,
      2,
      Math.sqrt(6_000_000 / (width * height)),
      8192 / Math.max(width, height),
    )
    canvas.width = Math.max(1, Math.round(width * density))
    canvas.height = Math.max(1, Math.round(height * density))
    slot.replaceChildren(canvas)
    slot.dataset.ready = 'false'
    setError(false)
    if (sheet.image) {
      const ctx = canvas.getContext('2d')
      if (ctx) {
        ctx.drawImage(sheet.image, 0, 0, canvas.width, canvas.height)
        slot.dataset.ready = 'true'
      } else setError(true)
      return
    }
    if (!sheet.pdf) return
    let active = true
    const task = sheet.pdf.render({
      canvas,
      viewport: sheet.pdf.getViewport({ scale: canvas.width / sheet.width }),
    })
    task.promise.then(
      () => {
        if (active) slot.dataset.ready = 'true'
      },
      () => {
        if (active) setError(true)
      },
    )
    return () => {
      active = false
      task.cancel()
    }
  }, [sheet, width, height])
  return (
    <>
      <div className="document-paper" ref={host} />
      {error && <p role="alert">이 페이지를 렌더링할 수 없습니다.</p>}
    </>
  )
}

export function DocumentSource({
  bytes,
  kind,
  page,
  bbox,
  pageWidth,
  pageHeight,
  onPick,
  onPageChange,
}: Props) {
  const loaded = useFile(bytes, kind),
    file = loaded?.file
  const [number, setNumber] = useState(page),
    [turn, setTurn] = useState(0),
    [zoom, setZoom] = useState(1)
  const [result, setResult] = useState<{
    file: File
    number: number
    sheet?: Sheet
    error?: string
  }>()
  const viewport = useRef<HTMLDivElement>(null)
  const highlight = useRef<SVGRectElement>(null)
  const [available, setAvailable] = useState(1)
  const selection = bbox?.join(',')
  useEffect(() => {
    setNumber(page)
  }, [page, selection, bytes])
  useEffect(() => {
    onPageChange?.(number)
  }, [number, onPageChange])
  useEffect(() => {
    if (!file) return
    let active = true
    async function read(source: File): Promise<Sheet> {
      if (source.kind === 'image')
        return {
          image: source.image,
          width: source.image.naturalWidth,
          height: source.image.naturalHeight,
        }
      const pdf = await source.pdf.getPage(number)
      const intrinsic = pdf.getViewport({ scale: 1 })
      return { pdf, width: intrinsic.width, height: intrinsic.height }
    }
    read(file)
      .then((sheet) => {
        if (active) setResult({ file, number, sheet })
      })
      .catch(() => {
        if (active)
          setResult({
            file,
            number,
            error: '선택한 원본 페이지를 열 수 없습니다.',
          })
      })
    return () => {
      active = false
    }
  }, [file, number])
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) =>
      setAvailable(Math.max(1, entry.contentRect.width - 2)),
    )
    if (viewport.current) observer.observe(viewport.current)
    return () => observer.disconnect()
  }, [])
  const current =
    result?.file === file && result?.number === number ? result : undefined
  const sheet = current?.sheet
  const pages = file?.kind === 'pdf' ? file.pdf.numPages : 1
  const quarter = turn % 2 === 1
  const scale = sheet
    ? Math.min(1.5, available / (quarter ? sheet.height : sheet.width)) * zoom
    : 1
  const width = (sheet?.width ?? 1) * scale,
    height = (sheet?.height ?? 1) * scale
  const transform = [
    'none',
    `translateX(${height}px) rotate(90deg)`,
    `translate(${width}px,${height}px) rotate(180deg)`,
    `translateY(${width}px) rotate(270deg)`,
  ][turn]
  const samePage = number === page
  const sourceWidth = samePage ? (pageWidth ?? sheet?.width) : sheet?.width
  const sourceHeight = samePage ? (pageHeight ?? sheet?.height) : sheet?.height
  const box =
    samePage &&
    bbox?.length === 4 &&
    bbox.every(Number.isFinite) &&
    bbox[2] > bbox[0] &&
    bbox[3] > bbox[1]
      ? bbox
      : undefined
  useLayoutEffect(() => {
    if (!viewport.current || !highlight.current) return
    const el = viewport.current,
      windowBox = el.getBoundingClientRect(),
      target = highlight.current.getBoundingClientRect()
    function offset(start: number, length: number, limit: number) {
      if (start >= 0 && start + length <= limit) return 0
      return start - Math.max(0, (limit - length) / 2)
    }
    el.scrollBy(
      offset(target.left - windowBox.left, target.width, el.clientWidth),
      offset(target.top - windowBox.top, target.height, el.clientHeight),
    )
  }, [sheet, selection, number, page, width, height, turn])
  const error = loaded?.error ?? current?.error
  return (
    <section className="source-document" aria-label="원문 뷰어">
      <header>
        <div className="document-paging">
          <button
            aria-label="이전 원문 페이지"
            disabled={number <= 1}
            onClick={() => setNumber((n) => n - 1)}
          >
            ‹
          </button>
          <span>
            {number} / {pages}쪽
          </span>
          <button
            aria-label="다음 원문 페이지"
            disabled={number >= pages}
            onClick={() => setNumber((n) => n + 1)}
          >
            ›
          </button>
        </div>
        <div>
          <button
            aria-label="원문 축소"
            disabled={zoom <= 0.5}
            onClick={() => setZoom((z) => Math.max(0.5, z / 1.25))}
          >
            −
          </button>
          <button
            aria-label="원문 맞춤"
            onClick={() => {
              setZoom(1)
              setTurn(0)
            }}
          >
            {Math.round(zoom * 100)}%
          </button>
          <button
            aria-label="원문 확대"
            disabled={zoom >= 4}
            onClick={() => setZoom((z) => Math.min(4, z * 1.25))}
          >
            +
          </button>
          <button
            aria-label="원문 시계방향 회전"
            onClick={() => setTurn((r) => (r + 1) % 4)}
          >
            회전 {turn * 90}°
          </button>
        </div>
      </header>
      <div ref={viewport} className="document-window">
        {error ? (
          <p role="alert">{error}</p>
        ) : sheet && sourceWidth && sourceHeight ? (
          <div
            className="document-scroll-area"
            style={{
              width: quarter ? height : width,
              height: quarter ? width : height,
            }}
          >
            <div
              className="document-sheet"
              style={{ width, height, transform }}
              data-page={number}
              data-turn={turn}
            >
              <Paper sheet={sheet} width={width} height={height} />
              <svg
                data-testid="source-overlay"
                aria-label="원본 좌표와 인용 영역"
                viewBox={`0 0 ${sourceWidth} ${sourceHeight}`}
                preserveAspectRatio="none"
                style={{ cursor: onPick ? 'crosshair' : 'default' }}
                onClick={(event) => {
                  const matrix = event.currentTarget.getScreenCTM()
                  if (!onPick || !matrix) return
                  const p = new DOMPoint(
                    event.clientX,
                    event.clientY,
                  ).matrixTransform(matrix.inverse())
                  onPick(
                    [
                      Math.max(0, Math.min(sourceWidth, p.x)),
                      Math.max(0, Math.min(sourceHeight, p.y)),
                    ],
                    number,
                  )
                }}
              >
                {box && (
                  <rect
                    ref={highlight}
                    data-testid="source-highlight"
                    x={box[0]}
                    y={box[1]}
                    width={box[2] - box[0]}
                    height={box[3] - box[1]}
                    fill="rgba(250,193,42,.22)"
                    stroke="#a86005"
                    strokeWidth="2"
                    vectorEffect="non-scaling-stroke"
                  />
                )}
              </svg>
            </div>
          </div>
        ) : (
          <p role="status">원본을 불러오는 중입니다.</p>
        )}
      </div>
    </section>
  )
}
export default DocumentSource
