import type { Domain } from '@groundcheck/contracts'
import type { Block, Mark, Survey } from './campusGeometry'

// Drawing names are hints, never evidence of a passable door.
const opening =
  /(?:^|[^a-z])(?:open(?:ing)?|door|entrance|gate)(?:$|[^a-z])|개구|출입|현관|문틀/i
const approach = /접근|보행|진입|(?:^|[-_ ])(?:plan|path|approach)(?:$|[-_ ])/i
const leader = /인출|지시|lead/i
const entry = /출입|현관|입구|출구|진입|entrance|lobby|^exit$/i

export function entryEvidence(
  block: Block,
  base: Survey,
  set: Domain['BuildingLineReview'] | undefined,
) {
  const row = set?.buildings.find((v) => v.entity_id === block.id)
  const source = row?.source
  const sheet = base.drawings.find((s) => s.role === 'base')
  const same = !!(
    sheet &&
    source &&
    set?.scene_revision_id === base.scene_revision_id &&
    set.project_id === base.project_id &&
    source.source_version_id === sheet.source_version_id &&
    source.source_sha256 === sheet.sha256 &&
    source.calibration_id === base.calibration_id &&
    source.matrix.length === base.matrix.length &&
    source.matrix.every((v, i) => v === base.matrix[i])
  )
  const opened = same ? row!.paths.filter((p) => opening.test(p.layer)) : []
  const marks: Mark[] = opened.flatMap((p) =>
    p.edges.map((e) => ({
      id: p.id,
      edge: e.index,
      ink: '#6e4591',
      points: e.points,
    })),
  )
  const exterior = block.strokes.filter(
    (t) =>
      t.role === 'base' &&
      t.relations.some(
        (u) => u.entity_id === block.id && u.distance_m <= 1.0000000001,
      ),
  )
  return {
    source: same ? source : undefined,
    opened,
    marks,
    // A plan hatch can follow the very same path. Keep its id selectable
    // without reporting a second approach or silently discarding the loop.
    plan: exterior.filter((v) => v.kind !== 'HATCH' && approach.test(v.layer)),
    fills: exterior.filter((v) => v.kind === 'HATCH' && approach.test(v.layer)),
    guides: exterior.filter((v) => leader.test(v.layer)),
    names: block.labels.filter((v) => entry.test(v.text)),
    tiles: block.grids.flatMap((g) => g.items),
    passage: block.pilotis,
  }
}
