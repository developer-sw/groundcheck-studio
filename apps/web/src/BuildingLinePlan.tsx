import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Stage, Layer, Line, Circle, Group, Shape, Text } from 'react-konva'
import type { XY } from './model'
import {
  candidates,
  color,
  names,
  segments,
  traces,
  mm,
  metres,
  pathName,
  relation,
  type Frame,
  type Segment,
  type Selection,
  type Stroke,
  type Target,
} from './buildingLines'

type Size = { w: number; h: number }
type Pose = { x: number; y: number; k: number }
function view({ w, h }: Size, points: XY[], margin: number): Pose {
  let x = Infinity,
    y = Infinity,
    r = -Infinity,
    t = -Infinity
  for (const [a, b] of points) {
    x = Math.min(x, a)
    r = Math.max(r, a)
    y = Math.min(y, b)
    t = Math.max(t, b)
  }
  const k = Math.max(
    1e-8,
    Math.min(
      (w - margin) / Math.max(0.05, r - x),
      (h - margin) / Math.max(0.05, t - y),
    ),
  )
  return { x: w / 2 - ((x + r) / 2) * k, y: h / 2 + ((y + t) / 2) * k, k }
}
const xy = (v: Pose, [a, b]: XY): XY => [v.x + a * v.k, v.y - b * v.k]
const chain = (v: Pose, p: XY[]) => p.flatMap((point) => xy(v, point))
function useBox() {
  const ref = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ w: 2, h: 2 })
  useLayoutEffect(() => {
    const ro = new ResizeObserver(([e]) =>
      setSize({
        w: Math.max(2, Math.floor(e.contentRect.width)),
        h: Math.max(2, Math.floor(e.contentRect.height)),
      }),
    )
    ro.observe(ref.current!)
    return () => ro.disconnect()
  }, [])
  return { ref, size }
}

function Draft({
  edges,
  pose,
  focus,
}: {
  edges: Segment[]
  pose: Pose
  focus?: Stroke
}) {
  const groups = useMemo(() => {
    const byColor = new Map<string, Segment[]>()
    for (const s of edges) {
      const ink = color[s.path.role]
      if (!byColor.has(ink)) byColor.set(ink, [])
      byColor.get(ink)!.push(s)
    }
    return [...byColor]
  }, [edges])
  return (
    <Group listening={false}>
      {groups.map(([ink, rows]) => (
        <Shape
          key={ink}
          name="cad-raw-edges"
          stroke={ink}
          strokeWidth={ink === color.interior ? 1.3 : 1.85}
          sceneFunc={(ctx, shape) => {
            ctx.beginPath()
            for (const { a, b } of rows) {
              ctx.moveTo(...xy(pose, a))
              ctx.lineTo(...xy(pose, b))
            }
            ctx.strokeShape(shape)
          }}
        />
      ))}
      {focus && (
        <Group name="selected-stroke" id={focus.id}>
          {[5.5, 3].map((width, i) => (
            <Shape
              key={i}
              strokeWidth={width}
              lineCap="round"
              stroke={i ? color.focus : '#fff'}
              sceneFunc={(ctx, shape) => {
                ctx.beginPath()
                for (const { points } of focus.edges) {
                  ctx.moveTo(...xy(pose, points[0]))
                  for (const p of points.slice(1)) ctx.lineTo(...xy(pose, p))
                }
                ctx.strokeShape(shape)
              }}
            />
          ))}
        </Group>
      )}
    </Group>
  )
}

function Ruler({ pose }: { pose: Pose }) {
  const exponent = Math.floor(Math.log10(88 / pose.k))
  const unit =
    [5, 2, 1].map((n) => n * 10 ** exponent).find((n) => n * pose.k < 100) ??
    10 ** exponent
  return (
    <span className="bl-ruler" style={{ width: unit * pose.k }}>
      {metres(unit)}
    </span>
  )
}

