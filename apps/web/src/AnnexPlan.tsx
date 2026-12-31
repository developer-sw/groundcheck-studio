import { memo } from 'react'
import type Konva from 'konva'
import { Group, Line, Text, Shape } from 'react-konva'
import type { Item } from './siteModel'
import type { XY } from './model'
import { captionBox, inkWidth, shade } from './annexDrawing'

const plane = ([x, y]: XY) => [x, -y]
type Props = {
  items: Item[]
  scale: number
  press: (e: Konva.KonvaEventObject<Event>) => void
}

export const AnnexPlan = memo(function AnnexPlan({
  items,
  scale,
  press,
}: Props) {
  const rows = items.flatMap((i) => (i.annex ? [i.annex] : []))
  if (!rows.length) return null
  // Hatch fill is behind every original boundary, including its associative rim.
  return (
    <Group name="annex-plan" onClick={press} onTap={press}>
      {rows.map((row) =>
        row.hatch && row.source.closed && row.area_m2 ? (
          <Line
            key={row.drawing + '/' + row.path}
            name="annex-fill"
            id={row.drawing + '/' + row.path}
            points={row.points.flatMap(plane)}
            closed
            fill="#f4d5a1"
          />
        ) : null,
      )}
      {rows.map((row) =>
        row.ribbon ? (
          <Line
            key={row.drawing + '/' + row.path}
            name="annex-ink"
            id={'width/' + row.drawing + '/' + row.path}
            points={row.ribbon.ring.flatMap(plane)}
            closed
            fill={shade[row.category]}
          />
        ) : null,
      )}
      <Shape
        listening={false}
        sceneFunc={(c) => {
          c.strokeStyle = '#ba8959'
          c.lineWidth = 0.86 / scale
          c.beginPath()
          for (const i of rows)
            for (const [a, b] of i.hatch?.strokes ?? []) {
              c.moveTo(a[0], -a[1])
              c.lineTo(b[0], -b[1])
            }
          c.stroke()
        }}
      />
      {rows.map((row) => {
        if (row.label) return null
        return (
          <Line
            key={row.drawing + '/' + row.path}
            id={row.drawing + '/' + row.path}
            name="annex-source"
            points={row.points.flatMap(plane)}
            stroke={shade[row.category]}
            lineJoin="round"
            lineCap="butt"
            dash={
              row.category === 'axis' ? [0.32, 0.09, 0.065, 0.09] : undefined
            }
            strokeWidth={Math.max(
              row.ribbon ? 0 : (row.source.stroke_m ?? 0),
              inkWidth(row) / scale,
            )}
            hitStrokeWidth={
              Math.min(0.52, 5.2 / scale) +
              (row.ribbon ? 0 : (row.source.stroke_m ?? 0))
            }
          />
        )
      })}
      {rows.map((row) => {
        const box = row.label && captionBox(row.label)
        if (!box || box.height * scale < 6) return null
        return (
          <Text
            key={row.drawing + '/' + row.path}
            id={row.drawing + '/' + row.path}
            name="annex-note"
            x={box.center[0]}
            y={-box.center[1]}
            offsetX={box.width / 2}
            offsetY={box.height / 2}
            width={box.width}
            height={box.height}
            text={row.label!.text.trim()}
            fontSize={Math.min(
              0.92 * box.height,
              box.width / Math.max(1, row.label!.text.trim().length),
            )}
            rotation={(-box.angle * 180) / Math.PI}
            fontFamily="Malgun Gothic, sans-serif"
            fontStyle="bold"
            align="center"
            verticalAlign="middle"
            fill={shade.label}
            stroke="#fff6df"
            strokeWidth={Math.min(0.13 * box.height, 2.1 / scale)}
            fillAfterStrokeEnabled
            wrap="none"
          />
        )
      })}
    </Group>
  )
})
