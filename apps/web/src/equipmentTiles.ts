import type { XY } from './model'

// A path can be extremely dense even when its footprint on the plan is tiny.
// Reuse a native-resolution raster only at the exact tile-local transform.
// Picking, traces, labels and the source geometry never read these pixels.
type Stamp = {
  paint: object
  key: string
  image: HTMLCanvasElement
}
type Context = CanvasRenderingContext2D

// Per mounted plan. Bound the number of backing stores as well as their area.
const pixels = 4 * 1024 * 1024
const slots = 64

// Konva scales mouse deltas by the ratio of the fractional CSS width to
// clientWidth. Even a one-pixel pan can otherwise invalidate every tile.
// Only the moving viewport follows the device lattice. End with Konva's
// exact position, including any subpixel remainder. Never snap geometry.
export function planDrag(origin: XY, ratio: number) {
  let last = origin
  const align = (x: number, start: number) =>
    start + Math.round((x - start) * ratio) / ratio
  return {
    move(position: XY): XY {
      last = position
      return [align(position[0], origin[0]), align(position[1], origin[1])]
    },
    end: () => last,
  }
}

export function equipmentTiles() {
  const recent: Stamp[] = []
  let used = 0
  return function stamp(
    target: Context,
    paint: object,
    box: readonly number[],
    scale: number,
    draw: (ctx: Context) => void,
  ) {
    if (
      !target.canvas?.ownerDocument ||
      target.globalAlpha !== 1 ||
      target.globalCompositeOperation !== 'source-over'
    )
      return draw(target)
    const { a, b, c, d, e, f } = target.getTransform()
    if (b || c || a <= 0 || d <= 0) return draw(target)
    // Device-pixel margin for the widest stroke, round joins and AA.
    const pad = 2 + Math.ceil(Math.max(a, d) / scale)
    const left = Math.floor(a * box[0] + e) - pad
    const top = Math.floor(f - d * box[3]) - pad
    const w = Math.ceil(a * box[2] + e) + pad - left
    const h = Math.ceil(f - d * box[1]) + pad - top
    if (!(w > 0 && h > 0 && w <= 1024 && h <= 1024)) return draw(target)
    // Panning by integral device pixels moves the blit, not the strokes in
    // the tile. Keep the full subpixel phase (including fractional DPR).
    const tx = e - left
    const ty = f - top
    const key = [scale, a, d, tx, ty, w, h].join('/')
    const i = recent.findIndex((v) => v.paint === paint && v.key === key)
    let tile = i < 0 ? undefined : recent.splice(i, 1)[0]
    if (!tile) {
      const image = target.canvas.ownerDocument.createElement('canvas')
      image.width = w
      image.height = h
      const ctx = image.getContext('2d')
      if (!ctx) return draw(target)
      image.addEventListener('contextlost', () => {
        const i = recent.findIndex((v) => v.image === image)
        if (i < 0) return
        recent.splice(i, 1)
        used -= w * h
      })
      ctx.setTransform(a, 0, 0, d, tx, ty)
      draw(ctx)
      tile = { paint, key, image }
      used += w * h
    }
    recent.push(tile)
    while (recent.length > slots || used > pixels) {
      const { image } = recent.shift()!
      used -= image.width * image.height
      image.width = image.height = 0
    }
    target.save()
    target.resetTransform()
    target.drawImage(tile.image, left, top)
    target.restore()
  }
}