export function BuildingLinePlan({
  frame,
  labels,
  items,
  pick,
  selected,
  onFit,
}: {
  frame: Frame
  labels: boolean
  items: Segment[]
  pick: Selection
  selected?: Target
  onFit: () => void
}) {
  const { ref, size } = useBox()
  const [change, set] = useState<Pose>()
  const drag = useRef<
    { x: number; y: number; v: Pose; travel: number } | undefined
  >(undefined)
  const fit = view(size, frame.rings[0], 68)
  const pose = change ?? fit
  const chosen = selected?.path
  // Keep an intentional pan until the next selection. A 3D pick, a search
  // or a different edge in the loupe may land outside the zoomed plan.
  useLayoutEffect(() => {
    if (!selected || size.w < 80 || size.h < 80) return
    set((prev) => {
      if (!prev) return prev
      const edge = selected.path.edges[selected.edge]
      const points = selected.link?.source ?? edge.points
      const inside = points.every((point) => {
        const [x, y] = xy(prev, point)
        return x >= 12 && x <= size.w - 12 && y >= 12 && y <= size.h - 12
      })
      if (inside) return prev
      return view(
        size,
        selected.path.edges.flatMap((part) => part.points),
        80,
      )
    })
  }, [selected, size])
  const visible = useMemo(() => traces(items), [items])
  const zoom = (f: number, x = size.w / 2, y = size.h / 2) => {
    const k = Math.max(fit.k * 0.28, Math.min(fit.k * 80, pose.k * f))
    set({
      x: x - ((x - pose.x) * k) / pose.k,
      y: y - ((y - pose.y) * k) / pose.k,
      k,
    })
  }
  const scale = 10 ** Math.floor(Math.log10(60 / pose.k))
  const pitch = scale * pose.k * (scale * pose.k < 16 ? 5 : 1)
  const planes = frame.zones?.map((z) => z.rings) ?? [frame.rings]
  return (
    <div
      className="bl-plan"
      data-testid="line-plan"
      data-scale={pose.k}
      data-x={pose.x}
      data-y={pose.y}
      data-selected={chosen?.id}
      ref={ref}
      style={{
        backgroundSize: pitch + 'px ' + pitch + 'px',
        backgroundPosition: pose.x + 'px ' + pose.y + 'px',
      }}
    >
      <Stage
        width={size.w}
        height={size.h}
        onWheel={(e) => {
          e.evt.preventDefault()
          zoom(e.evt.deltaY > 0 ? 1 / 1.2 : 1.2, e.evt.offsetX, e.evt.offsetY)
        }}
        onPointerDown={(e) => {
          if (e.evt.button !== 0) return
          const ev = e.evt
          drag.current = { x: ev.clientX, y: ev.clientY, v: pose, travel: 0 }
          ;(ev.target as Element).setPointerCapture(ev.pointerId)
        }}
        onPointerMove={(e) => {
          const start = drag.current
          if (!start) return
          const dx = e.evt.clientX - start.x,
            dy = e.evt.clientY - start.y
          start.travel = Math.max(start.travel, Math.hypot(dx, dy))
          if (start.travel > 4)
            set({ ...start.v, x: start.v.x + dx, y: start.v.y + dy })
        }}
        onPointerCancel={() => {
          drag.current = undefined
        }}
        onPointerUp={(e) => {
          const start = drag.current
          drag.current = undefined
          const pos = e.target.getStage()?.getPointerPosition()
          if (!start || !pos || start.travel > 4) return
          pick(candidates(items, [pos.x, pos.y], (p) => xy(pose, p)))
        }}
      >
        <Layer listening={false}>
          {planes.map((rings, i) => (
            <Shape
              key={i}
              name="adopted-zone"
              stroke="#9bacab"
              strokeWidth={1}
              fill={i % 2 ? '#e2ebe680' : '#d4dfdf88'}
              sceneFunc={(ctx, shape) => {
                ctx.beginPath()
                for (const ring of rings) {
                  ctx.moveTo(...xy(pose, ring[0]))
                  for (const p of ring.slice(1)) ctx.lineTo(...xy(pose, p))
                  ctx.closePath()
                }
                ctx.fillStrokeShape(shape)
              }}
              fillRule="evenodd"
            />
          ))}
          {frame.entity.height_zones?.boundaries.map((c) => (
            <Line
              key={c.boundary_id}
              points={chain(pose, c.points)}
              stroke="#986737"
              dash={[7, 5]}
              strokeWidth={2.3}
            />
          ))}
          {frame.rings.map((ring, i) => (
            <Line
              key={i}
              name="adopted-outline"
              points={chain(pose, ring)}
              stroke="#3c5d58"
              strokeWidth={1.35}
              dash={[4, 3]}
            />
          ))}
          {frame.entity.height_zones?.proposal.projections?.flatMap((part, i) =>
            part.rings.map((ring, j) => (
              <Line
                key={i + '-' + j}
                name="provisional-depth"
                points={chain(pose, ring)}
                closed
                fill="#ff729d40"
                stroke="#a6436c"
                strokeWidth={1.3}
                dash={[5, 4]}
              />
            )),
          )}
          <Draft edges={visible} pose={pose} focus={chosen} />
          {labels &&
            frame.drawing.floor_labels.map((label) => {
              const [x, y] = xy(pose, label.point)
              return (
                <Text
                  key={label.evidence_id}
                  x={x}
                  y={y}
                  text={label.floors + 'F'}
                  name="source-floor-label"
                  id={label.handle}
                  fontStyle="bold"
                  fontSize={12}
                  fill="#234b48"
                  stroke="#fbfcf9"
                  strokeWidth={3}
                  fillAfterStrokeEnabled
                />
              )
            })}
          {selected?.link && (
            <Line
              name="wall-projection"
              stroke="#4c270b"
              strokeWidth={1.6}
              points={chain(pose, selected.link.wall)}
              dash={[4, 4]}
            />
          )}
          {chosen && (
            <Line
              name="edge-emphasis"
              stroke="#951a09"
              strokeWidth={2}
              points={chain(pose, chosen.edges[selected!.edge].points)}
            />
          )}
        </Layer>
      </Stage>
      <div className="bl-plan-key" aria-label="도면 좌표축">
        ↑ +Y　 +X →
      </div>
      <Ruler pose={pose} />
      <div className="bl-zoom">
        <button aria-label="평면 축소" onClick={() => zoom(0.72)}>
          −
        </button>
        <button
          onClick={() => {
            set(undefined)
            onFit()
          }}
        >
          전체
        </button>
        <button
          disabled={!chosen}
          onClick={() =>
            chosen &&
            set(
              view(
                size,
                chosen.edges.flatMap((s) => s.points),
                80,
              ),
            )
          }
        >
          선택
        </button>
        <button aria-label="평면 확대" onClick={() => zoom(1.4)}>
          +
        </button>
      </div>
    </div>
  )
}

