import { useMemo } from 'react'
import { Group, Shape } from 'react-konva'
import type { Item, Landscape } from './siteModel'
import { equipmentTiles } from './equipmentTiles'
import {
  plot,
  colors,
  tint,
  hatchInk,
  type Machine,
  type InkRole,
  type InkMask,
  type Trace,
} from './siteEquipment'

function drawSet(
  machine: Machine,
  overview: boolean,
  mask?: InkMask,
  trace?: Trace,
) {
  const paths = new Map<InkRole, Path2D>()
  let vertices = 0
  const notes: { x: number; y: number; text: string }[] = []
  plot(
    machine,
    mask,
    (p, i, end, role, text) => {
      let stroke = paths.get(role)
      if (!stroke) paths.set(role, (stroke = new Path2D()))
      if (role === 'label') {
        if (text) notes.push({ x: p[i], y: -p[i + 1], text })
        return
      }
      stroke.moveTo(p[i], -p[i + 1])
      vertices += (end - i) / 3
      for (let j = i + 3; j < end; j += 3) stroke.lineTo(p[j], -p[j + 1])
    },
    trace,
    overview,
  )
  const faces = new Path2D()
  if (!trace) {
    const { caps, dashes } = hatchInk(machine, mask)
    const strokes = paths.get('hatch')
    for (let j = 0; j < caps.length; j += 6) {
      faces.moveTo(caps[j], -caps[j + 1])
      faces.lineTo(caps[j + 2], -caps[j + 3])
      faces.lineTo(caps[j + 4], -caps[j + 5])
      faces.closePath()
    }
    if (strokes)
      for (let j = 0; j < dashes.length; j += 4) {
        strokes.moveTo(dashes[j], -dashes[j + 1])
        strokes.lineTo(dashes[j + 2], -dashes[j + 3])
      }
  }
  return { paths, notes, faces, dense: vertices > 300 }
}

function Placed({
  machine,
  mask,
  selected,
  scale,
  tiles,
  trace,
}: {
  machine: Machine
  mask?: InkMask
  selected: boolean
  scale: number
  tiles: ReturnType<typeof equipmentTiles>
  trace?: Trace
}) {
  const overview = !selected && !trace && scale <= 10
  const { paths, notes, faces, dense } = useMemo(
    () => drawSet(machine, overview, mask, trace),
    [machine, mask, trace, overview],
  )
  const unit = machine.unit
  function draw(c: CanvasRenderingContext2D) {
    c.lineJoin = 'round'
    c.fillStyle = colors.hatch
    c.fill(faces)
    for (const [role, p] of paths) {
      const emphasis = role === 'body' && selected
      c.strokeStyle = trace ? colors.trace : tint(role, unit, selected)
      c.lineWidth =
        (trace ? 3.5 : role === 'safety' ? 1.9 : emphasis ? 1.35 : 1) / scale
      c.stroke(p)
    }
  }
  return (
    <Shape
      id={'base/' + unit.path}
      overview={overview}
      name={trace ? 'equipment-trace' : 'equipment-plan'}
      perfectDrawEnabled={false}
      sceneFunc={(context) => {
        const c = context._context
        c.save()
        if (dense && !selected && !trace && unit.bounds)
          tiles(c, machine, unit.bounds, scale, draw)
        else draw(c)
        for (const { x, y, text } of notes) {
          c.lineJoin = 'round'
          c.beginPath()
          c.arc(x, y, 3 / scale, 0, 2 * Math.PI)
          c.fillStyle = trace ? colors.trace : colors.label
          c.fill()
          if (scale < 8) continue
          c.font = '600 ' + 12 / scale + 'px "Malgun Gothic", sans-serif'
          c.strokeStyle = '#fff8e9'
          c.lineWidth = 3 / scale
          c.strokeText(text, x + 5 / scale, y)
          c.fillText(text, x + 5 / scale, y)
        }
        c.restore()
      }}
    />
  )
}

export function EquipmentPlan({
  items,
  scale,
  state,
}: {
  items: Item[]
  scale: number
  state: Pick<Landscape, 'items' | 'active' | 'display' | 'trace'>
}) {
  const active = state.active?.equipment
  const tiles = useMemo(equipmentTiles, [state.items, state.display.equipment])
  // Plan.pickPosition and SitePlan.press both ask the same spatial index.
  // Repainting every path in the hit canvas adds no identity: nearMachine
  // already tests full-resolution strokes, fills and masks in that index.
  return (
    <Group name="equipment" listening={false}>
      {items.map(
        (i) =>
          i.equipment && (
            <Placed
              key={i.id}
              tiles={tiles}
              machine={i.equipment}
              selected={i === state.active}
              mask={state.display.equipment}
              scale={scale}
            />
          ),
      )}
      {active && state.trace && (
        <Placed
          machine={active}
          tiles={tiles}
          selected
          trace={state.trace}
          mask={state.display.equipment}
          scale={scale}
        />
      )}
    </Group>
  )
}
