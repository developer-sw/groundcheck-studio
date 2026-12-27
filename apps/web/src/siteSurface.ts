import { useMemo } from 'react'
import {
  keyOf,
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
const cache = new WeakMap<Site, Map<string, ReturnType<typeof paint>>>()
export function useSurface(
  site: Site,
  raw: boolean,
  levels: boolean,
  focus?: Focus,
) {
  return useMemo(() => {
    const key = String(raw) + levels + (focus ? JSON.stringify(focus) : '')
    const surfaces = cache.get(site) ?? new Map()
    if (!surfaces.has(key)) {
      // Avoid retaining an atlas for every possible layer combination.
      if (surfaces.size >= 2) surfaces.delete(surfaces.keys().next().value!)
      surfaces.set(key, paint(site, raw, levels, focus))
      cache.set(site, surfaces)
    }
    return surfaces.get(key)!
  }, [site, raw, levels, focus])
}
function paint(
  { layers: l }: Site,
  raw: boolean,
  levels: boolean,
  focus?: Focus,
) {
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
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = focus ? 2048 : 3072
  const ctx = canvas.getContext('2d')!
  const scale = canvas.width / span
  const left = (focus ?? extent).cx - span / 2,
    top = (focus ?? extent).cy + span / 2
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
  for (const a of areas) {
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
  for (const l1 of l.lines)
    line(l1.points, raw ? '#3e5758' : '#6260548a', raw ? 0.12 : 0.095)
  for (const f of l.fixtures)
    for (const pts of f.lines)
      line(
        pts,
        raw ? '#426275' : f.kind === 'parking' ? '#fff9eb' : '#6e5239',
        f.kind === 'parking' ? 0.115 : 0.095,
      )
  if (!raw)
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
  if (levels)
    for (const v of l.levels) {
      ctx.save()
      ctx.translate(...v.xy)
      ctx.scale(1, -1)
      ctx.font = 'bold 2.15px sans-serif'
      ctx.lineWidth = 0.48
      ctx.strokeStyle = 'white'
      ctx.strokeText(v.label, 0, 0)
      ctx.fillStyle = v.inside ? '#9e4815' : '#576b76'
      ctx.fillText(v.label, 0, 0)
      ctx.restore()
    }
  return { canvas, span, left, top }
}
