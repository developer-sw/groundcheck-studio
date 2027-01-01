import { useMemo } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { Shape } from 'react-konva'
import { Color, DoubleSide } from 'three'
import { limits, type Item, type Landscape } from './siteModel'
import type { XY } from './model'

type Face = Domain['SurfaceFace']
const paving = ['#d3b68d', '#ebd8ba']
const water = ['#338798', '#86d4c3']

function tint(f: Face, raw: boolean) {
  return raw ? ['#eff5f2', '#fbfaf5'] : f.kind === 'water' ? water : paving
}
const outline = (f: Face) => (f.kind === 'water' ? '#1e5c65' : '#846748')
function lines(f: Face, solo: boolean) {
  return f.outlines.filter((q) => solo || !q.shared).map((q) => q.points)
}

type Props = { items: Item[]; state: Pick<Landscape, 'active' | 'display'> }

// One vector fill per CAD region. Konva's transparent hit shape below
// uses the same loops. Neither a hole nor a decorative dash is a target.
export function SurfacePlan({
  items,
  state,
  scale,
}: Props & { scale: number }) {
  const { raw, layer } = state.display
  return (
    <>
      {items.map((item) => {
        const f = item.surface
        if (!f) return null
        const selected = item === state.active
        return (
          <Shape
            key={item.id}
            name="surface-plan"
            id={'surface/' + item.id}
            listening={false}
            perfectDrawEnabled={false}
            sceneFunc={(c) => {
              const path = (p: XY[]) => {
                c.moveTo(p[0][0], -p[0][1])
                for (let i = 1; i < p.length; i++) c.lineTo(p[i][0], -p[i][1])
              }
              const { cx, cy, width: w, height: h } = limits(f.polygons.flat(2))
              const brush = c.createLinearGradient(
                cx - w / 2,
                -cy + h / 2,
                cx + w / 2,
                -cy - h / 2,
              )
              const [low, high] = tint(f, raw)
              brush.addColorStop(0, low)
              brush.addColorStop(1, high)
              c.save()
              c.beginPath()
              for (const ring of f.polygons.flat()) {
                path(ring)
                c.closePath()
              }
              c.fillStyle = selected ? '#ffe0a8' : brush
              c.fill('evenodd')
              c.save()
              c.clip('evenodd')
              c.beginPath()
              for (const s of f.strokes) path(s)
              c.strokeStyle = raw ? '#60746e' : '#9675559e'
              c.lineWidth = Math.max(0.018, 0.7 / scale)
              c.stroke()
              c.restore()
              c.beginPath()
              for (const s of lines(f, !!layer)) path(s)
              c.strokeStyle = outline(f)
              c.lineJoin = 'round'
              c.lineWidth = Math.max(0.034, 1.2 / scale)
              c.stroke()
              c.restore()
            }}
          />
        )
      })}
      <SymbolPlan items={items} scale={scale} raw={raw} />
    </>
  )
}

function prepare(f: Face, origin: XY, raw: boolean, solo: boolean) {
  const [ox, oy] = f.grid.origin
  const local = ([x, y]: XY) => [x - ox, 0, oy - y]
  const positions: number[] = [],
    colors: number[] = []
  const [a, b] = tint(f, raw).map((u) => new Color(u))
  const { cx, cy, width: w, height: h } = limits(f.polygons.flat(2))
  // Use exactly the constrained triangles of the issued datum. Recutting a
  // long, nearly tangent contour after a frame change can invert a triangle.
  for (const [x, y] of f.grid.xy) {
    positions.push(x, 0, -y)
    const t = 0.5 + ((x + ox - cx) * w + (y + oy - cy) * h) / (w * w + h * h)
    colors.push(...a.clone().lerp(b, t).toArray())
  }
  function strokes(paths: XY[][]) {
    const data: number[] = []
    for (const path of paths)
      for (let i = 1; i < path.length; i++)
        data.push(...local(path[i - 1]), ...local(path[i]))
    return new Float32Array(data)
  }
  return {
    positions: new Float32Array(positions),
    colors: new Float32Array(colors),
    offset: [ox - origin[0], 0, origin[1] - oy] as [number, number, number],
    indices: new Uint32Array(f.grid.triangles.flat()),
    outline: strokes(lines(f, solo)),
    pattern: strokes(f.strokes),
  }
}

