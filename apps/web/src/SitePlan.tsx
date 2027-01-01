import { memo, useLayoutEffect, useMemo, useRef, type RefObject } from 'react'
import type Konva from 'konva'
import { canopyOf } from './siteCanopy'
import { planSymbolRadius } from './sitePicking'
import { edgeOnly, pathsOf } from './siteInk'
import type { Item } from './siteModel'
import { Group, Image, Line, Shape, Circle } from 'react-konva'
import type { XY } from './model'
import { keyOf, radius, targets, type Focus, type Landscape } from './siteModel'
import { RoutePlan } from './RouteView'
import { SurfacePlan } from './SurfaceEvidence'
import { AnnexPlan } from './AnnexPlan'
import { EquipmentPlan } from './EquipmentPlan'
import { StreetPlan } from './StreetPlan'
import { useSurface } from './siteSurface'

function surfaceOrder(i: Item) {
  if (i.area?.kind === 'detail') return 0
  if (i.area?.drawing === 'green') return 1
  if (i.fixture) return 3
  return 2
}
type Props = {
  cursorAt: (
    stage: Konva.Stage,
    stamp: number,
  ) => { x: number; y: number } | null
  state: Landscape
  scale: number
  viewport: Focus
  enabled: boolean
}
type Handlers = Pick<Props, 'cursorAt'> & Pick<Landscape, 'pointAt'>
export function SitePlan({ state, scale, viewport, enabled, cursorAt }: Props) {
  const handlers = useRef<Handlers>({ cursorAt, pointAt: state.pointAt })
  useLayoutEffect(() => {
    handlers.current = { cursorAt, pointAt: state.pointAt }
  }, [cursorAt, state.pointAt])
  return (
    <SiteDrawing
      handlers={handlers}
      scale={scale}
      enabled={enabled}
      {...viewport}
      ground={state.ground}
      tile={state.tile}
      items={state.items}
      display={state.display}
      near={state.near}
      active={state.active}
      trace={state.trace}
      ink={state.ink}
      proposalVisible={state.proposalVisible}
    />
  )
}

// A building edit or camera orbit must not rasterize every CAD stroke
// again. Keep the current click handlers even while this layer is idle.
type DrawingProps = Pick<
  Landscape,
  | 'ground'
  | 'tile'
  | 'items'
  | 'display'
  | 'near'
  | 'active'
  | 'trace'
  | 'ink'
  | 'proposalVisible'
> &
  Pick<Props, 'scale' | 'enabled'> &
  Focus & { handlers: RefObject<Handlers> }
