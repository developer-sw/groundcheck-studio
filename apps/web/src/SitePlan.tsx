import { useLayoutEffect, useMemo, useRef } from 'react'
import { Group, Image, Line, Shape, Circle } from 'react-konva'
import type { XY } from './model'
import { keyOf, radius, targets, type Focus, type Landscape } from './siteModel'
import { useSurface } from './siteSurface'

export function SitePlan({
  state,
  scale,
  viewport,
  enabled,
}: {
  state: Landscape
  scale: number
  viewport: Focus
  enabled: boolean
}) {
  const { items, display, active, pick } = state
  const { canvas, span, left, top, annotated } = useSurface(
    state.ground,
    display.raw,
    display.elevation,
  )
  const tile = useSurface(
    state.tile ?? state.ground,
    display.raw,
    display.elevation,
  )
  const { cx, cy, width, height } = viewport
  const { compare, solo, raw } = display
  const points = useMemo(
    () => targets(items, { compare, solo }),
    [items, compare, solo],
  )
  // Cull only the symbols and their hit regions, never the analysis inputs
  // or the selected marker. A canopy can straddle the edge of the viewport.
  const symbols = useMemo(
    () =>
      points.filter((i) => {
        if (i.area) return false
        const extent = i.tree
          ? radius(i.tree, raw)
          : (i.fixture?.width_m ?? 0.8) / 2
        const margin = extent + 5 / scale
        return (
          Math.abs(i.xy[0] - cx) <= width / 2 + margin &&
          Math.abs(i.xy[1] - cy) <= height / 2 + margin
        )
      }),
    [points, raw, scale, cx, cy, width, height],
  )
  const latestPick = useRef(pick)
  useLayoutEffect(() => {
    latestPick.current = pick
  }, [pick])
  // Selection changes should not rebind thousands of Konva listeners.
  const hitTargets = useMemo(
    () =>
      symbols
        .filter((i) => i.tree || i.side === 'right')
        .sort((a, b) => Number(!!a.diff) - Number(!!b.diff))
        .map((i) => (
          <Circle
            key={i.id}
            name="landscape-point"
            id={i.id}
            x={i.xy[0]}
            y={-i.xy[1]}
            radius={Math.max(2.2 / scale, i.tree ? radius(i.tree, raw) : 0.4)}
            fill="#00000000"
            onClick={(ev) => {
              ev.cancelBubble = true
              latestPick.current(i)
            }}
            onTap={() => latestPick.current(i)}
          />
        )),
    [symbols, scale, raw],
  )
  const line = ([x, y]: XY) => [x, -y]
  const contrast = display.compare
  const picked = active?.diff
  return (
    <Group listening={enabled}>
      <Image
        image={canvas}
        name={annotated ? 'ground-levels' : 'ground'}
        x={left}
        y={-top}
        width={span}
        height={span}
        listening={false}
      />
      {state.near && (
        <Image
          image={tile.canvas}
          name={tile.annotated ? 'tile-levels' : 'tile'}
          x={tile.left}
          y={-tile.top}
          width={tile.span}
          height={tile.span}
          listening={false}
        />
      )}
      {points
        .filter(
          (t) =>
            t.area &&
            ['shrub', 'groundcover', 'water', 'paving'].includes(t.area.kind),
        )
        .map((t) => (
          <Shape
            key={t.id}
            name="landscape-region"
            id={t.id}
            fill={t === active ? '#f79d3188' : '#00000000'}
            stroke={t === active ? '#b94717' : 'transparent'}
            strokeWidth={2 / scale}
            sceneFunc={(c, s) => {
              c.beginPath()
              for (const poly of t.area!.polygons)
                for (const ring of poly) {
                  ring.forEach(([x, y], i) =>
                    i ? c.lineTo(x, -y) : c.moveTo(x, -y),
                  )
                  c.closePath()
                }
              c.fillStrokeShape(s)
            }}
            onClick={(ev) => {
              ev.cancelBubble = true
              pick(t)
            }}
            onTap={() => pick(t)}
          />
        ))}
      {symbols
        .filter((i) => i.fixture && i.fixture.kind !== 'parking')
        .map((i) => (
          <Circle
            key={i.id}
            id={i.id}
            x={i.xy[0]}
            y={-i.xy[1]}
            radius={Math.max(
              3.5 / scale,
              Math.min(1.3, i.fixture!.width_m / 2),
            )}
            fill="#a868353b"
            stroke="#73462d"
            strokeWidth={0.85 / scale}
            onClick={(ev) => {
              ev.cancelBubble = true
              pick(i)
            }}
            onTap={() => pick(i)}
          />
        ))}
      <Shape
        listening={false}
        sceneFunc={(context) => {
          const c = context._context
          c.save()
          for (const it of symbols) {
            const t = it.tree
            if (!t) continue
            const x = t.xy[0],
              y = -t.xy[1],
              r = Math.max(0.95 / scale, radius(t, display.raw)),
              evergreen = t.habit === 'evergreen'
            const seed = keyOf(it.id)
            c.beginPath()
            c.arc(x, y, r, 0, 2 * Math.PI)
            c.fillStyle = display.raw
              ? '#ffffff62'
              : evergreen
                ? '#205e50'
                : ['#4d804c', '#74994e', '#689954', '#548651'][seed % 4]
            c.strokeStyle = display.raw ? '#11674d' : '#295732'
            c.lineWidth = (display.raw ? 1 : 0.48) / scale
            c.fill()
            c.stroke()
            if (r * scale > 5) {
              if (!display.raw)
                for (let k = 0; k < 7; k++) {
                  const a = seed + (k * Math.PI * 2) / 7
                  c.fillStyle = k % 3 === 1 ? '#122a2340' : '#f3f8ab40'
                  c.beginPath()
                  c.arc(
                    x + Math.cos(a) * r * 0.48,
                    y + Math.sin(a) * r * 0.48,
                    r * (evergreen ? 0.23 : 0.39),
                    0,
                    2 * Math.PI,
                  )
                  c.fill()
                }
              c.beginPath()
              c.arc(x, y, 1.25 / scale, 0, 2 * Math.PI)
              c.fillStyle = display.raw ? '#2a594b' : '#faffd9'
              c.fill()
            }
          }
          c.restore()
        }}
      />
      {contrast &&
        picked?.leaders.map((l) => (
          <Line
            key={l.path}
            points={l.points.flatMap(line)}
            stroke="#7a2965"
            strokeWidth={2.2 / scale}
            dash={[6 / scale, 3 / scale]}
            listening={false}
          />
        ))}
      {hitTargets}
      {points
        .filter((i) => i === active || (i.diff && contrast))
        .map((i) => {
          const other = i.side === 'right',
            on = i === active,
            x = i.xy[0],
            y = -i.xy[1],
            r = on ? 10 : 7
          return (
            <Group
              key={i.id}
              x={x}
              y={y}
              scaleX={1 / scale}
              scaleY={1 / scale}
              listening={false}
            >
              {on && <Circle radius={r + 4} stroke="white" strokeWidth={4} />}
              {other ? (
                <Line
                  closed
                  points={[0, -r, r, 0, 0, r, -r, 0]}
                  fill="#fff4e3c4"
                  stroke="#dc5214"
                  strokeWidth={3}
                />
              ) : (
                <Circle
                  radius={r}
                  fill="#0070bf33"
                  stroke={i.diff ? '#005cba' : '#ec6510'}
                  strokeWidth={3}
                />
              )}
            </Group>
          )
        })}
    </Group>
  )
}
