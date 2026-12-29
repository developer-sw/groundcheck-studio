import type { Domain } from '@groundcheck/contracts'

type Placement = {
  source: string
  reader: 3 | 5
  transform: number[]
  primary: boolean
}
type Bundle = Domain['CadBundle']

function compose(a: number[], b: number[]) {
  return [
    a[0] * b[0] + a[1] * b[3],
    a[0] * b[1] + a[1] * b[4],
    a[0] * b[2] + a[1] * b[5] + a[2],
    a[3] * b[0] + a[4] * b[3],
    a[3] * b[1] + a[4] * b[4],
    a[3] * b[2] + a[4] * b[5] + a[5],
  ]
}

export function placements(bundles: Bundle[]) {
  const result = new Map<string, Placement>()
  const conflicting = new Set<string>()
  let limited = false
  let pendingRegistration = false
  for (const bundle of bundles) {
    const model = bundle.placements.filter((p) => p.space === 'model')
    pendingRegistration ||= model.some((p) => p.status !== 'resolved')
    const children = new Set(model.map((p) => p.target_source_version_id))
    const roots = bundle.drawings.filter(
      (d) => !children.has(d.source_version_id),
    )
    let visits = 0
    const edges = new Map<string, typeof model>()
    for (const ref of model) {
      const key = ref.owner_source_version_id
      if (!edges.has(key)) edges.set(key, [])
      edges.get(key)!.push(ref)
    }
    function visit(owner: string, ancestors: Set<string>, parent?: Placement) {
      if (ancestors.has(owner) || ancestors.size >= 16 || visits >= 30000) {
        limited = true
        return
      }
      const path = new Set(ancestors).add(owner)
      for (const ref of edges.get(owner) ?? []) {
        if (
          ref.status !== 'resolved' ||
          !ref.target_source_version_id ||
          !ref.display_transform ||
          (parent && ref.xref_mode === 'overlay')
        )
          continue
        if (++visits > 30000) {
          limited = true
          return
        }
        const source = ref.target_source_version_id,
          m = ref.transform
        const t = parent
          ? compose(parent.transform, [m[0], m[4], m[12], m[1], m[5], m[13]])
          : ref.display_transform
        // Independent fits of the same common background can differ by floating point
        // roundoff. Compare composed project placements, not the owner-specific native matrices.
        const displayKey = t.map((x, i) => {
          const precision = i === 2 || i === 5 ? 1e-10 : 1e-15
          return Math.round(x / precision) * precision
        })
        const key = JSON.stringify([source, displayKey])
        const placement = {
          source,
          reader: bundle.reader_versions?.[source] ?? (3 as const),
          transform: t,
          primary: (parent?.primary ?? true) && !ref.calibration_version_id,
        }
        const prior = result.get(key)
        if (prior && prior.reader !== placement.reader) {
          conflicting.add(key)
          result.delete(key)
        } else if (!conflicting.has(key) && (!prior || placement.primary)) {
          result.set(key, placement)
        }
        visit(source, path, placement)
      }
    }
    for (const r of roots) visit(r.source_version_id, new Set())
  }
  return {
    items: [...result.values()],
    limited,
    pendingRegistration,
    editionConflict: conflicting.size > 0,
  }
}
