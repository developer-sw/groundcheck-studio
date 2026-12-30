import { useMemo } from 'react'
import {
  Circle,
  Group,
  Layer,
  Line,
  Path,
  Rect,
  Shape,
  Text,
} from 'react-konva'
import type { KonvaEventObject } from 'konva/lib/Node'
import type { XY } from './model'
import type { Campus } from './campusEvidence'
import {
  box,
  ink,
  matchesPick,
  pickPlane,
  type Grid,
  type Mark,
  type Pick,
} from './campusGeometry'

const xy = ([x, y]: XY) => [x, -y]
const path = (rings: XY[][]) =>
  rings
    .map((r) => 'M' + r.map((p) => xy(p).join(' ')).join(' L') + ' Z')
    .join(' ')
function DotArray({ t, active }: { t: Grid; active: boolean }) {
  return (
    <Shape
      name="grid-circles"
      id={t.id + '/dots'}
      listening={false}
      fill={active ? '#fffdf0' : '#775015'}
      sceneFunc={(ctx, shape) => {
        ctx.beginPath()
        for (const d of t.dots) {
          const [x, y] = d.center
          ctx.moveTo(x + d.radius_m, -y)
          ctx.arc(x, -y, d.radius_m, 0, 2 * Math.PI)
        }
        ctx.fillStrokeShape(shape)
      }}
    />
  )
}
function SourceStrokes({
  marks,
  hit,
  px,
}: {
  marks: Mark[]
  hit?: Pick
  px: number
}) {
  const paths = useMemo(() => {
    const batches = new Map<string, string[]>()
    for (const m of marks) {
      const selected = matchesPick(m, hit)
      if (!m.ink && !selected) continue
      const key = selected ? 'active' : m.ink + (m.dashed ? 'd' : '')
      const group = batches.get(key) ?? []
      group.push('M' + m.points.map((p) => xy(p).join(' ')).join(' L'))
      batches.set(key, group)
    }
    return Array.from(batches, ([k, d]) => ({ k, d: d.join(' ') })).sort(
      (a, b) => Number(a.k === 'active') - Number(b.k === 'active'),
    )
  }, [marks, hit])
  return (
    <Group listening={false}>
      {paths.map(({ k, d }) => (
        <Path
          key={k}
          data={d}
          name="exterior-trace"
          stroke={k === 'active' ? ink.active : k.slice(0, 7)}
          strokeWidth={
            px *
            (k === 'active'
              ? 3.2
              : k.startsWith(ink.green)
                ? 2.7
                : k.startsWith(ink.line) || k.startsWith(ink.arc)
                  ? 2
                  : 1.15)
          }
          dash={k.length === 8 ? [5 * px, 3 * px] : undefined}
          perfectDrawEnabled={false}
        />
      ))}
    </Group>
  )
}
function Profile({ c, px }: { c: Campus; px: number }) {
  const { ruler: r, b, study } = c
  if (!r || !b || !study) return null
  const axis = r.k,
    bounds = box(b.shape[0], 9)
  const v = (s: number): XY => (axis ? [s, r.value] : [r.value, s])
  const start = axis
    ? bounds.cx - bounds.width / 2
    : bounds.cy - bounds.height / 2
  const end = start + (axis ? bounds.width : bounds.height)
  return (
    <Group listening={false}>
      <Line
        name="measured-ordinate"
        points={[...xy(v(start)), ...xy(v(end))]}
        stroke={ink.axis}
        strokeWidth={1.5 * px}
        dash={[6 * px, 4 * px]}
      />
      {r.valid && (
        <Line
          name="measured-width"
          points={r.range.flatMap((h) => xy(h[0].point))}
          stroke={ink.axis}
          strokeWidth={2.7 * px}
        />
      )}
      {r.range.flat().map(({ point, path }, i) => (
        <Circle
          key={i}
          name="measured-point"
          id={path.id}
          x={point[0]}
          y={-point[1]}
          radius={4.5 * px}
          fill={ink.axis}
          stroke="white"
          strokeWidth={1.5 * px}
        />
      ))}
      {r.width != null && (
        <Text
          x={(r.range[0][0].point[0] + r.range[1][0].point[0]) / 2 - 52 * px}
          y={-(r.range[0][0].point[1] + r.range[1][0].point[1]) / 2 + 6 * px}
          width={104 * px}
          align="center"
          fontSize={12 * px}
          fill={ink.axis}
          stroke="#fff"
          strokeWidth={3 * px}
          fillAfterStrokeEnabled
          fontStyle="bold"
          text={r.width.toFixed(6) + ' m'}
        />
      )}
    </Group>
  )
}
export function CampusPlan({
  c,
  x,
  y,
  width,
  height,
  scale,
  listen,
}: {
  c: Campus
  x: number
  y: number
  width: number
  height: number
  scale: number
  listen: boolean
}) {
  const { b, study, hit, library } = c
  if (!library || !c.available) return null
  const px = 1 / scale,
    visible = study && b
  const dotsOn = scale >= 33
  const grids = visible ? b.grids.flatMap((g) => g.items) : library.data.tiles
  function choose(e: KonvaEventObject<Event>) {
    if (!listen || !b || !study) return
    const local = e.currentTarget.getRelativePointerPosition()
    if (!local) return
    e.cancelBubble = true
    c.select(pickPlane(b, c.marks, [local.x, -local.y], scale), 'plan')
  }
  function overlay(e: KonvaEventObject<Event>, id: string) {
    if (!listen || !study || !b) return false
    // Both marker groups live under the same world transform. The text
    // anchor or tile centre may be far from the actual pointer position.
    const p = e.currentTarget.getParent()?.getRelativePointerPosition()
    if (!p) return false
    c.select(pickPlane(b, c.marks, [p.x, -p.y], scale, id), 'plan')
    return true
  }
  const notes =
    visible && study.topic === 'passage'
      ? b.labels.filter(
          (n) =>
            b.pilotis.includes(n) ||
            c.note?.id === n.id ||
            /^[0-9]+\s*[F층]$/i.test(n.text),
        )
      : visible
        ? [...new Set([...b.pilotis, ...(c.note ? [c.note] : [])])]
        : c.markers
  return (
    <Layer listening={listen}>
      {visible && (
        <Rect
          x={-width * 3}
          y={-height * 3}
          width={width * 7}
          height={height * 7}
          fill="#f4f6ec"
          opacity={0.83}
          listening={false}
        />
      )}
      <Group
        x={x}
        y={y}
        scaleX={scale}
        scaleY={scale}
        onClick={choose}
        onTap={choose}
      >
        {visible && (
          <>
            <Rect
              x={(-x - 3 * width) * px}
              y={(-y - 3 * height) * px}
              width={width * px * 7}
              height={height * px * 7}
              fill="transparent"
            />
            <Path
              name="approved-footprint"
              data={path(b.shape)}
              fill="#cadaD7"
              fillRule="evenodd"
              stroke={ink.shell}
              strokeWidth={1.5 * px}
              listening={false}
            />
            {b.parts.map((part) => (
              <Path
                key={part.id}
                name="projection-part"
                id={part.id}
                data={path(part.rings)}
                fillRule="evenodd"
                fill={part.color + '8c'}
                stroke={hit?.id === part.id ? ink.active : ink.shell}
                strokeWidth={(hit?.id === part.id ? 3 : 1.2) * px}
                listening={false}
              />
            ))}
            <SourceStrokes marks={c.marks} hit={hit} px={px} />
            <Profile c={c} px={px} />
          </>
        )}
        {!visible &&
          scale < 7 &&
          library.strips.map((link, i) => (
            <Line
              key={i}
              name="grid-locator"
              listening={false}
              points={link.flatMap(xy)}
              stroke="#b86b07"
              lineCap="round"
              strokeWidth={2.2 * px}
            />
          ))}
        {grids.map((t) => {
          const active = t.id === hit?.id
          const select = (e: KonvaEventObject<Event>) => {
            e.cancelBubble = true
            if (!overlay(e, t.id)) c.findGrid(t.id, 'plan')
          }
          return (
            <Group key={t.id} onClick={select} onTap={select}>
              <Line
                id={t.id}
                name="tactile-grid"
                points={t.corners.flatMap(xy)}
                closed
                fill={active ? ink.active : ink.grid}
                stroke={dotsOn ? '#694b1b' : ink.grid}
                hitStrokeWidth={Math.min(5 * px, 0.04)}
                strokeWidth={Math.min(0.01, 0.95 * px)}
              />
              {dotsOn && <DotArray t={t} active={active} />}
            </Group>
          )
        })}
        {notes.map((n) => {
          const pilot = c.markers.includes(n)
          if (!pilot && !visible) return null
          const active = n.id === hit?.id
          const select = (e: KonvaEventObject<Event>) => {
            e.cancelBubble = true
            if (!overlay(e, n.id)) c.showNote(n.id, 'plan')
          }
          return (
            <Group
              key={n.id}
              x={n.point[0]}
              y={-n.point[1]}
              onClick={select}
              onTap={select}
            >
              {visible && active && n.approximate_bounds.length > 1 && (
                <Line
                  name="font-extent"
                  points={n.approximate_bounds.flatMap(([u, v]) => [
                    u - n.point[0],
                    n.point[1] - v,
                  ])}
                  stroke={ink.active}
                  closed
                  dash={[3 * px, 2 * px]}
                  strokeWidth={px}
                />
              )}
              <Circle
                name="annotation-pin"
                radius={(pilot ? 4 : 2.3) * px}
                strokeWidth={1.5 * px}
                stroke="white"
                fill={active ? ink.active : '#804276'}
                hitStrokeWidth={9 * px}
              />
              {visible && (
                <Text
                  name="plan-note"
                  text={n.text}
                  fontSize={(pilot ? 14 : 12) * px}
                  fontStyle="bold"
                  stroke="#fff"
                  strokeWidth={3.4 * px}
                  fillAfterStrokeEnabled
                  x={4 * px}
                  y={(pilot ? 7 : -15) * px}
                  fill={active ? ink.active : '#653461'}
                />
              )}
            </Group>
          )
        })}
      </Group>
    </Layer>
  )
}
