import { useLayoutEffect } from 'react'
import {
  keyOf,
  areaLayer,
  fixtureLayer,
  type SiteLayer,
  limits,
  palette,
  radius,
  type Site,
  type Focus,
} from './siteModel'
import type { XY } from './model'

const order = [
  'site',
  'paving',
  'artificial',
  'natural',
  'water',
  'shrub',
  'groundcover',
  'detail',
]

// Hold the two genuinely different drawings per viewport, scoped to the
// mounted workspace (not the lifetime of a Site in the query cache).
type Backdrop = { raster?: HTMLCanvasElement; extent?: string }

// The full and close views each own at most one unlabelled base. Never draw
// tree shadows or toggle labels on that base. Each revision composites a
// separate image, so changing the camera cannot alter an archived drawing.
export function surfaceView(
  site: Site,
  focus?: Focus,
  base?: Backdrop,
  layer?: SiteLayer,
) {
  const drawings = new Map<boolean, ReturnType<typeof paint>>()
  return (raw: boolean) => {
    let drawing = drawings.get(raw)
    if (!drawing) {
      drawing = paint(site, raw, focus, undefined, base, layer)
      drawings.set(raw, drawing)
    }
    return drawing
  }
}

export function useSurface(
  view: ReturnType<typeof surfaceView>,
  raw: boolean,
  levels: boolean,
) {
  const surface = view(raw)
  const annotated = levels && surface.hasLabels
  // React may discard a render. Do not mutate the committed image until
  // layout, and apply a change only once across the two renderer roots.
  useLayoutEffect(() => surface.annotate(annotated), [surface, annotated])
  return { ...surface, annotated }
}

