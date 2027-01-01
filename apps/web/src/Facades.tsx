import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useFrame, useThree } from '@react-three/fiber'
import {
  BoxGeometry,
  CanvasTexture,
  Color,
  InstancedMesh,
  Matrix4,
  MeshStandardMaterial,
  OrthographicCamera,
  PlaneGeometry,
} from 'three'
import type { Entity, XY, FacadePart as Component } from './model'
import type { FacadeSegment, FinishOptions, useFacade } from './FacadeWorkspace'

type Inspection = NonNullable<ReturnType<typeof useFacade>>
type Detail = 'district' | 'building' | 'detail'
type Part = {
  matrix: Matrix4
  color: string
  source: FacadeSegment
  kind: Component
}

function partsFor(
  s: FacadeSegment,
  origin: XY,
  lod: Detail,
  opt: FinishOptions,
  list: Part[],
) {
  const { piece: p, band } = s
  const [[ax, ay], [bx, by]] = p.wall
  const width = Math.hypot(bx - ax, by - ay)
  const ux = (bx - ax) / width,
    uy = (by - ay) / width
  const [nx, ny] = p.normal
  const hand = uy * nx - ux * ny > 0 ? 1 : -1
  const h = p.floor_height_m,
    base = p.base_m
  // Normal is checked independently of the winding of the source INSERT.
  // Local +X may be reversed to keep all instance matrices right handed.
  function box(
    kind: Component,
    u: number,
    y: number,
    w: number,
    t: number,
    depth: number,
    back: number,
    color: string,
  ) {
    if (w < 0.001 || t < 0.001) return
    const z = depth / 2 + back
    const matrix = new Matrix4().set(
      hand * ux * w,
      0,
      nx * depth,
      ax - origin[0] + ux * u + nx * z,
      0,
      t,
      0,
      y,
      -hand * uy * w,
      0,
      -ny * depth,
      origin[1] - ay - uy * u - ny * z,
      0,
      0,
      0,
      1,
    )
    list.push({ matrix, color, source: s, kind })
  }
  const near = lod === 'detail',
    far = lod === 'district'
  const head = h * 0.86
  // The CAD bends partition a strip, never a dwelling. The wide unbroken
  // sections have a repeatable display rhythm, derived independently of text.
  const knots = band.breaks_m.length
    ? band.breaks_m
    : [0.225, 0.52, 0.775].map((f) => f * band.source_width_m)
  // Never size a frame from two nearly coincident bend stations. The source
  // stations remain selectable in plan even when the finish cannot fit.
  const stops = [0]
  for (const station of knots) {
    const x = ((station - p.start_m) * width) / (p.end_m - p.start_m)
    if (x - stops[stops.length - 1] >= 0.72 && width - x >= 0.72) stops.push(x)
  }
  stops.push(width)
  const full = (p.floors - s.withheld) * h
  const start = base + s.withheld * h
  const ink = '#293c44',
    metal = '#526468',
    ivory = '#ede9de'
  if (opt.trim) {
    for (const side of [0, width]) {
      box(
        'trim',
        side === 0 ? 0.12 : width - 0.12,
        start + full / 2,
        0.176,
        full,
        0.155,
        0.001,
        '#c5bfb1',
      )
      if (!far)
        box(
          'trim',
          side === 0 ? 0.148 : width - 0.148,
          start + full / 2,
          0.035,
          full,
          0.032,
          0.156,
          ivory,
        )
    }
    box(
      'trim',
      width / 2,
      start + full - 0.09,
      width - 0.04,
      0.18,
      0.217,
      0.001,
      ivory,
    )
  }
  for (let j = 1; j < stops.length; j++) {
    const from = stops[j - 1],
      to = stops[j],
      span = to - from
    const premium = span > 3.05 && h >= 2.4
    const margin = Math.min(span * 0.29, premium ? 0.38 : 0.31)
    const w = span - margin * 2
    const u = from + span / 2
    const sill = h * (premium ? 0.148 : 0.286)
    const clear = head - sill
    if (opt.trim && j > 1) {
      box(
        'trim',
        from,
        start + full / 2,
        0.28,
        full,
        0.15,
        0.001,
        band.breaks_m.length ? '#b4ab9c' : '#b7bfc1',
      )
      if (!far)
        box(
          'trim',
          from - 0.087,
          start + full / 2,
          0.048,
          full,
          0.036,
          0.151,
          '#eee9dc',
        )
    }
    for (let i = s.withheld; i < p.floors; i++) {
      const y = base + h * i,
        center = y + (sill + head) / 2
      if (opt.trim && near) {
        // Recessed joint with a drip edge. All depth is display-only.
        box('trim', u, y + 0.042, span - 0.3, 0.026, 0.009, 0.001, '#847f79')
        box(
          'trim',
          u,
          y + sill / 2 + 0.041,
          w,
          Math.max(0.02, sill - 0.135),
          0.071,
          0.001,
          premium ? '#606e73' : '#d4ccbd',
        )
        box('trim', u, y + sill - 0.055, w + 0.09, 0.064, 0.195, 0.001, ivory)
        box('trim', u, y + head + 0.038, w + 0.16, 0.067, 0.18, 0.001, ivory)
        if (!premium)
          box('trim', u, y + sill * 0.5, w, 0.023, 0.009, 0.073, '#988f81')
      }
      if (opt.glass) {
        const glass = ['#58788a', '#466575', '#69888f', '#3c566b', '#58717b'][
          (i * 7 + j * 3) % 5
        ]
        if (far) {
          box('glass', u, center, w, clear, 0.032, 0.015, glass)
        } else if (!near) {
          box('frame', u, center, w + 0.09, clear + 0.08, 0.04, 0.001, ink)
          box('glass', u, center, w - 0.064, clear - 0.075, 0.03, 0.043, glass)
          const divisions = Math.ceil(w / 1.8)
          for (let k = 1; k < divisions; k++)
            box(
              'frame',
              u + w * (k / divisions - 0.5),
              center,
              0.07,
              clear,
              0.041,
              0.075,
              metal,
            )
        } else {
          box('frame', u, center, w + 0.05, clear + 0.05, 0.025, 0.003, ink)
          const panes = Math.max(1, Math.round(w / 1.38))
          const pane = w / panes
          for (let k = 0; k < panes; k++) {
            const x = from + margin + (k + 0.5) * pane
            const tone =
              (i * 11 + j * 17 + k * 3) % 19 === 3 ? '#a8aaa0' : glass
            box(
              'glass',
              x,
              center,
              pane - 0.052,
              clear - 0.084,
              0.024,
              0.029,
              tone,
            )
            if (k > 0)
              box(
                'frame',
                x - pane / 2,
                center,
                0.05,
                clear,
                0.074,
                0.029,
                metal,
              )
            // Inner gasket, recessed transom and fixed side frame.
            box(
              'frame',
              x,
              center - clear * 0.205,
              pane - 0.054,
              0.032,
              0.041,
              0.054,
              ink,
            )
            box(
              'frame',
              x - pane / 2 + 0.039,
              center,
              0.024,
              clear - 0.08,
              0.03,
              0.054,
              '#344851',
            )
          }
          for (const sign of [-1, 1]) {
            box(
              'frame',
              u + (sign * w) / 2,
              center,
              0.064,
              clear + 0.1,
              0.129,
              0.029,
              ink,
            )
            box(
              'frame',
              u,
              center + (sign * clear) / 2,
              w - 0.064,
              0.074,
              0.103,
              0.029,
              metal,
            )
            box(
              'frame',
              u + sign * (w / 2 + 0.091),
              center,
              0.12,
              clear + 0.04,
              0.169,
              0.002,
              '#dedbd1',
            )
          }
        }
      }
      if (opt.rail && premium && !far) {
        const low = y + sill + 0.05,
          high = Math.min(y + 1.23, center + 0.28)
        const length = w + 0.12
        box(
          'rail',
          u,
          high,
          length,
          near ? 0.058 : 0.084,
          0.066,
          0.296,
          '#435156',
        )
        if (near) {
          box('rail', u, low, length, 0.036, 0.048, 0.305, ink)
          const columns = Math.ceil(length / 0.158)
          for (let k = 0; k <= columns; k++) {
            const post = k % 7 === 0 || k === columns
            const x = u + (k / columns - 0.5) * (length - 0.04)
            box(
              'rail',
              x,
              (high + low) / 2,
              post ? 0.031 : 0.017,
              high - low - 0.035,
              post ? 0.041 : 0.018,
              0.308,
              post ? ink : metal,
            )
          }
        }
        for (const sign of [-1, 1]) {
          const x = u + sign * (length / 2 - 0.023)
          box('rail', x, high, 0.046, 0.048, 0.293, 0.003, '#435156')
          if (near) box('rail', x, low, 0.043, 0.036, 0.302, 0.003, ink)
        }
      }
    }
  }
}

