import { useMemo } from 'react'
import { Group, Shape } from 'react-konva'
import type Konva from 'konva'
import type { Item, Landscape } from './siteModel'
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

function drawSet(machine: Machine, mask?: InkMask, trace?: Trace) {
  const paths = new Map<InkRole, Path2D>()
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
      for (let j = i + 3; j < end; j += 3) stroke.lineTo(p[j], -p[j + 1])
    },
    trace,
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
  return { paths, notes, faces }
}

function Placed({
  machine,
  mask,
  selected,
  scale,
  trace,
}: {
  machine: Machine
  mask?: InkMask
  selected: boolean
  scale: number
  trace?: Trace
}) {
  const { paths, notes, faces } = useMemo(
    () => drawSet(machine, mask, trace),
    [machine, mask, trace],
  )
  const unit = machine.unit
  return (
    <Shape
      id={'base/' + unit.path}
      name={trace ? 'equipment-trace' : 'equipment-plan'}
      listening={!trace}
      perfectDrawEnabled={false}
      sceneFunc={(context) => {
        const c = context._context
        c.save()
        c.lineJoin = 'round'
        c.fillStyle = colors.hatch
        c.fill(faces)
        for (const [role, p] of paths) {
          const emphasis = role === 'body' && selected
          c.strokeStyle = trace ? colors.trace : tint(role, unit, selected)
          c.lineWidth =
            (trace ? 3.5 : role === 'safety' ? 1.9 : emphasis ? 1.35 : 1) /
            scale
          c.stroke(p)
        }
        for (const { x, y, text } of notes) {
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
      hitFunc={(context, s) => {
        const c = context._context
        c.save()
        c.strokeStyle = s.colorKey
        c.fillStyle = s.colorKey
        c.fill(faces)
        c.lineWidth = Math.min(0.5, 6 / scale)
        for (const path of paths.values()) c.stroke(path)
        for (const { x, y } of notes) {
          c.beginPath()
          c.arc(x, y, 1 / scale, 0, 2 * Math.PI)
          c.stroke()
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
  press,
}: {
  items: Item[]
  scale: number
  state: Landscape
  press: (e: Konva.KonvaEventObject<Event>) => void
}) {
  const active = state.active?.equipment
  return (
    <Group name="equipment" onClick={press} onTap={press}>
      {items.map(
        (i) =>
          i.equipment && (
            <Placed
              key={i.id}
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
          selected
          trace={state.trace}
          mask={state.display.equipment}
          scale={scale}
        />
      )}
    </Group>
  )
}
