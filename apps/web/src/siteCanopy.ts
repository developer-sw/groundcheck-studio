import type { Fixture } from './siteModel'

// Project axes come from the placed source. Children are a display assumption
// shared by all zoom levels and the pinned detailed exporter.
export function canopyOf(f?: Fixture) {
  const c = f?.canopy
  return f?.kind === 'pergola' &&
    c?.display === 'assumed' &&
    c.frame &&
    c.members.length
    ? c
    : undefined
}
export function memberTop(f?: Fixture) {
  const c = canopyOf(f)
  return c ? Math.max(...c.members.map((m) => m.centre[2] + m.size[2] / 2)) : 0
}
export function inDetailExport(f: Fixture) {
  return f.kind === 'pergola'
    ? !!canopyOf(f)
    : !f.inside_detail && f.kind !== 'parking' && f.kind !== 'other'
}
