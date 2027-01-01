import { useMemo } from 'react'
import type Konva from 'konva'
import { Group, Line } from 'react-konva'
import type { Item, Landscape } from './siteModel'
import type { XY } from './model'
import { streetPalette, uniqueStrokes, sharedInk } from './siteStreet'

const flat = (points: XY[]) => points.flatMap(([x, y]) => [x, -y])
export function StreetPlan({
  items,
  state,
  scale,
  press,
}: {
  items: Item[]
  state: Pick<Landscape, 'active' | 'display'>
  scale: number
  press: (e: Konva.KonvaEventObject<Event>) => void
}) {
  const active = state.active?.street
  const shared = useMemo(() => sharedInk(items), [items])
  const planes = useMemo(
    () =>
      items.flatMap((item) => {
        const q = item.street
        if (!q || q.part !== undefined) return []
        return [
          {
            item,
            q,
            faces: q.rings.map(flat),
            paths: uniqueStrokes(q.parts, shared).map(flat),
          },
        ]
      }),
    [items, shared],
  )
  return (
    <Group name="street-plan">
      {planes.map(({ q, item, faces, paths }) => {
        const [fill, color] = streetPalette[q.feature.kind]
        const on = active?.feature === q.feature
        return (
          <Group key={item.id} id={item.id} name="street-evidence">
            {faces.map((points, k) => (
              <Line
                key={k}
                name="street-face"
                points={points}
                fill={
                  on && (active.part === undefined || active.part === k)
                    ? '#ffc679de'
                    : fill + (state.display.raw ? '4a' : 'd2')
                }
                closed
                strokeEnabled={false}
                perfectDrawEnabled={false}
                onClick={press}
                onTap={press}
              />
            ))}
            {paths.map((points, k) => (
              <Line
                key={k}
                name="street-ink"
                points={points}
                stroke={color}
                strokeWidth={(on ? 1.8 : 1.45) / scale}
                hitStrokeWidth={5 / scale}
                lineJoin="round"
                perfectDrawEnabled={false}
                onClick={press}
                onTap={press}
              />
            ))}
          </Group>
        )
      })}
    </Group>
  )
}
