import { useLayoutEffect, useRef, useState } from 'react'
import {
  Stage,
  Layer,
  Group,
  Circle,
  Line,
  Path,
  Rect,
  Text,
} from 'react-konva'
import type Konva from 'konva'
import {
  highlightedBounds,
  PlanHighlight,
  type Highlight,
} from './FindingHighlight'
import { PlanEnvironment } from './EnvironmentOverlay'
import {
  kinds,
  numberProperty,
  viewportBounds,
  useUI,
  vertices,
  type Entity,
  type XY,
} from './model'

function usePanelSize() {
  const ref = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState({ width: 1, height: 1 })
  useLayoutEffect(() => {
    const host = ref.current!
    const observer = new ResizeObserver(([entry]) =>
      setSize({
        width: entry.contentRect.width,
        height: entry.contentRect.height,
      }),
    )
    observer.observe(host)
    return () => observer.disconnect()
  }, [])
  return { ref, ...size }
}

function PlanShape({
  entity: e,
  active,
  scale,
}: {
  entity: Entity
  active: boolean
  scale: number
}) {
  const g = e.geometry
  const color = active ? '#006448' : '#536c57'
  const pixels = 1 / scale
  if (g.type === 'point') {
    const [x, y] = g.coordinates
    if (e.kind !== 'tree' && e.kind !== 'facility') {
      const ink = active ? '#633895' : '#63596e'
      return (
        <Group x={x} y={-y} scaleX={pixels} scaleY={pixels}>
          <Line
            points={[0, -9, 9, 0, 0, 9, -9, 0]}
            closed
            fill={active ? '#ecdafb' : '#ded9e6'}
            stroke={ink}
            strokeWidth={active ? 2.5 : 1.5}
            hitStrokeWidth={9}
          />
          <Line
            points={[-4, 0, 4, 0]}
            stroke={ink}
            strokeWidth={1.5}
            listening={false}
          />
          <Line
            points={[0, -4, 0, 4]}
            stroke={ink}
            strokeWidth={1.5}
            listening={false}
          />
        </Group>
      )
    }
    const radius = numberProperty(e, 'canopy_radius_m', 1.4)
    return (
      <Group x={x} y={-y} rotation={-numberProperty(e, 'rotation_deg', 0)}>
        {e.kind === 'facility' ? (
          <Rect
            x={-radius}
            y={-radius / 2}
            width={2 * radius}
            height={radius}
            fill={kinds.facility[1]}
            stroke={color}
            strokeWidth={pixels}
          />
        ) : (
          <>
            <Circle
              radius={radius}
              fill={active ? '#80bb74' : '#82a977'}
              stroke={color}
              strokeWidth={pixels * 1.3}
              hitStrokeWidth={pixels * 6}
            />
            <Circle
              x={-radius * 0.17}
              y={-radius * 0.16}
              radius={radius * 0.65}
              fill="#a6c79b"
              listening={false}
            />
            <Circle radius={0.24} fill="#496b50" listening={false} />
          </>
        )}
        {active && (
          <Circle
            radius={radius + pixels * 4}
            stroke={color}
            strokeWidth={pixels * 1.6}
            listening={false}
          />
        )}
      </Group>
    )
  }
  if (g.type === 'polyline') {
    const points = g.coordinates.flatMap(([x, y]) => [x, -y])
    const width = numberProperty(e, 'width_m', Math.max(0.45, 1.6 * pixels))
    return (
      <Group>
        <Line
          points={points}
          stroke={active ? color : e.kind === 'utility' ? '#488e94' : '#ae9e80'}
          strokeWidth={width + 1.6 * pixels}
          dash={e.kind === 'utility' ? [2, 1] : undefined}
          hitStrokeWidth={9 * pixels}
          lineJoin="round"
        />
        {e.kind !== 'utility' && (
          <Line
            points={points}
            stroke="#f3eedd"
            strokeWidth={width}
            lineJoin="round"
            listening={false}
          />
        )}
      </Group>
    )
  }
  const path = g.rings
    .map(
      (ring) =>
        ring.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x} ${-y}`).join(' ') +
        ' Z',
    )
    .join(' ')
  const xs = g.rings[0].map((p) => p[0]),
    ys = g.rings[0].map((p) => p[1])
  const left = Math.min(...xs),
    span = Math.max(...xs) - left
  const printLabel = e.kind === 'building' || e.kind === 'zone'
  return (
    <Group>
      <Path
        data={path}
        fillRule="evenodd"
        fill={kinds[e.kind][1]}
        opacity={e.kind === 'site_boundary' ? 0.8 : 0.92}
        stroke={active ? '#006448' : e.kind === 'zone' ? '#a88e57' : '#718372'}
        strokeWidth={(active ? 3 : 1.3) * pixels}
        dash={e.kind === 'zone' ? [4 * pixels, 3 * pixels] : undefined}
      />
      {printLabel && span * scale > 65 && (
        <Text
          x={left}
          y={-(Math.max(...ys) + Math.min(...ys)) / 2 - 5 * pixels}
          width={span}
          text={e.label}
          align="center"
          fontSize={Math.min(10 * pixels, span / (e.label.length + 1))}
          fill="#34473b"
          listening={false}
        />
      )}
    </Group>
  )
}

export function Plan({
  revisionId,
  focus,
  entities,
  disabled,
  move,
  placing,
  ghost,
  pick,
}: {
  revisionId: string
  focus?: Highlight
  entities: Entity[]
  disabled: boolean
  move: (id: string, delta: XY) => void
  placing: boolean
  ghost: Entity | null
  pick: (xy: XY) => void
}) {
  const { ref, width, height } = usePanelSize()
  const { selected, select } = useUI()
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState<XY>([0, 0])
  const [tool, setTool] = useState<'select' | 'pan'>('select')
  const drag = useRef<{ id: string; commit: typeof move } | null>(null)
  const bounds = highlightedBounds(focus, entities) ?? viewportBounds(entities)
  useLayoutEffect(() => {
    if (focus) {
      setZoom(1)
      setPan([0, 0])
    }
  }, [focus])
  const fit = Math.max(
    0.01,
    Math.min((width - 48) / bounds.width, (height - 76) / bounds.height),
  )
  const scale = fit * zoom
  const ox = width / 2 - bounds.cx * scale + pan[0],
    oy = height / 2 + bounds.cy * scale + pan[1]
  function magnify(requested: number, at: XY = [width / 2, height / 2]) {
    const next = Math.min(8, Math.max(0.45, requested))
    const factor = next / zoom
    setPan([
      at[0] - width / 2 - (at[0] - width / 2 - pan[0]) * factor,
      at[1] - height / 2 - (at[1] - height / 2 - pan[1]) * factor,
    ])
    setZoom(next)
  }
  const rank = (e: Entity) =>
    e.kind === 'site_boundary'
      ? 0
      : e.geometry.type === 'polygon'
        ? 1
        : e.geometry.type === 'polyline'
          ? 2
          : 3
  const ordered = [...entities].sort((a, b) => rank(a) - rank(b))
  const guide = selected && entities.find((e) => e.entity_id === selected)
  const anchor = guide ? vertices(guide)[0] : undefined
  const stageDrag = (e: Konva.KonvaEventObject<DragEvent>) => {
    if (e.target !== e.target.getStage()) return
    setPan([e.target.x(), e.target.y()])
  }
  function pickPosition(e: Konva.KonvaEventObject<Event>) {
    const stage = e.target.getStage()
    const pointer = stage?.getPointerPosition()
    if (placing && !disabled && pointer)
      pick([(pointer.x - ox) / scale, (oy - pointer.y) / scale])
    else if (e.target === stage && tool === 'select') select(null)
  }

  return (
    <section className="view-card">
      <div className="view-head">
        <h2>
          <span className="view-tag">2D</span>평면 배치도
        </h2>
        <div className="mini-tools">
          {(['select', 'pan'] as const).map((mode) => (
            <button
              key={mode}
              disabled={placing}
              aria-pressed={tool === mode}
              onClick={() => setTool(mode)}
            >
              {mode === 'select' ? '선택' : '이동'}
            </button>
          ))}
        </div>
      </div>
      <div
        ref={ref}
        className={`plan viewport ${tool === 'pan' ? 'panning' : ''}`}
        data-testid="plan"
        data-scene-revision-id={revisionId}
        data-finding-id={focus?.finding_id}
        data-feature-id={focus?.feature_id}
        data-overlay-count={
          focus?.feature_id ? focus.overlays?.length : undefined
        }
        data-scale={scale}
        data-origin-x={ox}
        data-origin-y={oy}
        data-selected={selected ?? ''}
        style={{
          backgroundSize: `${scale * 5}px ${scale * 5}px`,
          backgroundPosition: `${ox}px ${oy}px`,
        }}
      >
        <Stage
          width={width}
          height={height}
          draggable={!placing && tool === 'pan'}
          x={pan[0]}
          y={pan[1]}
          onDragMove={stageDrag}
          onDragEnd={stageDrag}
          onClick={pickPosition}
          onTap={pickPosition}
          onWheel={(e) => {
            e.evt.preventDefault()
            const p = e.target.getStage()?.getPointerPosition()
            if (p && !drag.current)
              magnify(zoom * Math.exp(-e.evt.deltaY * 0.0018), [p.x, p.y])
          }}
        >
          <Layer>
            <Group
              x={ox - pan[0]}
              y={oy - pan[1]}
              scaleX={scale}
              scaleY={scale}
            >
              {ordered.map((e) => (
                <Group
                  key={e.entity_id}
                  draggable={
                    !placing && tool === 'select' && !disabled && !e.locked
                  }
                  listening={!placing && tool === 'select'}
                  onClick={() => select(e.entity_id)}
                  onTap={() => select(e.entity_id)}
                  onDragStart={() => {
                    select(e.entity_id)
                    // Retain the scene and ETag visible when this edit started.
                    drag.current = { id: e.entity_id, commit: move }
                  }}
                  onDragEnd={(event) => {
                    const node = event.currentTarget
                    const delta: XY = [node.x(), -node.y()]
                    node.position({ x: 0, y: 0 })
                    if (
                      drag.current?.id === e.entity_id &&
                      Math.hypot(...delta) > 0.0001
                    )
                      drag.current.commit(e.entity_id, delta)
                    drag.current = null
                  }}
                >
                  <PlanShape
                    entity={e}
                    active={
                      selected === e.entity_id ||
                      !!focus?.entity_ids.includes(e.entity_id)
                    }
                    scale={scale}
                  />
                </Group>
              ))}
              {ghost && (
                <Group opacity={0.65} listening={false}>
                  <PlanShape entity={ghost} active scale={scale} />
                </Group>
              )}
              {focus?.feature_id ? (
                <PlanEnvironment focus={focus} scale={scale} />
              ) : (
                focus?.geometry && (
                  <PlanHighlight geometry={focus.geometry} scale={scale} />
                )
              )}
            </Group>
          </Layer>
        </Stage>
        {!placing && anchor && guide && (
          <span
            className="map-caption"
            style={{
              left: ox + anchor[0] * scale,
              top: oy - anchor[1] * scale,
            }}
          >
            {guide.label}
          </span>
        )}
        <div className="scale-bar">
          <i style={{ width: 10 * scale }} />
          10 m
        </div>
        <div className="map-tools">
          <button aria-label="축소" onClick={() => magnify(zoom / 1.25)}>
            −
          </button>
          <button
            aria-label="평면도 전체 보기"
            onClick={() => {
              setPan([0, 0])
              setZoom(1)
            }}
          >
            {Math.round(zoom * 100)}%
          </button>
          <button aria-label="확대" onClick={() => magnify(zoom * 1.25)}>
            +
          </button>
        </div>
      </div>
      <footer className="view-foot">
        {placing
          ? '평면도를 클릭해 배치할 위치 선택'
          : disabled
            ? '객체를 눌러 선택 · 휠로 확대 및 축소'
            : '드래그로 객체 이동 · 휠로 확대 및 축소'}
      </footer>
    </section>
  )
}