type Label = Site['layers']['levels'][number]
function labels(ctx: CanvasRenderingContext2D, values: Label[]) {
  const font = 'bold 2.15px sans-serif'
  const stroke = 0.48
  const { a: scale, e, f } = ctx.getTransform()
  let restore: (() => void)[] | undefined
  let enabled = false
  // Work in integer texels, including the outline and the rasterizer fringe.
  // Save every patch before drawing any text, even for overlapping labels.
  function patches() {
    const source = ctx.canvas
    ctx.font = font
    const result: (() => void)[] = []
    let bytes = 0
    for (const { xy, label } of values) {
      const m = ctx.measureText(label)
      // Small CAD fonts can report rounded ink metrics in unscaled units.
      // Reserve one full source pixel on either side before magnification.
      const pad = scale * (stroke / 2 + 1) + 3
      const x = e + scale * xy[0],
        y = f - scale * xy[1]
      const left = Math.max(
        0,
        Math.floor(x - scale * m.actualBoundingBoxLeft - pad),
      )
      const top = Math.max(
        0,
        Math.floor(y - scale * m.actualBoundingBoxAscent - pad),
      )
      const width =
        Math.min(
          source.width,
          Math.ceil(
            x + scale * Math.max(m.width, m.actualBoundingBoxRight) + pad,
          ),
        ) - left
      const height =
        Math.min(
          source.height,
          Math.ceil(y + scale * m.actualBoundingBoxDescent + pad),
        ) - top
      if (width <= 0 || height <= 0) continue
      bytes += width * height * 4
      if (result.length >= 128 || bytes > 2 * 1024 * 1024) return
      const patch = document.createElement('canvas')
      patch.width = width
      patch.height = height
      patch
        .getContext('2d')!
        .drawImage(source, left, top, width, height, 0, 0, width, height)
      result.push(() => {
        ctx.clearRect(left, top, width, height)
        ctx.drawImage(patch, left, top)
      })
    }
    return result
  }
  return {
    hasLabels: values.length > 0,
    annotate(show: boolean, redraw: () => void) {
      if (enabled === show) return
      enabled = show
      ctx.save()
      if (show) {
        restore ??= patches()
        for (const v of values) {
          ctx.save()
          ctx.translate(...v.xy)
          ctx.scale(1, -1)
          ctx.font = font
          ctx.lineWidth = stroke
          ctx.strokeStyle = 'white'
          ctx.strokeText(v.label, 0, 0)
          ctx.fillStyle = v.inside ? '#9e4815' : '#576b76'
          ctx.fillText(v.label, 0, 0)
          ctx.restore()
        }
      } else if (restore) {
        ctx.resetTransform()
        for (const undo of restore) undo()
      } else {
        // Very dense annotation sheets: keep memory bounded and fall back to
        // the original vector paint on removal instead of saving the atlas.
        redraw()
      }
      ctx.restore()
    },
  }
}
function paint(
  site: Site,
  raw: boolean,
  focus?: Focus,
  target?: HTMLCanvasElement,
  base?: Backdrop,
  layer?: SiteLayer,
) {
  const l = site.layers
  const outer = l.areas.find((a) => a.kind === 'site')
  const points = [
    ...(outer?.polygons.flat(2) ?? []),
    ...l.trees.map((t) => t.xy),
    ...l.areas
      .filter((a) => a.kind === 'natural' || a.kind === 'artificial')
      .flatMap((a) => a.polygons.flat(2)),
  ]
  const extent = limits(points.length ? points : [[0, 0]])
  const span = focus
    ? Math.max(focus.width, focus.height) * 2.8
    : Math.max(32, extent.width, extent.height) + 12
  const canvas = target ?? document.createElement('canvas')
  canvas.width = canvas.height = focus ? 2048 : 3072
  // Both views sample this offscreen tile. Deferring its clipped paint to the
  // GPU can block the next WebGL upload for seconds on a dense close-up.
  // Hint at a readback-friendly backing store only for those tiles. Keep the
  // same stroke commands, resolution and vector pick geometry in either case.
  const backing: CanvasRenderingContext2DSettings = focus
    ? { willReadFrequently: true }
    : {}
  const ctx = canvas.getContext('2d', backing)!
  const scale = canvas.width / span
  const left = (focus ?? extent).cx - span / 2,
    top = (focus ?? extent).cy + span / 2
  const frame = JSON.stringify([canvas.width, span, left, top])
  const reusable = !raw && !layer && base
  const existing = reusable && base.extent === frame && base.raster
  if (existing) {
    ctx.drawImage(existing, 0, 0)
  } else {
    paintGround(
      ctx,
      layer
        ? {
            ...l,
            lines: [],
            areas: l.areas.filter(
              (a) => a.kind === 'site' || areaLayer(a) === layer,
            ),
            fixtures: l.fixtures.filter((f) => fixtureLayer(f) === layer),
          }
        : l,
      raw,
      scale,
      left,
      top,
      span,
    )
    if (reusable) {
      const raster = document.createElement('canvas')
      raster.width = raster.height = canvas.width
      raster.getContext('2d', backing)!.drawImage(canvas, 0, 0)
      base.raster = raster
      base.extent = frame
    }
  }
  ctx.setTransform(scale, 0, 0, -scale, -left * scale, top * scale)
  if (!raw && (!layer || layer === 'tree'))
    for (const t of l.trees) {
      const r = radius(t)
      if (!r) continue
      const x = t.xy[0] + r * 0.43,
        y = t.xy[1] + r * 0.3
      const g = ctx.createRadialGradient(x, y, 0, x, y, r * 1.45)
      g.addColorStop(0, '#1a380aa3')
      g.addColorStop(0.72, '#152f1a55')
      g.addColorStop(1, '#16291d00')
      ctx.fillStyle = g
      ctx.fillRect(x - r * 1.5, y - r * 1.5, r * 3, r * 3)
    }
  const labelLayer = labels(ctx, l.levels)
  return {
    canvas,
    span,
    left,
    top,
    hasLabels: labelLayer.hasLabels,
    annotate(on: boolean) {
      labelLayer.annotate(on, () => {
        paint(site, raw, focus, canvas, base, layer)
      })
    },
  }
}