const SiteDrawing = memo(function SiteDrawing({
  handlers,
  scale,
  enabled,
  cx,
  cy,
  width,
  height,
  ...state
}: DrawingProps) {
  const { items, display, active } = state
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
  const { compare, solo, raw, layer } = display
  const points = useMemo(
    () => targets(items, { compare, solo, layer }),
    [items, compare, solo, layer],
  )
  // Cull only the symbols and their hit regions, never the analysis inputs
  // or the selected marker. A canopy can straddle the edge of the viewport.
  const symbols = useMemo(
    () =>
      points.filter((i) => {
        if (i.area || i.annex || i.street || i.route) return false
        const bounds = i.equipment?.unit.bounds
        const extent = bounds
          ? Math.max(bounds[2] - bounds[0], bounds[3] - bounds[1]) * 0.5
          : i.tree
            ? radius(i.tree, raw)
            : Math.hypot(i.fixture?.width_m ?? 0.8, i.fixture?.depth_m ?? 0) / 2
        const margin = extent + 5 / scale
        return (
          Math.abs(i.xy[0] - cx) <= width / 2 + margin &&
          Math.abs(i.xy[1] - cy) <= height / 2 + margin
        )
      }),
    [points, raw, scale, cx, cy, width, height],
  )
  const frame = useRef<Konva.Group>(null)
  function press(ev: Konva.KonvaEventObject<Event>, front?: Item) {
    const stage = ev.target.getStage()
    const { cursorAt, pointAt } = handlers.current
    const cursor = stage && cursorAt(stage, ev.evt.timeStamp)
    if (!cursor || !frame.current) return
    const q = frame.current.getAbsoluteTransform().copy().invert().point(cursor)
    ev.cancelBubble = true
    pointAt({
      view: 'plan',
      cursor: [cursor.x, cursor.y],
      pixelsPerMetre: scale,
      ground: [q.x, -q.y],
      front,
    })
  }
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
            radius={planSymbolRadius(i, scale, raw)}
            fill="#00000000"
            onClick={(ev) => press(ev, i)}
            onTap={(ev) => press(ev, i)}
          />
        )),
    [symbols, scale, raw],
  )
  const line = ([x, y]: XY) => [x, -y]
  const contrast = display.compare
  const picked = active?.diff
  return (
    <Group ref={frame} listening={enabled}>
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
      <SurfacePlan state={state} items={points} scale={scale} />
      <RoutePlan
        items={points}
        display={display}
        scale={scale}
        compare={state.proposalVisible ? active : undefined}
      />
      {points
        .filter(
          (i) =>
            i.area ||
            i.fixture?.kind === 'parking' ||
            i.fixture?.kind === 'pergola',
        )
        .sort((a, b) => surfaceOrder(a) - surfaceOrder(b))
        .map((i) => (
          <Shape
            key={i.id}
            name="landscape-region"
            id={i.id}
            fill={
              i === active && i.area && i.area.kind !== 'detail'
                ? '#f79d3188'
                : '#00000000'
            }
            fillRule="evenodd"
            fillEnabled={
              i.fixture?.kind === 'pergola'
                ? !!canopyOf(i.fixture)
                : !edgeOnly(i) &&
                  (!i.symbol || i.symbol.children.some((c) => c.closed))
            }
            stroke="transparent"
            strokeWidth={
              i.area?.kind === 'water' ? 0.32 : i.area ? 0.12 : 0.115
            }
            hitStrokeWidth={Math.max(
              i.area?.kind === 'water' ? 0.32 : 0.12,
              2 / scale,
            )}
            sceneFunc={(c, s) => {
              c.beginPath()
              const roof = canopyOf(i.fixture)?.frame
              for (const ring of roof ? [roof.corners] : pathsOf(i)) {
                ring.forEach(([x, y], j) =>
                  j ? c.lineTo(x, -y) : c.moveTo(x, -y),
                )
                if (roof || (i.area && !edgeOnly(i))) c.closePath()
              }
              c.fillStrokeShape(s)
            }}
            onClick={(ev) => press(ev)}
            onTap={(ev) => press(ev)}
          />
        ))}
      <AnnexPlan items={points} scale={scale} press={press} />
      <StreetPlan state={state} items={points} scale={scale} press={press} />
      <EquipmentPlan state={state} items={symbols} scale={scale} />
      {symbols
        .filter(
          (i) =>
            i.fixture &&
            i.fixture.kind !== 'parking' &&
            i.fixture.kind !== 'pergola',
        )
        .map((i) => (
          <Circle
            key={i.id}
            id={i.id}
            x={i.xy[0]}
            y={-i.xy[1]}
            radius={planSymbolRadius(i, scale, raw)}
            fill={i.equipment ? '#fdf6debb' : '#a868353b'}
            stroke={i.equipment ? '#254449' : '#73462d'}
            strokeWidth={0.85 / scale}
            onClick={(ev) => press(ev, i)}
            onTap={(ev) => press(ev, i)}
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
      {active &&
        (active.area ||
          active.fixture ||
          active.annex ||
          active.street ||
          active.route) && (
          <Group listening={false} name="site-outline">
            {state.ink.map(({ points: q, paired }, j) => (
              <Line
                key={j}
                points={q.flatMap(line)}
                name={paired ? 'paired-edge' : 'active-edge'}
                stroke={
                  paired ? '#0968a6' : edgeOnly(active) ? '#b73574' : '#c94907'
                }
                strokeWidth={(paired ? 2.75 : 3.2) / scale}
                dash={paired ? [6 / scale, 6 / scale] : undefined}
                lineJoin="round"
              />
            ))}
          </Group>
        )}
      {hitTargets}
      {points
        .filter((i) => i === active || (i.diff && contrast))
        .map((i) => {
          const other = i.side === 'right',
            on = i === active,
            x = i.xy[0],
            y = -i.xy[1],
            r = i.annex || i.equipment || i.street || i.route ? 7 : on ? 10 : 7
          return (
            <Group
              key={i.id}
              name={on ? 'site-selection-marker' : undefined}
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
                  fill={i.annex ? undefined : '#0070bf33'}
                  stroke={i.diff ? '#005cba' : '#ec6510'}
                  strokeWidth={3}
                />
              )}
            </Group>
          )
        })}
    </Group>
  )
})
