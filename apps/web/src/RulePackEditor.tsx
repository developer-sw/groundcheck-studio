import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import type { Studio } from './api'
import { activateRules, type Pack } from './analysisApi'
import { evaluatorNames } from './AnalysisResults'
import { kinds, type Entity } from './model'

type Rule = Domain['Rule']
type Value = Domain['TypedValue']
type Parameter = {
  key: string
  label: string
  type: 'm' | 'count' | 'id' | 'boolean'
  optional?: boolean
}
type Registered = { kinds: Entity['kind'][]; params: Parameter[] }
const registry: Record<string, Registered> = {
  path_width: {
    kinds: ['path'],
    params: [{ key: 'min_width_m', label: '최소 폭', type: 'm' }],
  },
  entity_count: {
    kinds: ['tree'],
    params: [{ key: 'required_count', label: '필요 수량', type: 'count' }],
  },
  required_facility: {
    kinds: ['facility'],
    params: [
      { key: 'required_count', label: '필요 수량', type: 'count' },
      {
        key: 'catalog_item_id',
        label: '카탈로그 항목',
        type: 'id',
        optional: true,
      },
    ],
  },
  site_boundary: {
    kinds: ['facility', 'building', 'tree', 'path'],
    params: [],
  },
  forbidden_overlap: {
    kinds: ['facility', 'building'],
    params: [{ key: 'zone_entity_id', label: '금지 구역 객체 ID', type: 'id' }],
  },
  planar_utility_clearance: {
    kinds: ['tree', 'facility'],
    params: [
      { key: 'buffer_m', label: '평면 이격', type: 'm' },
      {
        key: 'vertical_clearance_m',
        label: '수직 이격',
        type: 'm',
        optional: true,
      },
      {
        key: 'absence_zone_id',
        label: '관로 부재 확인 구역 ID',
        type: 'id',
        optional: true,
      },
      {
        key: 'absence_confirmed',
        label: '구역 내 관로 부재 확인',
        type: 'boolean',
        optional: true,
      },
    ],
  },
  facility_clearance: {
    kinds: ['facility'],
    params: [{ key: 'min_distance_m', label: '최소 이격', type: 'm' }],
  },
  object_spacing: {
    kinds: ['tree', 'facility'],
    params: [{ key: 'min_distance_m', label: '최소 간격', type: 'm' }],
  },
  path_connectivity: {
    kinds: ['path'],
    params: [{ key: 'max_gap_m', label: '허용 단절 거리', type: 'm' }],
  },
  soil_depth: {
    kinds: ['tree', 'zone'],
    params: [
      {
        key: 'required_depth_m',
        label: '필요 토심',
        type: 'm',
        optional: true,
      },
    ],
  },
}
function parameterValue(
  parameter: Parameter,
  raw: string,
  previous?: Value,
): Value {
  const numeric = parameter.type === 'm' || parameter.type === 'count'
  return {
    ...previous,
    key: parameter.key,
    unit:
      parameter.type === 'm'
        ? previous?.unit === 'mm'
          ? 'mm'
          : 'm'
        : parameter.type === 'count'
          ? 'count'
          : null,
    state: raw === '' ? 'unknown' : 'known',
    value:
      raw === ''
        ? null
        : numeric
          ? Number(raw)
          : parameter.type === 'boolean'
            ? raw === 'true'
            : raw,
    evidence_ids: previous?.evidence_ids ?? [],
  }
}
function newRule(key: string, pack: Pack): Rule {
  const spec = registry[key]
  return {
    rule_id: crypto.randomUUID(),
    version: '1.0',
    evaluator_key: key,
    evaluator_version: '1.0',
    scope_kinds: spec.kinds,
    scope_entity_ids: [],
    required_inputs: [],
    parameters: spec.params
      .filter((p) => !p.optional)
      .map((p) => parameterValue(p, '')),
    severity: 'warning',
    enforcement: 'advisory',
    evidence_ids: [],
    synthetic: pack.synthetic,
  }
}
export function RulePackEditor({
  studio,
  pack,
  readOnly,
  onSaved,
}: {
  studio: Studio
  pack: Pack
  readOnly: boolean
  onSaved: () => Promise<unknown>
}) {
  const [open, setOpen] = useState(false)
  const [rules, setRules] = useState(pack.rules)
  const [choice, setChoice] = useState('path_width')
  const originalPolicy = pack.quantity_policy ?? {
    path_area_method: 'design_width' as const,
    excluded_entity_ids: [],
    exclusion_reason: null,
  }
  const [policy, setPolicy] = useState(originalPolicy)
  const policyChanged =
    JSON.stringify(policy) !== JSON.stringify(originalPolicy)
  const changed =
    policyChanged || JSON.stringify(rules) !== JSON.stringify(pack.rules)
  const reasonRequired =
    policy.excluded_entity_ids.length > 0 && !policy.exclusion_reason?.trim()
  const active =
    studio.context.rule_pack_version_id === pack.rule_pack_version_id
  const save = useMutation({
    mutationFn: () =>
      activateRules(
        studio,
        pack,
        rules,
        policyChanged
          ? {
              ...policy,
              exclusion_reason: policy.exclusion_reason?.trim() || null,
            }
          : pack.quantity_policy,
      ),
    onSuccess: async () => {
      await onSaved()
      setOpen(false)
    },
    retry: false,
  })
  const blocked = readOnly || !active || save.isPending
  function replace(updated: Rule) {
    setRules(
      rules.map((old) => (old.rule_id === updated.rule_id ? updated : old)),
    )
  }
  return (
    <section className="analysis-rules">
      <button
        type="button"
        className="action"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        규칙 편집
      </button>
      {open && (
        <>
          <h3>{pack.label}</h3>
          <p>
            <code>{pack.rule_pack_version_id}</code>{' '}
            {pack.synthetic ? ' · 합성 검토 규칙' : ''}
          </p>
          <fieldset disabled={blocked} data-testid="quantity-policy">
            <legend>수량 산출 기준</legend>
            <label>
              포장면적 산식{' '}
              <select
                aria-label="포장면적 산식"
                value={policy.path_area_method}
                onChange={(e) =>
                  setPolicy({
                    ...policy,
                    path_area_method: e.target
                      .value as typeof policy.path_area_method,
                  })
                }
              >
                <option value="design_width">
                  중심선 × 설계 폭 / 폴리곤 실면적
                </option>
                <option value="polygon_only">폴리곤 실면적만</option>
              </select>
            </label>
            <fieldset className="analysis-scope">
              <legend>수량 산출 제외 객체</legend>
              {studio.scene.entities.map((entity) => (
                <label key={entity.entity_id} data-entity-id={entity.entity_id}>
                  <input
                    type="checkbox"
                    checked={policy.excluded_entity_ids.includes(
                      entity.entity_id,
                    )}
                    onChange={(e) => {
                      const excluded = e.target.checked
                        ? [...policy.excluded_entity_ids, entity.entity_id]
                        : policy.excluded_entity_ids.filter(
                            (id) => id !== entity.entity_id,
                          )
                      setPolicy({
                        ...policy,
                        excluded_entity_ids: excluded,
                        exclusion_reason: excluded.length
                          ? policy.exclusion_reason
                          : null,
                      })
                    }}
                  />
                  {entity.label} <small>{entity.entity_id}</small>
                </label>
              ))}
            </fieldset>
            <label>
              제외 사유{' '}
              <input
                aria-label="제외 사유"
                disabled={!policy.excluded_entity_ids.length}
                required={!!policy.excluded_entity_ids.length}
                value={policy.exclusion_reason ?? ''}
                onChange={(e) =>
                  setPolicy({ ...policy, exclusion_reason: e.target.value })
                }
              />
            </label>
          </fieldset>
          {rules.map((rule) => {
            const spec = registry[rule.evaluator_key]
            const entityIds = rule.scope_entity_ids ?? []
            const eligible = studio.scene.entities.filter((e) =>
              rule.scope_kinds.includes(e.kind),
            )
            return (
              <fieldset
                key={rule.rule_id}
                data-testid="rule-editor"
                data-rule-id={rule.rule_id}
                data-evaluator-key={rule.evaluator_key}
                disabled={blocked || !spec}
              >
                <legend>
                  {evaluatorNames[rule.evaluator_key] ?? rule.evaluator_key}
                </legend>
                <small>
                  {rule.evaluator_key} · 평가기 {rule.evaluator_version}
                </small>
                <label>
                  적용 강도{' '}
                  <select
                    aria-label="적용 강도"
                    value={rule.enforcement}
                    onChange={(e) =>
                      replace({
                        ...rule,
                        enforcement: e.target.value as Rule['enforcement'],
                      })
                    }
                  >
                    <option value="hard">필수</option>
                    <option value="advisory">참고</option>
                  </select>
                </label>
                <label>
                  심각도{' '}
                  <select
                    aria-label="심각도"
                    value={rule.severity}
                    onChange={(e) =>
                      replace({
                        ...rule,
                        severity: e.target.value as Rule['severity'],
                      })
                    }
                  >
                    <option value="info">정보</option>
                    <option value="warning">경고</option>
                    <option value="blocking">차단</option>
                  </select>
                </label>
                {spec?.params.map((p, i) => {
                  const value = rule.parameters.find((v) => v.key === p.key)
                  const set = (raw: string) => {
                    const rest = rule.parameters.filter((v) => v.key !== p.key)
                    replace({
                      ...rule,
                      parameters:
                        !raw && p.optional
                          ? rest
                          : [...rest, parameterValue(p, raw, value)],
                    })
                  }
                  return (
                    <label key={p.key} data-parameter-key={p.key}>
                      {p.label}
                      {p.optional ? ' (선택)' : ''}
                      {p.type === 'boolean' ? (
                        <select
                          aria-label={p.label}
                          value={
                            value?.value == null ? '' : String(value.value)
                          }
                          onChange={(e) => set(e.target.value)}
                        >
                          <option value="">미지정</option>
                          <option value="true">확인</option>
                          <option value="false">미확인</option>
                        </select>
                      ) : (
                        <input
                          aria-label={i === 0 ? '기준값' : p.label}
                          type={p.type === 'id' ? 'text' : 'number'}
                          step={p.type === 'count' ? 1 : 'any'}
                          min={p.type === 'id' ? undefined : 0}
                          value={
                            value?.value == null ? '' : String(value.value)
                          }
                          onChange={(e) => set(e.target.value)}
                        />
                      )}
                      {p.type === 'm'
                        ? ' ' + (value?.unit ?? 'm')
                        : p.type === 'count'
                          ? ' 개'
                          : ''}
                    </label>
                  )
                })}
                <details>
                  <summary>적용 대상 종류</summary>
                  <div className="analysis-scope">
                    {Object.entries(kinds)
                      .filter(([kind]) => {
                        if (
                          ['path_width', 'path_connectivity'].includes(
                            rule.evaluator_key,
                          )
                        )
                          return kind === 'path'
                        if (rule.evaluator_key === 'required_facility')
                          return kind === 'facility'
                        if (rule.evaluator_key === 'soil_depth')
                          return ['tree', 'planting_area', 'zone'].includes(
                            kind,
                          )
                        return true
                      })
                      .map(([kind, [name]]) => (
                        <label key={kind}>
                          <input
                            type="checkbox"
                            checked={rule.scope_kinds.includes(kind)}
                            onChange={(e) =>
                              replace({
                                ...rule,
                                scope_kinds: e.target.checked
                                  ? [...rule.scope_kinds, kind]
                                  : rule.scope_kinds.filter((k) => k !== kind),
                                scope_entity_ids: e.target.checked
                                  ? entityIds
                                  : entityIds.filter(
                                      (id) =>
                                        studio.scene.entities.find(
                                          (x) => x.entity_id === id,
                                        )?.kind !== kind,
                                    ),
                              })
                            }
                          />
                          {name}
                        </label>
                      ))}
                  </div>
                </details>
                <fieldset className="analysis-scope">
                  <legend>적용 대상</legend>
                  <small>
                    {entityIds.length
                      ? entityIds.length + '개 지정'
                      : '선택한 종류의 전체 객체'}
                  </small>
                  {eligible.map((e) => (
                    <label key={e.entity_id} data-entity-id={e.entity_id}>
                      <input
                        type="checkbox"
                        checked={entityIds.includes(e.entity_id)}
                        onChange={(event) =>
                          replace({
                            ...rule,
                            scope_entity_ids: event.target.checked
                              ? [...entityIds, e.entity_id]
                              : entityIds.filter((id) => id !== e.entity_id),
                          })
                        }
                      />
                      {e.label} <small>{e.entity_id}</small>
                    </label>
                  ))}
                </fieldset>
              </fieldset>
            )
          })}
          {!blocked && (
            <div className="analysis-actions">
              <label>
                등록 평가기{' '}
                <select
                  aria-label="등록 평가기"
                  value={choice}
                  onChange={(e) => setChoice(e.target.value)}
                >
                  {Object.keys(registry).map((key) => (
                    <option key={key} value={key}>
                      {evaluatorNames[key]}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="action"
                onClick={() => setRules([...rules, newRule(choice, pack)])}
              >
                규칙 추가
              </button>
            </div>
          )}
          {save.error && <p role="alert">{save.error.message}</p>}
          <button
            className="action"
            disabled={blocked || !changed || reasonRequired}
            onClick={() => save.mutate()}
          >
            규칙 버전 활성화
          </button>
        </>
      )}
    </section>
  )
}
