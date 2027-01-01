import type { MouseEvent, PointerEvent } from 'react'

// R3F click.delta only compares the two endpoints. Orbiting out and back
// can end on the starting pixel. Keep the full gesture out of picking,
// without cancelling pointer movement or a later independent click.
export function orbitGesture() {
  let start: { x: number; y: number; id: number } | undefined
  let dragged = false
  const move = (e: PointerEvent) => {
    if (start?.id === e.pointerId && !dragged)
      dragged = Math.hypot(e.clientX - start.x, e.clientY - start.y) >= 5
  }
  return {
    onPointerDownCapture(e: PointerEvent) {
      if (!e.isPrimary) {
        dragged = true
        return
      }
      start = { x: e.clientX, y: e.clientY, id: e.pointerId }
      dragged = false
    },
    onPointerMoveCapture: move,
    onPointerUpCapture(e: PointerEvent) {
      move(e)
      if (start?.id === e.pointerId) start = undefined
    },
    onPointerCancelCapture() {
      start = undefined
      dragged = true
    },
    onClickCapture(e: MouseEvent) {
      if (e.detail && dragged) e.stopPropagation()
      dragged = false
    },
  }
}