function paintGround(
  ctx: CanvasRenderingContext2D,
  l: Site['layers'],
  raw: boolean,
  scale: number,
  left: number,
  top: number,
  span: number,
) {
  const outer = l.areas.find((a) => a.kind === 'site')
  ctx.setTransform(scale, 0, 0, -scale, -left * scale, top * scale)
  ctx.lineJoin = 'round'
  ctx.lineCap = 'round'
  function path(points: XY[], closed = false) {
    points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)))
    if (closed) ctx.closePath()
  }
  function line(points: XY[], color: string, width: number) {
    ctx.beginPath()
    path(points)
    ctx.strokeStyle = color
    ctx.lineWidth = width
    ctx.stroke()
  }
  if (!outer) {
    ctx.fillStyle = raw ? '#faf9f3' : '#d2d0bd'
    ctx.fillRect(left, top - span, span, span)
  }
  const areas = [...l.areas].sort(
    (a, b) => order.indexOf(a.kind) - order.indexOf(b.kind),
  )
  const vectors = new Set(l.annex?.surfaces?.faces.map((f) => f.path))
  for (const a of areas) {
    if (a.drawing === 'base' && vectors.has(a.path)) continue
    for (const poly of a.polygons) {
      if (!poly[0]?.length) continue
      const bb = limits(poly[0])
      if (
        bb.cx + bb.width / 2 < left ||
        bb.cx - bb.width / 2 > left + span ||
        bb.cy - bb.height / 2 > top ||
        bb.cy + bb.height / 2 < top - span
      )
        continue
      ctx.save()
      ctx.beginPath()
      for (const ring of poly) path(ring, true)
      if (a.kind !== 'detail') {
        ctx.fillStyle = raw
          ? a.kind === 'site'
            ? '#f8f7ef'
            : '#ffffffad'
          : palette[a.kind]
        ctx.fill('evenodd')
      }
      ctx.strokeStyle = raw
        ? '#4c6665'
        : a.kind === 'water'
          ? '#e4f3eb'
          : a.kind === 'detail'
            ? '#997454'
            : '#727d5959'
      ctx.lineWidth = a.kind === 'water' ? 0.32 : 0.12
      if (a.kind === 'detail') ctx.setLineDash([0.65, 0.32])
      ctx.stroke()
      if (!raw && a.kind !== 'detail') {
        ctx.clip('evenodd')
        const b = bb,
          x0 = b.cx - b.width / 2,
          x1 = x0 + b.width,
          y0 = b.cy - b.height / 2,
          y1 = y0 + b.height
        let seed = keyOf(a.path)
        const random = () =>
          (seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296
        if (a.kind === 'water') {
          const wash = ctx.createLinearGradient(x0, y0, x1, y1)
          wash.addColorStop(0, '#368a95')
          wash.addColorStop(1, '#84cdbc')
          ctx.fillStyle = wash
          ctx.fillRect(x0, y0, x1 - x0, y1 - y0)
          for (let j = 0; j < Math.min(2500, b.width * b.height * 1.6); j++) {
            const x = x0 + random() * b.width,
              y = y0 + random() * b.height
            line(
              [
                [x, y],
                [x + 0.18, y + 0.03],
                [x + 0.28 + random() * 0.7, y - 0.015],
              ],
              '#effffb6d',
              0.068,
            )
          }
        } else if (a.kind === 'paving') {
          for (let k = 0; k < Math.min(2000, b.width / 0.8); k++) {
            const x = x0 + k * 0.8
            line(
              [
                [x, y0],
                [x, y1],
              ],
              '#6c554329',
              0.04,
            )
          }
          for (let k = 0; k < Math.min(2000, b.height / 0.5); k++) {
            const y = y0 + k * 0.5
            line(
              [
                [x0, y],
                [x1, y],
              ],
              '#6c554329',
              0.04,
            )
          }
        } else if (
          a.kind === 'natural' ||
          a.kind === 'artificial' ||
          a.kind === 'shrub' ||
          a.kind === 'groundcover'
        ) {
          const bed = a.kind === 'shrub' || a.kind === 'groundcover'
          const swatch =
            a.kind === 'groundcover'
              ? ['#e8c193', '#f9ead4', '#c7ce75', '#818d3d']
              : bed
                ? ['#467647', '#598f52', '#8bab50', '#a7b663']
                : ['#f3eda336', '#4f873326']
          for (
            let j = 0;
            j < Math.min(15000, b.width * b.height * (bed ? 12 : 1.25));
            j++
          ) {
            ctx.beginPath()
            ctx.arc(
              x0 + random() * b.width,
              y0 + random() * b.height,
              0.07 + random() * (bed ? 0.22 : 0.34),
              0,
              Math.PI * 2,
            )
            ctx.fillStyle = swatch[Math.floor(random() * swatch.length)]
            ctx.fill()
          }
        }
      }
      ctx.restore()
    }
  }
  const splits = new Map(
    l.annex?.street?.sources.map((s) => [s.source.handle, s.remainder]),
  )
  for (const i of l.annex?.items ?? [])
    if (i.drawing === 'base' && !i.label && splits.has(i.path))
      splits.set(i.path, [])
  for (const p of l.annex?.routes?.paths ?? []) splits.set(p.path, [])
  for (const h of l.annex?.routes?.aliases ?? []) splits.set(h, [])
  for (const l1 of l.lines)
    for (const part of splits.get(l1.path) ?? [l1.points])
      line(part, raw ? '#3e5758' : '#6260548a', raw ? 0.12 : 0.095)
  const covered = new Set(l.annex?.surfaces?.fixture_paths)
  for (const f of l.fixtures) {
    if (covered.has(f.path)) continue
    if (f.kind === 'play' || f.kind === 'exercise') continue
    for (const pts of f.lines)
      line(
        pts,
        raw ? '#426275' : f.kind === 'parking' ? '#fff9eb' : '#6e5239',
        f.kind === 'parking' ? 0.115 : 0.095,
      )
  }
}
