import type { Domain } from '@groundcheck/contracts'

// Slope-scale the depth bias for oblique drawings. This only affects
// rasterization. Never offset source coordinates, the pick plane or the GLB.
export const groundDepth = {
  polygonOffset: true,
  polygonOffsetFactor: 1.25,
  polygonOffsetUnits: 4,
} as const

type Receipt = Pick<
  Domain['Artifact'],
  | 'format'
  | 'byte_length'
  | 'sha256'
  | 'review_context_id'
  | 'scene_revision_id'
  | 'input_manifest'
>

export function expectedBytes(receipt: Receipt) {
  const bytes = receipt.byte_length
  if (
    receipt.format !== 'glb' ||
    !bytes ||
    bytes < 20 ||
    bytes > 64 * 1024 * 1024 ||
    !Number.isInteger(bytes)
  )
    throw Error('파일 형식 또는 발급 크기를 확인하세요.')
  return bytes
}

export async function checkIssued(bytes: ArrayBuffer, receipt: Receipt) {
  if (expectedBytes(receipt) !== bytes.byteLength)
    throw Error('발급 기록과 내려받은 크기가 다릅니다.')
  const sha = Array.from(
    new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
    (b) => b.toString(16).padStart(2, '0'),
  ).join('')
  if (sha !== receipt.sha256) throw Error('발급 기록과 파일 지문이 다릅니다.')
  const header = new DataView(bytes, 0, 20)
  const n = header.getUint32(12, true)
  if (
    header.getUint32(0, true) !== 0x46546c67 ||
    header.getUint32(4, true) !== 2 ||
    header.getUint32(8, true) !== bytes.byteLength ||
    header.getUint32(16, true) !== 0x4e4f534a ||
    n > 32 * 1024 * 1024 ||
    20 + n > bytes.byteLength
  )
    throw Error('상세 GLB 머리글을 확인하세요.')
  const desc = JSON.parse(
    new TextDecoder().decode(new Uint8Array(bytes, 20, n)),
  )
  const revision = desc.scenes?.[desc.scene ?? 0]?.extras
  const expected = receipt.input_manifest?.detail_glb as
    | { input_sha256?: string }
    | undefined
  if (
    !receipt.scene_revision_id ||
    !expected?.input_sha256 ||
    revision?.scene_revision_id !== receipt.scene_revision_id ||
    revision.review_context_id !== receipt.review_context_id ||
    revision.detail_manifest?.input_sha256 !== expected.input_sha256
  )
    throw Error('검토 기준·장면 또는 입력 지문이 발급 기록과 다릅니다.')
  if (
    desc.buffers?.length !== 1 ||
    desc.buffers[0].uri !== undefined ||
    desc.images?.some(
      (i: { uri?: string; bufferView?: number }) =>
        i.uri !== undefined || !Number.isInteger(i.bufferView),
    )
  )
    throw Error('외부 자료가 없는 단일 파일만 여기에서 열 수 있습니다.')
}