// Glass uses a procedural gradient on each pane, avoiding transparent sorting,
// remote environment maps and a separate material for every window.
function glassMaterial() {
  const mat = new MeshStandardMaterial({ roughness: 0.32, metalness: 0.17 })
  mat.onBeforeCompile = (shader) => {
    shader.vertexShader =
      'varying vec2 paneUv;\n' +
      shader.vertexShader.replace(
        '#include <uv_vertex>',
        '#include <uv_vertex>\npaneUv=uv;',
      )
    shader.fragmentShader =
      'varying vec2 paneUv;\n' +
      shader.fragmentShader.replace(
        '#include <color_fragment>',
        `#include <color_fragment>
    float horizon=smoothstep(.12,.98,paneUv.y+.06*paneUv.x);
    float glint=smoothstep(.72,.87,paneUv.x+.23*paneUv.y)*.085;
    float shade=smoothstep(.0,.095,min(paneUv.y,1.-paneUv.y));
    diffuseColor.rgb *= mix(.43,1.34,horizon) * mix(.72,1.,shade);
    diffuseColor.rgb *= .77+.23*smoothstep(.0,.034,paneUv.x);
    diffuseColor.rgb += vec3(.062,.089,.11)*horizon+glint*vec3(.37,.43,.5);`,
      )
  }
  return mat
}
function Instances({
  parts,
  inspection,
  glass,
  flat,
  passive,
}: {
  parts: Part[]
  inspection: Inspection
  glass: boolean
  flat: boolean
  passive: boolean
}) {
  const mesh = useMemo(() => {
    const m = new InstancedMesh(
      flat ? new PlaneGeometry() : new BoxGeometry(),
      glass ? glassMaterial() : new MeshStandardMaterial({ roughness: 0.78 }),
      parts.length,
    )
    m.name = glass ? 'facade-glass' : 'facade-structure'
    m.userData.facade = parts.map(({ source, kind }) => ({
      band: source.band.band_id,
      entity: source.entity,
      piece: source.piece.piece_id,
      part: kind,
    }))
    parts.forEach((p, i) => m.setMatrixAt(i, p.matrix))
    m.computeBoundingSphere()
    return m
  }, [parts, glass, flat])
  const { invalidate } = useThree()
  const selected = inspection.current?.piece.piece_id
  useLayoutEffect(() => {
    const c = new Color(),
      accent = new Color('#ffac42')
    parts.forEach((p, i) => {
      c.set(p.color)
      if (selected === p.source.piece.piece_id)
        c.lerp(
          accent,
          p.kind === 'glass'
            ? 0.026
            : p.kind === 'trim'
              ? p.matrix.elements[5] > 2
                ? 0.74
                : 0.16
              : 0.064,
        )
      mesh.setColorAt(i, c)
    })
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true
    invalidate()
  }, [parts, mesh, selected, invalidate])
  useLayoutEffect(
    () => () => {
      mesh.dispose()
      mesh.geometry.dispose()
      ;(mesh.material as MeshStandardMaterial).dispose()
    },
    [mesh],
  )
  return (
    <primitive
      object={mesh}
      onClick={
        passive
          ? undefined
          : (ev: import('@react-three/fiber').ThreeEvent<MouseEvent>) => {
              if (ev.delta >= 5 || ev.instanceId === undefined) return
              ev.stopPropagation()
              inspection.select(
                parts[ev.instanceId].source,
                parts[ev.instanceId].kind,
              )
            }
      }
    />
  )
}

