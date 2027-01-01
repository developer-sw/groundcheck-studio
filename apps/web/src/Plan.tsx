import { definitionKey } from './cadEdition'
import { useLandscape } from './siteModel'
import { SitePlan } from './SitePlan'
import { planDrag } from './equipmentTiles'
import { TreeMovePlan } from './TreeGraphics'
import { SunPlan } from './SunLayers'
import { useSun, useSunCamera } from './sunContext'
import { CampusPlan } from './CampusPlan'
import { useWall } from './wallStudy'
import { WallPlan } from './WallPlan'
import { useCampus } from './campusEvidence'
import { useFacade } from './FacadeWorkspace'
import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ZonePlan } from './ZoneViews'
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
import { PlanCadBackground } from './CadBackground'
import {
  AlternativePlanOverlay,
  type AlternativeDiff,
} from './AlternativeOverlay'
import { CadSymbol, useCadSymbols } from './CadSymbols'
import { PlanEnvironment } from './EnvironmentOverlay'
import {
  displayEntity,
  siteBounds,
  geometryBounds,
  objectName,
  type CameraCommand,
  kinds,
  locationOnlyFacility,
  numberProperty,
  usesCadOrigin,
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
    if (locationOnlyFacility(e)) {
      // The small dot is the source coordinate. Offset the callout in screen
      // pixels so it doesn't cover the trunk of an adjacent tree.
      const ink = active ? '#00573d' : '#734526'
      return (
        <Group x={x} y={-y} scaleX={pixels} scaleY={pixels}>
          <Line
            points={[0, 0, 0, 12]}
            stroke={ink}
            strokeWidth={2}
            hitStrokeWidth={4}
          />
          <Circle radius={2.25} fill={ink} />
          <Line
            points={[0, 7, 7, 14, 0, 21, -7, 14]}
            closed
            stroke={ink}
            strokeWidth={active ? 2.5 : 1.5}
            fill={active ? '#aef2bd' : '#fff0d0'}
          />
          <Circle y={14} radius={2} fill={ink} listening={false} />
        </Group>
      )
    }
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
  const box = siteBounds([e])
  const left = box.cx - box.width / 2,
    span = box.width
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
          y={-box.cy - 5 * pixels}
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

function scaleBar(width: number, scale: number) {
  // Pick a 1–2–5 interval that fits even in the split editor. The map's
  // own scale, pick coordinates and analysis geometry remain unchanged.
  const available = Math.min(100, width / 4)
  if (!(available > 0 && scale > 0 && Number.isFinite(scale))) return null
  const limit = available / scale
  const unit = 10 ** Math.floor(Math.log10(limit))
  const metres = Number(
    ((limit >= 5 * unit ? 5 : limit >= 2 * unit ? 2 : 1) * unit).toPrecision(1),
  )
  return (
    <div className="scale-bar">
      <i style={{ width: metres * scale }} />
      {metres} m
    </div>
  )
}

export function Plan({
  revisionId,
  projectId,
  bundleIds,
  focus,
  entities,
  disabled,
  move,
  placing,
  ghost,
  pick,
  differences,
  comparisonBounds,
  cameraCommand,
  backgroundVisible,
  onBackground,
  showCaption = true,
  backgroundEntities = entities,
}: {
  revisionId: string
  projectId: string
  bundleIds?: string[]
  focus?: Highlight
  entities: Entity[]
  disabled: boolean
  move: (id: string, delta: XY) => void
  placing: boolean
  ghost: Entity | null
  pick: (xy: XY) => void
  differences?: AlternativeDiff[]
  cameraCommand?: CameraCommand
  backgroundVisible?: boolean
  onBackground?: (v: boolean) => void
  backgroundEntities?: Entity[]
  showCaption?: boolean
  comparisonBounds?: ReturnType<typeof viewportBounds>
}) {
  const { ref, width, height } = usePanelSize()
  const { selected, select, zone, boundary } = useUI()
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState<XY>([0, 0])
  const panning = useRef<ReturnType<typeof planDrag> | null>(null)
  const landscape = useLandscape()
  const sun = useSun()
  const solarFocus = useSunCamera()
  const hideBuildings =
    (sun && sun.model.mode !== 'zones') ||
    (landscape?.on && landscape.display.hide)
  const facade = useFacade()
  const campus = useCampus()
  const study = campus?.study
  const walls = useWall(),
    tracking = walls?.study
  const inspection = study?.aim ?? walls?.planLens
  useLayoutEffect(() => {
    if (inspection) {
      setPan([0, 0])
      setZoom(1)
    }
  }, [inspection])
  const [tool, setTool] = useState<'select' | 'pan'>('select')
  const drag = useRef<{ id: string; commit: typeof move } | null>(null)
  const released = useRef<PointerEvent | null>(null)
  function siteCursor(stage: Konva.Stage, stamp: number) {
    const pos = stage.getPointerPosition()
    const up = released.current
    // Chrome's compatibility mouseup floors the coordinates. On a
    // fit-to-campus view one CSS pixel can cross a narrow bed. Retain
    // the primary pointer release of this same click only.
    if (!pos || !up || Math.abs(up.timeStamp - stamp) > 32) return pos
    const rect = stage.container().getBoundingClientRect()
    const x = ((up.clientX - rect.left) * stage.width()) / rect.width
    const y = ((up.clientY - rect.top) * stage.height()) / rect.height
    return Math.abs(x - pos.x) < 1.01 && Math.abs(y - pos.y) < 1.01
      ? { x, y }
      : pos
  }
  const [focusId, setFocusId] = useState<string | null>(null)
  const [allExtent, setAllExtent] = useState(false)
  const [localBackground, setLocalBackground] = useState(true)
  const background = backgroundVisible ?? localBackground
  const toggleBackground = () =>
    (onBackground ?? setLocalBackground)(!background)
  useLayoutEffect(() => {
    if (!cameraCommand) return
    setAllExtent(cameraCommand.mode === 'scene')
    setFocusId(
      cameraCommand.mode === 'selection'
        ? (cameraCommand.entityId ?? null)
        : null,
    )
    setPan([0, 0])
    setZoom(1)
  }, [cameraCommand])
  useLayoutEffect(() => {
    if (!landscape?.focus && !solarFocus) return
    setFocusId(null)
    setPan([0, 0])
    setZoom(1)
  }, [landscape?.focus, solarFocus])
  const [backgroundStatus, setBackgroundStatus] = useState('')
  const symbols = useCadSymbols(projectId, entities)
  const fitBounds = useMemo(() => viewportBounds(entities), [entities])
  const guide = entities.find((e) => e.entity_id === selected)
  const focused = focusId && entities.find((e) => e.entity_id === focusId)
  const allBounds = useMemo(() => geometryBounds(entities), [entities])
  const bounds =
    inspection ??
    solarFocus ??
    landscape?.focus ??
    highlightedBounds(focus, entities) ??
    (focused
      ? viewportBounds([focused])
      : allExtent
        ? allBounds
        : (comparisonBounds ?? fitBounds))
  const origin = useMemo<XY>(
    () =>
      entities.some(usesCadOrigin) ? [fitBounds.cx, fitBounds.cy] : [0, 0],
    [entities, fitBounds],
  )
  const localObjects = useMemo(
    () => entities.map((e) => displayEntity(e, origin)),
    [entities, origin],
  )
  const localGhost = ghost && displayEntity(ghost, origin)
  const hasBackground =
    !!bundleIds?.length || entities.some((e) => e.cad_class === 'background')
  const sceneX = bounds.cx - origin[0],
    sceneY = bounds.cy - origin[1]
  useLayoutEffect(() => {
    if (focus) {
      setZoom(1)
      setPan([0, 0])
    }
  }, [focus])
  const fit = Math.max(
    0.0000001,
    Math.min((width - 48) / bounds.width, (height - 76) / bounds.height),
  )
  const scale = fit * zoom
  const ox = width / 2 - bounds.cx * scale + pan[0],
    oy = height / 2 + bounds.cy * scale + pan[1]
  const lenses = landscape?.lenses ?? walls?.lenses
  useLayoutEffect(() => {
    if (!lenses || !width || !height) return
    lenses.moved?.()
    lenses.plan = {
      read: () => ({
        x: bounds.cx - pan[0] / scale,
        y: bounds.cy + pan[1] / scale,
        scale,
      }),
      write: (pose) => {
        setZoom(pose.scale / fit)
        setPan([
          (bounds.cx - pose.x) * pose.scale,
          (pose.y - bounds.cy) * pose.scale,
        ])
      },
    }
    return () => {
      delete lenses.plan
    }
  }, [lenses, width, height, bounds.cx, bounds.cy, pan, fit, scale])
  function magnify(requested: number, at: XY = [width / 2, height / 2]) {
    const next = Math.min(8, Math.max(0.45, requested))
    const factor = next / zoom
    setPan([
      at[0] - width / 2 - (at[0] - width / 2 - pan[0]) * factor,
      at[1] - height / 2 - (at[1] - height / 2 - pan[1]) * factor,
    ])
    setZoom(next)
  }
  const ordered = useMemo(() => {
    const rank = (e: Entity) =>
      e.cad_class === 'background'
        ? -1
        : e.kind === 'site_boundary'
          ? 0
          : e.geometry.type === 'polygon'
            ? 1
            : e.geometry.type === 'polyline'
              ? 2
              : 3
    return localObjects
      .map((e) => ({ e, box: siteBounds([e]) }))
      .sort((a, b) => rank(a.e) - rank(b.e))
  }, [localObjects])
  const visible = ordered.filter(({ e, box }) => {
    if (!background && e.cad_class === 'background') return false
    if (ordered.length < 150 || e.entity_id === selected) return true
    const cad = e.cad_instance,
      t = cad?.display_transform
    const geometry =
      cad && symbols.bySource.get(definitionKey(cad))?.get(cad.definition_id)
    const extent =
      geometry && t
        ? geometry.radius *
          Math.max(Math.hypot(t[0], t[3]), Math.hypot(t[1], t[4]))
        : 0
    const margin = Math.max(18 / scale, extent)
    return (
      Math.abs(box.cx - sceneX + pan[0] / scale) <=
        (width / scale + box.width) / 2 + margin &&
      Math.abs(box.cy - sceneY - pan[1] / scale) <=
        (height / scale + box.height) / 2 + margin
    )
  })
  const anchor = guide ? vertices(guide)[0] : undefined
  const stageDrag = (e: Konva.KonvaEventObject<DragEvent>) => {
    const stage = e.target.getStage()
    if (!stage || e.target !== stage) return
    const at: XY = [stage.x(), stage.y()]
    if (e.type === 'dragstart') {
      const ratio = stage.getLayers()[0]?.getCanvas().getPixelRatio()
      panning.current =
        ratio && landscape?.on && landscape.items.some((i) => i.equipment)
          ? planDrag(at, ratio)
          : null
      return
    }
    const gesture = panning.current
    const done = e.type === 'dragend'
    const next = gesture ? (done ? gesture.end() : gesture.move(at)) : at
    if (done) panning.current = null
    if (gesture) stage.position({ x: next[0], y: next[1] })
    setPan(next)
  }
  function pickPosition(e: Konva.KonvaEventObject<Event>) {
    const stage = e.target.getStage()
    const pointer = stage?.getPointerPosition()
    if (placing && !disabled && pointer)
      pick([(pointer.x - ox) / scale, (oy - pointer.y) / scale])
    else if (e.target === stage && tool === 'select' && !placing) {
      const cursor = siteCursor(stage, e.evt.timeStamp)
      if (
        landscape?.on &&
        !study &&
        !tracking &&
        !walls?.solo &&
        cursor &&
        landscape.pointAt({
          view: 'plan',
          cursor: [cursor.x, cursor.y],
          ground: [(cursor.x - ox) / scale, (oy - cursor.y) / scale],
          pixelsPerMetre: scale,
        })
      )
        return
      select(null)
    }
  }

  return (
    <section className="view-card">
      <div className="view-head">
        <h2>
          <span className="view-tag">2D</span>평면 배치도
        </h2>
        <div className="mini-tools">
          {entities.some((e) => e.cad_instance) && (
            <button
              aria-pressed={allExtent}
              onClick={() => {
                setFocusId(null)
                setAllExtent((v) => !v)
                setPan([0, 0])
                setZoom(1)
              }}
            >
              전체 범위
            </button>
          )}
          {hasBackground && (
            <button aria-pressed={background} onClick={toggleBackground}>
              배경
            </button>
          )}
          {guide && (
            <button
              onClick={() => {
                setFocusId(guide.entity_id)
                setPan([0, 0])
                setZoom(1)
              }}
            >
              선택 맞춤
            </button>
          )}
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
        onPointerUpCapture={(event) => {
          released.current = event.isPrimary ? event.nativeEvent : null
        }}
        onPointerDownCapture={() => {
          released.current = null
        }}
        data-exterior-id={campus?.hit?.id}
        {...walls?.data}
        data-site-id={landscape?.active?.id ?? ''}
        data-band={facade?.focus ?? ''}
        data-visible-objects={visible.length}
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
        data-zone={zone ?? ''}
        data-boundary={boundary ?? ''}
        data-alternative-diffs={differences?.length}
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
          onDragStart={stageDrag}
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
          {background && !!bundleIds?.length && (
            <Layer listening={false}>
              <Group
                x={width / 2 - sceneX * scale}
                y={height / 2 + sceneY * scale}
                scaleX={scale}
                scaleY={scale}
              >
                <PlanCadBackground
                  projectId={projectId}
                  entities={backgroundEntities}
                  bundleIds={bundleIds}
                  origin={origin}
                  scale={scale}
                  onStatus={setBackgroundStatus}
                />
              </Group>
            </Layer>
          )}
          {landscape?.on && !walls?.solo && (
            <Layer
              listening={!study && !tracking}
              opacity={study?.mode === 'plane' ? 0.27 : 1}
            >
              <Group
                x={width / 2 - sceneX * scale}
                y={height / 2 + sceneY * scale}
                scaleX={scale}
                scaleY={scale}
              >
                <Group x={-origin[0]} y={origin[1]}>
                  <SitePlan
                    cursorAt={siteCursor}
                    state={landscape}
                    scale={scale}
                    viewport={{
                      cx: (width / 2 - ox) / scale,
                      cy: (oy - height / 2) / scale,
                      width: width / scale,
                      height: height / scale,
                    }}
                    enabled={tool === 'select' && !placing}
                  />
                </Group>
              </Group>
            </Layer>
          )}
          <Layer
            listening={!study && !tracking}
            opacity={study?.mode === 'plane' ? 0.27 : 1}
          >
            <Group
              x={width / 2 - sceneX * scale}
              y={height / 2 + sceneY * scale}
              scaleX={scale}
              scaleY={scale}
            >
              {visible.map(({ e }) =>
                (hideBuildings && e.kind === 'building') ||
                (walls?.solo && e.entity_id !== walls.solo) ? null : (
                  <Group
                    key={e.entity_id}
                    id={e.entity_id}
                    draggable={
                      !e.height_zones &&
                      !placing &&
                      tool === 'select' &&
                      !disabled &&
                      !e.locked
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
                    {e.height_zones ? (
                      <ZonePlan entity={e} origin={origin} scale={scale} />
                    ) : e.cad_instance && e.geometry.type === 'point' ? (
                      <CadSymbol
                        entity={e}
                        outline={symbols.bySource
                          .get(definitionKey(e.cad_instance))
                          ?.get(e.cad_instance.definition_id)}
                        active={
                          selected === e.entity_id ||
                          !!focus?.entity_ids.includes(e.entity_id)
                        }
                        scale={scale}
                      />
                    ) : (
                      <PlanShape
                        entity={e}
                        active={
                          selected === e.entity_id ||
                          !!focus?.entity_ids.includes(e.entity_id)
                        }
                        scale={scale}
                      />
                    )}
                  </Group>
                ),
              )}
              {!tracking &&
                !hideBuildings &&
                facade?.active &&
                facade.source && (
                  <Line
                    name="facade-source"
                    points={facade.source.points.flatMap(([x, y]) => [
                      x - origin[0],
                      origin[1] - y,
                    ])}
                    closed
                    fill={facade.current ? '#ffa34077' : '#ab72bd55'}
                    stroke={facade.current ? '#ec6600' : '#73337e'}
                    dash={facade.current ? undefined : [5 / scale, 3 / scale]}
                    strokeWidth={(facade.current ? 1.2 : 2.5) / scale}
                    listening={false}
                  />
                )}
              {!hideBuildings &&
                !tracking &&
                facade?.active &&
                facade.segments.map((s) => {
                  const { piece, band } = s
                  const active = facade.focus === band.band_id
                  const hide = facade.hidden.includes(band.band_id)
                  const point = ([x, y]: XY) => [x - origin[0], origin[1] - y]
                  const color = active
                    ? '#ec6600'
                    : hide
                      ? '#7e7976'
                      : '#006ea1'
                  return (
                    <Group
                      key={piece.piece_id}
                      listening={tool === 'select' && !placing}
                    >
                      <Line
                        name="facade-band"
                        id={piece.piece_id}
                        points={piece.wall.flatMap(point)}
                        stroke={color}
                        dash={hide ? [4 / scale, 3 / scale] : undefined}
                        strokeWidth={(active ? 5 : 3) / scale}
                        hitStrokeWidth={10 / scale}
                        onClick={(ev) => {
                          ev.cancelBubble = true
                          facade.select(s)
                        }}
                        onTap={(ev) => {
                          ev.cancelBubble = true
                          facade.select(s)
                        }}
                      />
                    </Group>
                  )
                })}
              {localGhost && (
                <Group opacity={0.65} listening={false}>
                  <PlanShape entity={localGhost} active scale={scale} />
                </Group>
              )}
              {differences && (
                <AlternativePlanOverlay
                  diff={differences}
                  origin={origin}
                  scale={scale}
                />
              )}
              <Group x={-origin[0]} y={origin[1]}>
                {sun && <SunPlan sun={sun} scale={scale} />}
                {focus?.feature_id ? (
                  <PlanEnvironment focus={focus} scale={scale} />
                ) : (
                  focus?.geometry && (
                    <PlanHighlight geometry={focus.geometry} scale={scale} />
                  )
                )}
              </Group>
            </Group>
          </Layer>
          {walls && tracking && (
            <WallPlan
              w={walls}
              x={ox - pan[0]}
              y={oy - pan[1]}
              pan={pan}
              width={width}
              height={height}
              scale={scale}
              listen={tool === 'select' && !placing}
            />
          )}
          {!tracking && campus?.available && (
            <CampusPlan
              c={campus}
              x={width / 2 - bounds.cx * scale}
              y={height / 2 + bounds.cy * scale}
              width={width}
              height={height}
              scale={scale}
              listen={tool === 'select' && !placing}
            />
          )}
          {landscape?.on && landscape.moving && (
            <Layer>
              <Group
                x={width / 2 - (sceneX + origin[0]) * scale}
                y={height / 2 + (sceneY + origin[1]) * scale}
                scaleX={scale}
                scaleY={scale}
              >
                <TreeMovePlan
                  scale={scale}
                  enabled={tool === 'select' && !placing}
                />
              </Group>
            </Layer>
          )}
        </Stage>
        {!tracking && !study && showCaption && !placing && anchor && guide && (
          <span
            className="map-caption"
            style={{
              left: ox + anchor[0] * scale,
              top: oy - anchor[1] * scale,
            }}
          >
            {objectName(guide)}
          </span>
        )}
        {scaleBar(width, scale)}
        <div className="map-tools">
          <button aria-label="축소" onClick={() => magnify(zoom / 1.25)}>
            −
          </button>
          <button
            aria-label="평면도 전체 보기"
            onClick={() => {
              setFocusId(null)
              setAllExtent(false)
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
        {background && !!bundleIds?.length && backgroundStatus && (
          <span role="status">{backgroundStatus} </span>
        )}
        {symbols.failed && (
          <span role="alert">심벌을 불러오지 못해 삽입점을 표시했습니다. </span>
        )}
        {symbols.limited && (
          <span>표시 한도에 도달한 심벌은 삽입점으로 표시합니다. </span>
        )}
        {guide && locationOnlyFacility(guide) && (
          <span>시설 위치 기호 · 실제 형상 미확인 · </span>
        )}
        {tracking
          ? '색 선은 승인 외벽 투영 · 자주색 점선은 원문 · 주황색은 선택 구간'
          : study
            ? '도면 XY · 외곽 최소점 기준 · 실선을 누르면 원문 확인'
            : placing
              ? '평면도를 클릭해 배치할 위치 선택'
              : guide?.height_zones
                ? '구역·경계 선택 · 청록 실선은 공통선, 주황 점선은 추정 연장, 보라색은 수정선'
                : disabled
                  ? '객체를 눌러 선택 · 휠로 확대 및 축소'
                  : '드래그로 객체 이동 · 휠로 확대 및 축소'}
      </footer>
    </section>
  )
}
