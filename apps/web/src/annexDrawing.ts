import type { Domain } from '@groundcheck/contracts'
import type { XY } from './model'
import type { Item, Site } from './siteModel'

export type RecordInk = Domain['AnnexItem']
export type Caption = Domain['AnnexText']

export const shade: Record<RecordInk['category'], string> = {
  outline: '#603819',
  open: '#543e31',
  rim: '#b27341',
  axis: '#875970',
  hatch: '#b37b43',
  plant: '#126d66',
  approach: '#385e70',
  label: '#412a16',
  enclosure: '#553823',
  flank: '#776044',
  direction: '#963500',
  repeat: '#295b77',
  diagonal: '#ae643d',
  detail: '#664120',
  placed: '#394e5b',
}
export const inkWidth = (a: RecordInk) =>
  a.category === 'outline' ||
  a.category === 'open' ||
  a.category === 'enclosure' ||
  a.category === 'direction'
    ? 1.9
    : a.category === 'hatch'
      ? 0.85
      : 1.1

export function captionBox(note: Caption) {
  const q = note.extent.length ? note.extent : note.approximate_bounds
  if (q.length < 4) return
  const [a, b, , d] = q
  const width = Math.hypot(b[0] - a[0], b[1] - a[1])
  const height = Math.hypot(d[0] - a[0], d[1] - a[1])
  if (!width || !height) return
  return {
    center: [(a[0] + q[2][0]) / 2, (a[1] + q[2][1]) / 2] as XY,
    width,
    height,
    angle: Math.atan2(b[1] - a[1], b[0] - a[0]),
  }
}

export function annexBasis(site: Site) {
  return [
    site.scene_revision_id,
    site.review_context_id,
    site.binding_sha256,
    site.comparison_only,
    site.layers.annex?.edition,
  ].join(':')
}

import { searchStreet } from './siteStreet.ts'
export function annexSearch(items: Item[], search: string) {
  const q = search.trim().toLowerCase()
  if (!q) return []
  const matched = items.filter((i) =>
    [
      i.label,
      i.path,
      i.tree?.spec,
      i.surface?.pattern,
      i.route?.source.layer,
      i.route?.source.kind,
      i.route?.links.map((l) => l.relation).join(' '),
      i.route && i.id,
      i.surface?.rings[0].layer,
      i.tree?.block,
      i.annex && i.id,
      i.annex?.source.layer,
      searchStreet(i.street),
      i.equipment?.unit.caption?.label,
      i.equipment?.unit.zone,
      i.equipment?.unit.labels.map((n) => n.text).join(' '),
    ].some((t) => t?.toLowerCase().includes(q)),
  )
  // Respect handle-only shortcuts even when a parent has many children.
  const score = (i: Item) =>
    i.id.toLowerCase() === q || i.path.toLowerCase() === q
      ? -3
      : i.route?.role === 'road' && i.label.includes(q)
        ? -2.5
        : i.annex?.source.handle.toLowerCase() === q
          ? -2
          : i.annex?.label?.text.trim().toLowerCase() === q
            ? -1.5
            : i.annex?.title.includes(search.trim()) &&
                i.annex.category === 'outline'
              ? -1
              : 0
  return matched.sort((a, b) => score(a) - score(b)).slice(0, 14)
}