export function Facades({
  inspection,
  origin,
  solo,
  passive = false,
}: {
  inspection: Inspection
  origin: XY
  solo?: string
  passive?: boolean
}) {
  const [level, setLevel] = useState<Detail>('district')
  const last = useRef(level)
  useFrame(({ camera }) => {
    if (!(camera instanceof OrthographicCamera)) return
    const z = camera.zoom
    const next =
      z > (last.current === 'detail' ? 12 : 15)
        ? 'detail'
        : z > (last.current === 'district' ? 3.75 : 3.25)
          ? 'building'
          : 'district'
    if (next !== last.current) {
      last.current = next
      setLevel(next)
    }
  })
  const { hidden, options, segments } = inspection
  const parts = useMemo(() => {
    const list: Part[] = []
    for (const s of segments) {
      if ((solo && s.entity !== solo) || hidden.includes(s.band.band_id))
        continue
      partsFor(s, origin, level, options, list)
    }

    // Chunk tall strips for native frustum culling at close range. Keep
    // continuous edge trims out of the floor batches so their bounds stay tight.
    const batches = new Map<string, Part[]>()
    for (const p of list) {
      const m = p.matrix.elements
      let key = p.kind === 'glass' ? 'glass' : 'solid'
      if (level === 'detail') {
        const slice = m[5] > 5 ? 'edge' : Math.floor(m[13] / 15)
        key += ':' + p.source.piece.piece_id + ':' + slice
      }
      if (!batches.has(key)) batches.set(key, [])
      batches.get(key)!.push(p)
    }
    return [...batches]
  }, [segments, hidden, options, level, origin, solo])
  return (
    <group name="facade-preview" userData={{ lod: level }}>
      {parts.map(([key, batch]) => (
        <Instances
          key={key}
          parts={batch}
          glass={key.startsWith('glass')}
          flat={level === 'district'}
          inspection={inspection}
          passive={passive}
        />
      ))}
    </group>
  )
}
export function ContactShadows({
  entities,
  origin,
  landscaped,
}: {
  entities: Entity[]
  origin: XY
  landscaped?: boolean
}) {
  const texture = useMemo(() => {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 2048
    const ctx = canvas.getContext('2d')!
    ctx.fillStyle = '#45566a'
    const scale = canvas.width / 560
    for (const e of entities) {
      if (e.geometry.type !== 'polygon' || e.kind !== 'building') continue
      ctx.beginPath()
      for (const r of e.geometry.rings) {
        r.forEach(([x, y], i) => {
          const u = (x - origin[0] + 280) * scale,
            v = (origin[1] - y + 280) * scale
          if (i === 0) ctx.moveTo(u, v)
          else ctx.lineTo(u, v)
        })
        ctx.closePath()
      }
      ctx.shadowColor = '#30404f'
      ctx.shadowBlur = 27
      ctx.shadowOffsetX = 10
      ctx.shadowOffsetY = -11
      ctx.fill('evenodd')
      ctx.shadowBlur = 7
      ctx.shadowOffsetX = 2
      ctx.shadowOffsetY = -2
      ctx.fill('evenodd')
    }
    return new CanvasTexture(canvas)
  }, [entities, origin])
  useLayoutEffect(() => () => texture.dispose(), [texture])
  return (
    <mesh
      rotation-x={-Math.PI / 2}
      position={[0, landscaped ? -0.003 : -0.025, 0]}
      raycast={() => {}}
    >
      <planeGeometry args={[560, 560]} />
      <meshBasicMaterial
        map={texture}
        transparent
        opacity={0.36}
        depthWrite={false}
      />
    </mesh>
  )
}
