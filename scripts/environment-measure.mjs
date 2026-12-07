import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'

// Independent fixture calculation from the immutable PostGIS scene manifest.
export function independentlyMeasure(project, revision, contextId = '') {
  const sql = `
    WITH obj AS (
      SELECT s.entity_id AS id,e.shape AS g,e.attributes AS a
      FROM scene_entities s JOIN entity_versions e USING(project_id,entity_id,version_id)
      WHERE s.project_id=:'pid' AND s.scene_revision_id=:'rev'
    ), prop AS (
      SELECT id,p->>'key' AS key,(p->>'value')::float8 AS value FROM obj
      CROSS JOIN LATERAL jsonb_array_elements(a->'properties') p
      WHERE p->>'state'='known' AND p->>'unit'='m'
    ), cut AS (
      SELECT ST_MakeLine(ST_Point(ST_X(mid),ST_Y(mid)-20),ST_Point(ST_X(mid),ST_Y(mid)+20)) AS g
      FROM (SELECT ST_LineInterpolatePoint(g,0.5) AS mid FROM obj WHERE id='path_walk') s
    ), strips AS (
      SELECT (ST_Dump(ST_CollectionExtract(ST_Intersection(c.g,ST_Difference(s.g,o.g)),2))).geom AS g
      FROM cut c,obj s,obj o WHERE s.id='surface_walk' AND o.id='obstacle_edge'
    ), survey AS (
      SELECT a.g AS pa,b.g AS pb,c.g AS pc,ST_Distance(a.g,b.g) AS run,
             (a.a->'vertical'->>'z_min_m')::float8 AS za,
             (b.a->'vertical'->>'z_min_m')::float8 AS zb,
             (c.a->'vertical'->>'z_min_m')::float8 AS zc
      FROM obj a,obj b,obj c WHERE a.id='level_a' AND b.id='level_b' AND c.id='level_c'
    ), profile_id AS (
      SELECT MIN(analysis_profile_version_id) AS id FROM contexts
      WHERE project_id=:'pid' AND scene_revision_id=:'rev'
        AND (:'ctx'='' OR review_context_id=:'ctx')
      HAVING COUNT(DISTINCT analysis_profile_version_id)=1
    ), depth_cap AS (
      SELECT MIN((cap->>'max_soil_depth_m')::float8) AS maximum FROM profile_id v
      JOIN analysis_profiles p ON p.id=v.id AND p.project_id=:'pid'
      CROSS JOIN LATERAL jsonb_array_elements(p.document->'slab_limits') cap
      JOIN obj slab ON slab.id=cap->>'zone_entity_id'
      JOIN obj tree ON tree.id='tree_sample' AND ST_Covers(slab.g,tree.g)
    ), measures AS (
      SELECT (SELECT value FROM prop WHERE id='path_walk' AND key='width_m') AS design_width,
        COALESCE((SELECT MAX(ST_Length(g)) FROM strips),0) AS effective_width,
        (SELECT value FROM prop WHERE id='pole' AND key='height_m') AS height,
        (SELECT p.value FROM prop p JOIN obj bed ON bed.id=p.id JOIN obj tree ON tree.id='tree_sample'
         WHERE p.key='soil_depth_m' AND ST_Covers(bed.g,tree.g)) AS soil,
        (SELECT maximum FROM depth_cap) AS slab_limit,
        (SELECT value FROM prop WHERE id='tree_sample' AND key='rootball_depth_m') AS rootball,
        (SELECT ST_Covers(g,pa) AND ST_Covers(g,pb) AND ST_Covers(g,pc) FROM obj WHERE id='grade') AS valid_facet,
        survey.* FROM survey
    ) SELECT jsonb_build_object(
      'designWidth',design_width,'effectiveWidth',effective_width,'poleHeight',height,
      'shadow45',height/tan(radians(45)),'soilDepth',soil,'rootballDepth',rootball,
      'slabDepthLimit',slab_limit,'effectiveSoilDepth',LEAST(soil,slab_limit),
      'groundRun',run,'drop',za-zb,'slopePct',100*(za-zb)/NULLIF(run,0),
      'downhill',jsonb_build_array((ST_X(pb)-ST_X(pa))/run,(ST_Y(pb)-ST_Y(pa))/run),
      'start',jsonb_build_array(ST_X(pa),ST_Y(pa),za),'end',jsonb_build_array(ST_X(pb),ST_Y(pb),zb),
      'flatEdge',abs(zb-zc)<1e-9,'rightAngle',abs((ST_X(pb)-ST_X(pa))*(ST_X(pc)-ST_X(pb))+
                       (ST_Y(pb)-ST_Y(pa))*(ST_Y(pc)-ST_Y(pb)))<1e-9,
      'validFacet',valid_facet) FROM measures;
  `
  const result = JSON.parse(
    execFileSync(
      'docker',
      [
        'compose',
        'exec',
        '-T',
        'db',
        'psql',
        '-XAt',
        '-U',
        'groundcheck',
        '-d',
        'groundcheck',
        '-v',
        'ON_ERROR_STOP=1',
        '-v',
        'pid=' + project,
        '-v',
        'rev=' + revision,
        '-v',
        'ctx=' + contextId,
        '-f',
        '-',
      ],
      { input: sql, encoding: 'utf8' },
    ),
  )
  assert.ok(
    result.flatEdge && result.rightAngle && result.validFacet,
    'Survey B–C must be level and orthogonal to A–B inside the fixture facet.',
  )
  for (const key of [
    'designWidth',
    'effectiveWidth',
    'poleHeight',
    'shadow45',
    'slopePct',
    'groundRun',
    'soilDepth',
    'slabDepthLimit',
    'effectiveSoilDepth',
    'rootballDepth',
  ])
    assert.ok(Number.isFinite(result[key]), 'Missing registered measure ' + key)
  return result
}