function Patch({
  item,
  f,
  origin,
  raw,
  solo,
  active,
}: {
  item: Item
  f: Face
  origin: XY
  raw: boolean
  solo: boolean
  active: boolean
}) {
  const geo = useMemo(
    () => prepare(f, origin, raw, solo),
    [f, origin, raw, solo],
  )
  return (
    <group name={'surface/' + item.id} position={geo.offset}>
      <mesh name={'surface-face/' + item.id} raycast={() => {}}>
        <bufferGeometry>
          <bufferAttribute
            attach="attributes-position"
            args={[geo.positions, 3]}
          />
          <bufferAttribute attach="attributes-color" args={[geo.colors, 3]} />
          <bufferAttribute attach="index" args={[geo.indices, 1]} />
        </bufferGeometry>
        <meshBasicMaterial
          vertexColors={!active}
          color={active ? '#ffe0a8' : '#ffffff'}
          side={DoubleSide}
          toneMapped={false}
          polygonOffset
          polygonOffsetFactor={0.65}
          polygonOffsetUnits={2}
        />
      </mesh>
      {(['pattern', 'outline'] as const).map(
        (role) =>
          geo[role].length > 0 && (
            <lineSegments
              key={role}
              name={'surface-' + role + '/' + item.id}
              raycast={() => {}}
              renderOrder={-1}
            >
              <bufferGeometry>
                <bufferAttribute
                  attach="attributes-position"
                  args={[geo[role], 3]}
                />
              </bufferGeometry>
              <lineBasicMaterial
                color={
                  role === 'pattern'
                    ? raw
                      ? '#526c67'
                      : '#916d48'
                    : outline(f)
                }
                toneMapped={false}
                transparent
                opacity={role === 'pattern' ? 0.64 : 1}
                depthWrite={false}
              />
            </lineSegments>
          ),
      )}
    </group>
  )
}

export function SurfaceModel({ items, state, origin }: Props & { origin: XY }) {
  return (
    <>
      {items.map(
        (i) =>
          i.surface && (
            <Patch
              key={i.id}
              item={i}
              f={i.surface}
              origin={origin}
              active={state.active === i}
              raw={state.display.raw}
              solo={!!state.display.layer}
            />
          ),
      )}
      <SymbolModel items={items} raw={state.display.raw} origin={origin} />
    </>
  )
}

export function SurfacePanel({ state }: { state: Landscape }) {
  const { active: i } = state
  if (!i?.area) return null
  const plan = state.site.layers.annex?.surfaces,
    f = i.surface
  if (!f) {
    const hold =
      i.area.drawing === 'base' && plan?.held.find((h) => h.path === i.path)
    return hold ? <p>상세 면 보류 · {hold.reason}</p> : null
  }
  const selected = state.groundPart
  const edge = selected !== undefined ? f.outlines[selected] : undefined
  return (
    <div
      className="site-ink"
      data-testid="surface-evidence"
      data-site-id={i.id}
      data-slot={selected}
    >
      <strong>
        {f.rings[0].layer} · {f.pattern}
      </strong>
      <div>
        원선 해석 {f.area_m2.toFixed(6)} m² · 상세 면 {f.mesh_m2.toFixed(6)} m²
      </div>
      <div>
        충전 고리 {f.included.length} / 원문 {f.rings.length} · 무늬{' '}
        {f.strokes.length}선 · 곡선 허용 오차{' '}
        {((plan?.sagitta_m ?? 0) * 1000).toFixed(3)} mm
      </div>
      <div>
        상대 지면 0 m ·{' '}
        {f.kind === 'water' ? '수위·수심·설비' : '재료·단면·유효 폭'} 미확정 ·
        색상은 표시용
      </div>
      <div className="site-actions">
        <select
          aria-label="면의 원문 구간"
          value={selected ?? ''}
          onChange={(e) =>
            state.inspectGround?.(
              e.target.value === '' ? undefined : Number(e.target.value),
            )
          }
        >
          <option value="">전체 경계</option>
          {f.outlines.map((p, j) => {
            const item = f.rings[p.loop].edges[p.edge]
            return (
              <option key={j} value={j}>
                {p.loop + 1} 고리 · {p.edge + 1}번{' '}
                {item.kind === 'arc' ? '원호' : '직선'}
                {p.shared ? ' · 공용' : ''}
              </option>
            )
          })}
        </select>
        {edge && (
          <button onClick={() => state.inspectGround?.(selected, true)}>
            구간 확대
          </button>
        )}
        <button aria-pressed={state.overlay} onClick={state.toggleOverlay}>
          원선 겹치기
        </button>
      </div>
      {edge && (
        <div>
          매개 구간 {edge.t0.toFixed(5)} – {edge.t1.toFixed(5)}
          {edge.shared && ' · 공유 ' + edge.shared}
        </div>
      )}
      {f.kind === 'water' && <WaterLinks state={state} face={f} />}
      {f.notes.map((s, j) => (
        <div key={j}>{s}</div>
      ))}
    </div>
  )
}

