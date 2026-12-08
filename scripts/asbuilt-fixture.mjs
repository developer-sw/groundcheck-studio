import assert from 'node:assert/strict'
import { createHash, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

export async function prepareAsBuilt(context, existingProject) {
  const api = '/api/v1'
  let project = existingProject
  if (!project) {
    const projectRes = await context.request.post(api + '/projects', {
      data: {
        name: 'P4 준공 대조 ' + randomUUID().slice(0, 8),
        data_policy: 'synthetic_only',
      },
      headers: { 'Idempotency-Key': randomUUID() },
    })
    assert.equal(projectRes.status(), 201, await projectRes.text())
    project = (await projectRes.json()).project_id
  }
  const base = api + '/projects/' + project
  const request = async (method, path, data, headers = {}) => {
    const r = await context.request.fetch(base + path, {
      method,
      data,
      headers: { 'Idempotency-Key': randomUUID(), ...headers },
    })
    assert.ok(
      r.ok(),
      path + ' ' + r.status() + ' ' + (await r.text()).slice(0, 400),
    )
    return r.json()
  }
  const branch = () => request('GET', '/branches/branch_main')
  const wait = async (job) => {
    let j = job
    for (let i = 0; i < 180 && ['queued', 'running'].includes(j.status); i++) {
      await new Promise((r) => setTimeout(r, 400))
      j = await request('GET', '/jobs/' + job.job_id)
    }
    assert.equal(j.status, 'succeeded', JSON.stringify(j))
    return j.result_id
  }
  async function persist(name, frame) {
    const bytes = readFileSync(
        new URL('../fixtures/p4-asbuilt/' + name, import.meta.url),
      ),
      sha = createHash('sha256').update(bytes).digest('hex')
    const dxf = name.endsWith('.dxf')
    const uploaded = await request('POST', '/uploads', {
      name,
      kind: dxf ? 'dxf' : 'csv',
      size_bytes: bytes.length,
      mime_type: dxf ? 'image/vnd.dxf' : 'text/csv',
      sha256: sha,
      synthetic: true,
      allow_external_ai: false,
    })
    const put = await context.request.put(uploaded.upload_url, {
      data: bytes,
      headers: {
        'Content-Type': 'application/octet-stream',
        'Idempotency-Key': randomUUID(),
      },
    })
    assert.ok(put.ok(), await put.text())
    const file = await request('POST', '/uploads/finalize', {
        upload_id: uploaded.upload_id,
        sha256: sha,
      }),
      id = file.source_version_id
    const link = await request('GET', '/sources/' + id + '/download'),
      original = await context.request.get(link.download_url)
    assert.equal(
      createHash('sha256')
        .update(await original.body())
        .digest('hex'),
      sha,
    )
    async function parse(calibration_version_id) {
      const run = await wait(
        await request('POST', '/imports', {
          source_version_id: id,
          calibration_version_id,
          mapping_profile_id: null,
        }),
      )
      const candidates = (
        await request('GET', '/imports/' + run + '/candidates?limit=200')
      ).items
      return {
        run,
        features: Object.fromEntries(
          candidates
            .filter((c) => c.feature)
            .map((c) => [c.feature.key, c.feature]),
        ),
      }
    }
    let parsed = await parse(null),
      cal = null
    if (dxf) {
      const controls = ['34', '35'].map((k) => {
        const f = parsed.features[k]
        assert.ok(f, 'source locator ' + k)
        return f
      })
      cal = await request('POST', '/calibrations', {
        calibration_version_id: randomUUID(),
        source_version_id: id,
        frame_version_id: frame,
        model: 'similarity_2d',
        source_unit: 'm',
        source_axis: 'y_up',
        matrix_row_major: [1, 0, 0, 0, 1, 0, 0, 0, 1],
        status: 'confirmed',
        residual_m: 0,
        evidence_ids: controls.map((f) => f.evidence_id),
        control_points: controls.map((f) => ({
          source: f.geometry.coordinates,
          target: f.geometry.coordinates,
        })),
      })
      parsed = await parse(cal.calibration_version_id)
    }
    return {
      name,
      id,
      sha,
      cal: cal?.calibration_version_id ?? null,
      ...parsed,
    }
  }
  const empty = await branch(),
    emptyScene = await request('GET', '/scenes/' + empty.head_revision_id),
    design = await persist('approved.dxf', emptyScene.frame_version_id),
    register = await persist(
      'planning-placement-register.csv',
      emptyScene.frame_version_id,
    )
  // Establish the design file's separate source manifest before scene editing.
  const ctx = await request(
    'GET',
    '/contexts/' + empty.active_review_context_id,
  )
  const previous = await request(
    'GET',
    '/source-manifests/' + ctx.source_manifest_version_id,
  )
  const manifest = await request('POST', '/source-manifests', {
    ...previous,
    source_manifest_version_id: randomUUID(),
    source_version_ids: [
      ...previous.source_version_ids,
      design.id,
      register.id,
    ],
    calibration_version_ids: [...previous.calibration_version_ids, design.cal],
  })
  const { project_id, review_context_id, ...pins } = ctx
  await request(
    'PUT',
    '/branches/branch_main/context',
    {
      ...pins,
      source_manifest_version_id: manifest.source_manifest_version_id,
      base_review_context_id: review_context_id,
    },
    { 'If-Match': '"' + empty.branch_version + '"' },
  )
  const bundle = JSON.parse(readFileSync('fixtures/demo_bundle.json', 'utf8'))
  const entities = structuredClone(
    bundle.scene.entities.filter((e) =>
      ['tree', 'utility', 'path'].includes(e.kind),
    ),
  )
  const movable = structuredClone(
    bundle.scene.entities.find((e) => e.entity_id === 'facility_001'),
  )
  Object.assign(movable, {
    entity_id: 'facility_p4',
    label: '이동 검토 시설',
    locked: false,
    geometry: {
      type: 'polygon',
      rings: [
        [
          [10, 10],
          [12, 10],
          [12, 11],
          [10, 11],
          [10, 10],
        ],
      ],
    },
    evidence_ids: ['ev_demo_scene'],
  })
  entities.push(movable)
  // Pin every synthetic placement to its own row of the design register.
  for (const entity of entities) {
    const row = Object.values(register.features).find(
      (f) => f.layer === 'rows' && f.label === f.key + ' ' + entity.entity_id,
    )
    assert.ok(row, 'Planning register row for ' + entity.entity_id)
    entity.evidence_ids = [row.evidence_id]
    entity.catalog_item_id = null
    for (const property of entity.properties) property.evidence_ids = []
  }
  async function apply(commands, evidence_ids, reason) {
    const b = await branch()
    const change = await request('POST', '/change-sets', {
      project_id: project,
      branch_id: b.branch_id,
      change_set_id: randomUUID(),
      origin: 'manual',
      base_review_context_id: b.active_review_context_id,
      base_scene_revision_id: b.head_revision_id,
      commands,
      evidence_ids,
      reason,
    })
    const p = await request(
      'POST',
      '/change-sets/' + change.change_set_id + '/preview',
    )
    const receipt = await request(
      'POST',
      '/branches/' +
        b.branch_id +
        '/change-sets/' +
        change.change_set_id +
        '/apply',
      {
        base_review_context_id: p.base_review_context_id,
        preview_id: p.preview_id,
        payload_sha256: p.payload_sha256,
        candidate_sha256: p.candidate_sha256,
        acknowledged_finding_ids: [],
      },
      { 'If-Match': '"' + b.branch_version + '"' },
    )
    return receipt
  }
  const before = await apply(
    entities.map((entity) => ({
      type: 'add_entity',
      entity,
      requirement_ids: [],
    })),
    [],
    '기존 합성 보행로·수목·시설 배치',
  )
  const width = design.features['30'].evidence_id,
    location = design.features['31'].evidence_id
  const approved = await apply(
    [
      {
        type: 'set_property',
        entity_id: 'route_main',
        property: {
          key: 'width_m',
          value: 1.8,
          unit: 'm',
          state: 'known',
          evidence_ids: [width],
        },
        requirement_ids: [],
      },
    ],
    [width],
    '승인 도면에 맞춘 보행로 설계 폭',
  )
  const locateFacility = () =>
    apply(
      [
        {
          type: 'translate_entity',
          entity_id: 'facility_p4',
          delta_m: [2, 0, 0],
          requirement_ids: [],
        },
      ],
      [location],
      '현장 변경 적용 후 별도 승인 도면의 시설 위치 반영',
    )
  async function importSubmissions() {
    const files = {}
    for (const name of [
      'asbuilt-r1.dxf',
      'asbuilt-r2.dxf',
      'asbuilt-partial.dxf',
      'north-quantities-r1.csv',
      'north-quantities-r2.csv',
    ])
      files[name] = await persist(name, emptyScene.frame_version_id)
    return files
  }
  return {
    project,
    request,
    importSubmissions,
    locateFacility,
    register,
    design,
    before,
    approved,
    trees: entities.filter((e) => e.kind === 'tree').map((e) => e.entity_id),
  }
}