export async function changeStudy(api, project, branch, ctx) {
  const scene = await api('GET', '/scenes/' + ctx.scene_revision_id)
  assert.equal(scene.project_id, project)
  assert.equal(scene.synthetic, true)
  assert.equal(scene.scene_revision_id, branch.head_revision_id)
  assert.equal(ctx.review_context_id, branch.active_review_context_id)
  const find = (id) => {
    const e = scene.entities.find((i) => i.entity_id === id)
    assert.ok(e, id)
    return e
  }
  const pole = find('pole'),
    edge = find('obstacle_edge'),
    a = find('level_a'),
    grade = find('grade')
  const height = pole.properties.find((p) => p.key === 'height_m')
  assert.equal(height.value, 5)
  assert.deepEqual(a.geometry.coordinates, [0, 10])
  const ring = grade.geometry.rings[0]
  assert.deepEqual(ring, [
    [0, 10],
    [10, 10],
    [10, 16],
    [0, 10],
  ])
  assert.deepEqual(edge.geometry.rings[0], [
    [4, 0.5],
    [6, 0.5],
    [6, 0.9],
    [4, 0.9],
    [4, 0.5],
  ])
  const commands = [
    {
      type: 'set_property',
      entity_id: 'pole',
      property: { ...height, value: 7, evidence_ids: [] },
    },
    {
      type: 'translate_entity',
      entity_id: 'obstacle_edge',
      delta_m: [0, 1.2, 0],
    },
    { type: 'translate_entity', entity_id: 'level_a', delta_m: [2, 0, 0] },
    {
      type: 'replace_geometry',
      entity_id: 'grade',
      geometry: {
        type: 'polygon',
        rings: [ring.map((p) => (p[0] === 0 && p[1] === 10 ? [2, 10] : p))],
      },
    },
  ].map((c) => ({ ...c, requirement_ids: [] }))
  const change = await api('POST', '/change-sets', {
    project_id: project,
    change_set_id: randomUUID(),
    branch_id: 'branch_main',
    origin: 'manual',
    base_scene_revision_id: ctx.scene_revision_id,
    base_review_context_id: ctx.review_context_id,
    commands,
    evidence_ids: [
      ...new Set([pole, edge, a, grade].flatMap((e) => e.evidence_ids)),
    ],
    reason:
      '합성 변경안에서 기둥 높이를 5m에서 7m로 변경하고, 장애물을 통행면 밖으로 이동하며, 지형 삼각형과 A 측점을 함께 x=2m로 옮긴다.',
  })
  const preview = await api(
    'POST',
    '/change-sets/' + change.change_set_id + '/preview',
  )
  assert.deepEqual(
    new Set(preview.changed_entity_ids),
    new Set(['pole', 'obstacle_edge', 'level_a', 'grade']),
  )
  assert.deepEqual(preview.blocking_errors, [])
  const {
    preview_id,
    payload_sha256,
    candidate_sha256,
    base_review_context_id,
  } = preview
  return api(
    'POST',
    '/branches/branch_main/change-sets/' + change.change_set_id + '/apply',
    {
      preview_id,
      payload_sha256,
      candidate_sha256,
      base_review_context_id,
      acknowledged_finding_ids: [],
    },
    { 'If-Match': '"' + branch.branch_version + '"' },
  )
}