const inkColor = (parking: boolean, raw: boolean) =>
  raw ? '#365467' : parking ? '#fff9eb' : '#6e5239'
function SymbolPlan({
  items,
  raw,
  scale,
}: {
  items: Item[]
  raw: boolean
  scale: number
}) {
  return items.map(
    (i) =>
      i.foregroundInk &&
      i.fixture && (
        <Shape
          key={i.id}
          id={'fixture-preview/' + i.id}
          listening={false}
          perfectDrawEnabled={false}
          sceneFunc={(c) => {
            const parking = i.fixture!.kind === 'parking'
            c.save()
            c.strokeStyle = inkColor(parking, raw)
            c.lineWidth = Math.max(parking ? 0.115 : 0.095, 0.8 / scale)
            c.lineJoin = 'round'
            c.beginPath()
            for (const line of i.fixture!.lines)
              line.forEach(([x, y], k) =>
                k ? c.lineTo(x, -y) : c.moveTo(x, -y),
              )
            c.stroke()
            c.restore()
          }}
        />
      ),
  )
}

function SymbolModel({
  items,
  origin,
  raw,
}: {
  items: Item[]
  origin: XY
  raw: boolean
}) {
  const lanes = useMemo(() => {
    const groups: [number[], number[]] = [[], []]
    for (const i of items) {
      if (!i.foregroundInk || !i.fixture) continue
      const bucket = groups[i.fixture.kind === 'parking' ? 1 : 0]
      for (const path of i.fixture.lines)
        for (let j = 1; j < path.length; j++)
          for (const [x, y] of [path[j - 1], path[j]])
            bucket.push(x - origin[0], 0, origin[1] - y)
    }
    return groups.map((g) => new Float32Array(g))
  }, [items, origin])
  return lanes.map(
    (p, j) =>
      p.length > 0 && (
        <lineSegments name={'fixture-preview/' + j} key={j} raycast={() => {}}>
          <bufferGeometry>
            <bufferAttribute attach="attributes-position" args={[p, 3]} />
          </bufferGeometry>
          <lineBasicMaterial
            color={inkColor(j === 1, raw)}
            transparent
            depthWrite={false}
            toneMapped={false}
          />
        </lineSegments>
      ),
  )
}

function WaterLinks({ state, face }: { state: Landscape; face: Face }) {
  const books = state.site.layers.annex?.street?.books ?? []
  const refs = books.flatMap((b) =>
    b.rows.flatMap((row) =>
      row.facilities
        .filter((l) => l.type === 'water' && l.path === face.path && l.arrow)
        .map((l) => ({ row, link: l, book: b })),
    ),
  )
  if (!refs.length)
    return (
      <p>
        이 수면을 가리키는 시설 인출점은 확인되지 않았습니다. 이웃 수면의 수량과
        합치지 않습니다.
      </p>
    )
  return refs.map(({ row, link, book }) => (
    <div key={row.name.handle}>
      <strong>
        {row.name.text} · {row.quantity ?? '미확인'}
        {row.unit?.text}
      </strong>
      <p>
        모형 인출선 {link.arrow!.leader} → 문자 {link.arrow!.label}
        <br />
        {book.layout} · 시설명 {row.name.handle} · 단위 {row.unit?.handle} ·
        수량 {row.count?.handle}
      </p>
      <PaperLegend state={state} cell={row.name.handle} />
      <div>
        수량표와 인출 위치만 연결했습니다. 설비와 수면의 실제 범위는 별도 검토가
        필요합니다.
      </div>
    </div>
  ))
}

export function PaperLegend({
  state,
  cell,
}: {
  state: Landscape
  cell: string
}) {
  const rows = state.site.layers.annex?.surfaces?.paper_hatches ?? []
  return rows
    .filter((r) => r.cell === cell)
    .map((r) => {
      const { cx, cy, width, height } = limits(r.points)
      const pad = Math.max(width, height) * 0.06
      return (
        <span className="street-legend" key={r.source.handle}>
          <svg
            role="img"
            aria-label="종이 공간 해치 범례"
            viewBox={[
              cx - width / 2 - pad,
              -cy - height / 2 - pad,
              width + 2 * pad,
              height + 2 * pad,
            ].join(' ')}
          >
            <polygon
              points={r.points.map(([x, y]) => x + ',' + -y).join(' ')}
              fill="currentColor"
            />
          </svg>
          <span>
            범례 {r.source.handle} · {r.source.layer} · 종이 공간
          </span>
        </span>
      )
    })
}