// Keep the selected polyline in drawing order. The loupe magnifies both
// sources with the same uniform scale, including their measured separation.
export function LineLoupe({
  frame,
  selected,
  choose,
  showHatch,
}: {
  frame: Frame
  selected: Target
  choose: (e: number) => void
  showHatch: boolean
}) {
  const { ref, size } = useBox()
  const { path, edge } = selected
  const parts = useMemo(() => segments([path]), [path])
  const match = path.edges[edge].match
  const loop = frame.drawing.paths.find(
    (s) => s.id === (path.adjacent?.path_id ?? match?.path_id),
  )
  const pose = view(
    size,
    path.edges.flatMap((e) => e.points),
    56,
  )
  const matched =
    match && frame.drawing.paths.find((s) => s.id === match.path_id)
  const colors = path.edges.map((e) =>
    e.match ? color[e.match.relation] : color[path.role],
  )
  const active = path.edges[edge].points
  return (
    <section className="bl-loupe">
      <header>
        <b>
          {names[path.role]} · {pathName(path)}
        </b>
        <span>
          {edge + 1} / {path.edges.length}변
        </span>
        <button
          aria-label="이전 변"
          onClick={() =>
            choose((edge + path.edges.length - 1) % path.edges.length)
          }
        >
          ‹
        </button>
        <button
          aria-label="다음 변"
          onClick={() => choose((edge + 1) % path.edges.length)}
        >
          ›
        </button>
      </header>
      <div
        ref={ref}
        className="bl-loupe-canvas"
        data-testid="line-loupe"
        data-scale={pose.k}
        data-x={pose.x}
        data-y={pose.y}
      >
        <Stage
          width={size.w}
          height={size.h}
          onPointerUp={(e) => {
            const p = e.target.getStage()?.getPointerPosition()
            if (!p) return
            const hit = candidates(parts, [p.x, p.y], (p) => xy(pose, p))[0]
            if (hit) choose(hit.edge)
          }}
        >
          <Layer listening={false}>
            {showHatch &&
              loop?.edges.map((other) => (
                <Line
                  key={other.index}
                  points={chain(pose, other.points)}
                  stroke="#8fb3bf"
                  strokeWidth={1.7}
                  dash={[5, 3]}
                />
              ))}
            {showHatch && matched && match && (
              <Line
                stroke="#accece"
                strokeWidth={8}
                points={chain(pose, matched.edges[match.edge].points)}
              />
            )}
            {path.edges.map((e) => (
              <Line
                name="inspected-edge"
                key={e.index}
                points={chain(pose, e.points)}
                stroke={colors[e.index]}
                strokeWidth={edge === e.index ? 4 : 2.4}
              />
            ))}
            {[active[0], active[active.length - 1]].map((p, i) => {
              const [x, y] = xy(pose, p)
              return (
                <Group key={i} x={x} y={y}>
                  <Circle
                    radius={4.7}
                    fill={i ? 'white' : colors[edge]}
                    stroke={colors[edge]}
                    strokeWidth={2}
                  />
                  <Text
                    y={-20}
                    x={-4}
                    text={i ? 'B' : 'A'}
                    fill="#203844"
                    fontStyle="bold"
                  />
                </Group>
              )
            })}
          </Layer>
        </Stage>
      </div>
      {match ? (
        <div className="bl-legend">
          {Object.entries(relation).map(([key, label]) => (
            <span
              key={key}
              style={{ color: color[key as keyof typeof relation] }}
            >
              <i />
              {label}{' '}
              {path.edges.filter((e) => e.match?.relation === key).length}
            </span>
          ))}
          <strong>
            {relation[match.relation]} · {mm(match.deviation_m)}
          </strong>
        </div>
      ) : (
        <p>
          {path.kind === 'HATCH' ? '해치 원문 루프' : '직선 해치 대조 없음'} ·{' '}
          {path.edges.length}변
        </p>
      )}
    </section>
  )
}
