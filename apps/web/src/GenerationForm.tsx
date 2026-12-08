import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Studio } from './api'
import { activeEconomicInput } from './changeImpactApi'
import { ImpactScenarioForm } from './ImpactScenarioForm'
import { editableKeys, parameterLabels, propertyUnits } from './editing'
import { kinds, vertices, type Entity } from './model'
import { objectives, type GenerationInput } from './generationApi'

function extent(entities: Entity[], padding = 0) {
  let x0 = Infinity,
    y0 = Infinity,
    x1 = -Infinity,
    y1 = -Infinity
  for (const e of entities)
    for (const [x, y] of vertices(e)) {
      x0 = Math.min(x0, x)
      y0 = Math.min(y0, y)
      x1 = Math.max(x1, x)
      y1 = Math.max(y1, y)
    }
  if (!Number.isFinite(x0)) return ['', '', '', '']
  return [x0 - padding, y0 - padding, x1 + padding, y1 + padding].map(String)
}

export function GenerationForm({
  studio,
  selected,
  disabled,
  submit,
}: {
  studio: Studio
  selected: string | null
  disabled: boolean
  submit: (body: GenerationInput) => void
}) {
  const entities = studio.scene.entities
  const pickable = useMemo(
    () =>
      entities.filter(
        (e) =>
          ['tree', 'facility', 'path', 'planting_area', 'lawn'].includes(
            e.kind,
          ) && e.cad_class !== 'background',
      ),
    [entities],
  )
  const [area, setArea] = useState(() =>
    extent(
      entities.filter((e) => e.kind === 'site_boundary').length
        ? entities.filter((e) => e.kind === 'site_boundary')
        : pickable,
    ),
  )
  const [areaEntityId, setAreaEntityId] = useState<string | null>(null)
  const [movable, setMovable] = useState<string[]>(() =>
    pickable
      .filter((e) => !e.locked && e.entity_id === selected)
      .map((e) => e.entity_id),
  )
  const [preserved, setPreserved] = useState<string[]>([])
  const [search, setSearch] = useState('')
  const [goals, setGoals] = useState(Object.keys(objectives))
  const [seed, setSeed] = useState('42'),
    [radius, setRadius] = useState('3'),
    [count, setCount] = useState('3'),
    [time, setTime] = useState('30')
  const [options, setOptions] = useState<
    NonNullable<GenerationInput['property_options']>
  >([])
  const [economic, setEconomic] = useState<
    NonNullable<GenerationInput['economic_scenarios']>
  >([])
  const [field, setField] = useState(''),
    [value, setValue] = useState(''),
    [costOption, setCostOption] = useState('')
  const [showCosts, setShowCosts] = useState(false)
  const input = useQuery({
    queryKey: [
      'generation-economic-input',
      studio.project.project_id,
      studio.etag,
    ],
    queryFn: () => activeEconomicInput(studio),
    enabled: showCosts,
  })
  const box = area.map(Number)
  const validArea =
    area.every((v) => v.trim() !== '' && Number.isFinite(Number(v))) &&
    box[0] < box[2] &&
    box[1] < box[3]
  const inArea = pickable.filter(
    (e) =>
      validArea &&
      vertices(e).every(
        ([x, y]) => x >= box[0] && x <= box[2] && y >= box[1] && y <= box[3],
      ),
  )
  const visible = inArea.filter((e) =>
    (e.label + ' ' + e.entity_id).toLowerCase().includes(search.toLowerCase()),
  )
  const allowed = movable.filter((id) =>
    inArea.some((e) => !e.locked && e.entity_id === id),
  )
  const selectedEntity = entities.find((e) => e.entity_id === selected)
  const edits = selectedEntity
    ? editableKeys(selectedEntity).filter((k) => propertyUnits[k] === 'm')
    : []
  const propKey = edits.find((k) => k === field) ?? edits[0]
  const useOptions = options.filter((o) => allowed.includes(o.entity_id))
  const costTarget = useOptions[Number(costOption)]
  const useEconomic = economic.filter((s) =>
    useOptions.some(
      (o) =>
        o.entity_id === s.entity_id &&
        o.property.key === s.property_key &&
        o.property.value === s.property_value,
    ),
  )
  function policy(id: string, next: string) {
    setMovable((list) => [
      ...list.filter((v) => v !== id),
      ...(next === 'move' ? [id] : []),
    ])
    setPreserved((list) => [
      ...list.filter((v) => v !== id),
      ...(next === 'keep' ? [id] : []),
    ])
  }
  function send() {
    if (!validArea || disabled || !goals.length) return
    submit({
      branch_id: studio.branch.branch_id,
      review_context_id: studio.context.review_context_id,
      work_area: box,
      ...(areaEntityId ? { work_area_entity_id: areaEntityId } : {}),
      locked_entity_ids: preserved,
      movable_entity_ids: allowed,
      objective_profile_ids: goals,
      property_options: useOptions,
      economic_scenarios: useEconomic,
      requested_count: Number(count),
      seed: Number(seed),
      time_limit_seconds: Number(time),
      search_radius_m: Number(radius),
    })
  }
  return (
    <div className="gen-form">
      <fieldset disabled={disabled}>
        <legend>기준 장면과 작업 구역</legend>
        <label>
          기준 장면
          <select aria-label="기준 장면">
            <option>
              {studio.branch.name} · v{studio.branch.branch_version} ·{' '}
              {studio.scene.scene_revision_id}
            </option>
          </select>
        </label>
        <div className="gen-inline">
          <label>
            구역에서 범위 가져오기
            <select
              aria-label="구역에서 범위 가져오기"
              value={areaEntityId ?? ''}
              onChange={(ev) => {
                const e = entities.find(
                  (el) => el.entity_id === ev.target.value,
                )
                setAreaEntityId(e?.entity_id ?? null)
                if (e) setArea(extent([e]))
              }}
            >
              <option value="">직사각형 작업 범위</option>
              {entities
                .filter((e) => e.geometry.type === 'polygon')
                .map((e) => (
                  <option key={e.entity_id} value={e.entity_id}>
                    {e.label} · {e.entity_id}
                  </option>
                ))}
            </select>
          </label>
          {selectedEntity && (
            <button
              type="button"
              onClick={() => {
                setAreaEntityId(null)
                setArea(extent([selectedEntity], Number(radius) || 3))
              }}
            >
              선택 객체 주변
            </button>
          )}
        </div>
        <div className="gen-grid">
          {['최소 X', '최소 Y', '최대 X', '최대 Y'].map((label, i) => (
            <label key={label}>
              {label} (m)
              <input
                aria-label={label}
                type="number"
                step="any"
                value={area[i]}
                onChange={(ev) => {
                  setAreaEntityId(null)
                  setArea(area.map((v, j) => (i === j ? ev.target.value : v)))
                }}
              />
            </label>
          ))}
        </div>
        {!validArea && (
          <p role="alert">가로·세로 길이가 양수인 작업 범위를 지정하세요.</p>
        )}
        {areaEntityId && (
          <p>선택 구역의 실제 외곽과 내부 제외 영역을 서버에서 검사합니다.</p>
        )}
      </fieldset>
      <fieldset disabled={disabled}>
        <legend>편집 범위</legend>
        <p>
          변경 허용 {allowed.length}개 · 명시적 유지 {preserved.length}개.
          미선택 객체는 편집 범위에서 제외됩니다.
        </p>
        <div className="gen-inline">
          <input
            aria-label="대안 대상 검색"
            placeholder="객체 이름 또는 ID"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <button
            type="button"
            onClick={() =>
              setMovable(
                inArea
                  .filter((e) => !e.locked && !preserved.includes(e.entity_id))
                  .map((e) => e.entity_id),
              )
            }
          >
            구역 내 변경 허용
          </button>
          <button type="button" onClick={() => setMovable([])}>
            선택 해제
          </button>
        </div>
        <div className="gen-objects">
          {visible.slice(0, 50).map((e) => (
            <label key={e.entity_id}>
              <span>
                {e.label} · {kinds[e.kind][0]} <small>{e.entity_id}</small>
              </span>
              <select
                aria-label={e.label + ' 편집 범위'}
                value={
                  e.locked
                    ? 'locked'
                    : preserved.includes(e.entity_id)
                      ? 'keep'
                      : movable.includes(e.entity_id)
                        ? 'move'
                        : 'outside'
                }
                disabled={e.locked}
                onChange={(ev) => policy(e.entity_id, ev.target.value)}
              >
                {e.locked && <option value="locked">장면 잠금</option>}
                <option value="outside">제외</option>
                <option value="keep">유지</option>
                <option value="move">변경 허용</option>
              </select>
            </label>
          ))}
        </div>
        {visible.length > 50 && (
          <p>
            검색 결과 {visible.length}개 중 50개 표시 · 이름으로 범위를
            좁히세요.
          </p>
        )}
      </fieldset>
      <fieldset disabled={disabled}>
        <legend>생성 목적과 탐색 범위</legend>
        <div className="gen-inline">
          {Object.entries(objectives).map(([id, label]) => (
            <label key={id}>
              <input
                type="checkbox"
                checked={goals.includes(id)}
                onChange={(e) =>
                  setGoals(
                    e.target.checked
                      ? [...goals, id]
                      : goals.filter((g) => g !== id),
                  )
                }
              />
              {label}
            </label>
          ))}
        </div>
        <div className="gen-grid">
          {(
            [
              ['최대 후보', count, setCount],
              ['시드', seed, setSeed],
              ['탐색 반경 (m)', radius, setRadius],
              ['탐색 시간 (초)', time, setTime],
            ] as const
          ).map(([label, v, set]) => (
            <label key={label}>
              {label}
              <input
                type="number"
                aria-label={label}
                value={v}
                onChange={(e) => set(e.target.value)}
              />
            </label>
          ))}
        </div>
      </fieldset>
      <details>
        <summary>개별 규격 후보와 비용·공정 근거 연결</summary>
        <fieldset disabled={disabled}>
          <legend>선택 객체의 규격 후보</legend>
          <p>
            {selectedEntity?.label ?? '스튜디오에서 객체를 선택하세요.'} · 변경
            허용 객체에 여러 규격을 지정할 수 있습니다.
          </p>
          <label>
            변경 속성
            <select
              value={propKey ?? ''}
              onChange={(e) => setField(e.target.value)}
            >
              {edits.map((k) => (
                <option key={k} value={k}>
                  {parameterLabels[k] ?? k}
                </option>
              ))}
            </select>
          </label>
          <label>
            후보값 (m)
            <input
              type="number"
              step="any"
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
          </label>
          <button
            disabled={
              !selected ||
              !allowed.includes(selected) ||
              !propKey ||
              !Number.isFinite(Number(value)) ||
              Number(value) <= 0
            }
            onClick={() => {
              if (
                selected &&
                propKey &&
                !options.some(
                  (o) =>
                    o.entity_id === selected &&
                    o.property.key === propKey &&
                    o.property.value === Number(value),
                )
              )
                setOptions([
                  ...options,
                  {
                    entity_id: selected,
                    property: {
                      key: propKey,
                      value: Number(value),
                      state: 'assumed',
                      unit: 'm',
                      evidence_ids: [],
                    },
                  },
                ])
            }}
          >
            규격 후보 추가
          </button>
          {options.map((o, i) => (
            <div key={i}>
              {o.entity_id} ·{' '}
              {parameterLabels[o.property.key] ?? o.property.key}{' '}
              {String(o.property.value)} {o.property.unit}{' '}
              <button
                onClick={() => setOptions(options.filter((_, j) => i !== j))}
              >
                제외
              </button>
            </div>
          ))}
          <label>
            <input
              type="checkbox"
              checked={showCosts}
              onChange={(e) => setShowCosts(e.target.checked)}
            />
            규격별 경제·공정 입력 연결
          </label>
          {showCosts && (
            <label>
              시나리오 대상
              <select
                value={costOption}
                onChange={(e) => setCostOption(e.target.value)}
              >
                {useOptions.map((o, i) => (
                  <option key={i} value={i}>
                    {o.entity_id} · {o.property.key} ={' '}
                    {String(o.property.value)}
                  </option>
                ))}
              </select>
            </label>
          )}
        </fieldset>
        {showCosts && input.isSuccess && !input.data && (
          <p>활성 경제 기준이 없습니다. 비용·공정은 미산정입니다.</p>
        )}
        {showCosts && input.error && <p role="alert">{input.error.message}</p>}
        {showCosts && input.data && costTarget && (
          <ImpactScenarioForm
            key={studio.etag + costOption}
            input={input.data.input}
            candidate="candidate"
            disabled={disabled}
            onRun={(scenario) => {
              const prop = costTarget.property
              if (typeof prop.value !== 'number') return
              const rest = economic.filter(
                (s) =>
                  s.entity_id !== costTarget.entity_id ||
                  s.property_key !== prop.key ||
                  s.property_value !== prop.value,
              )
              setEconomic(
                scenario
                  ? [
                      ...rest,
                      {
                        entity_id: costTarget.entity_id,
                        property_key: prop.key,
                        property_value: prop.value,
                        scenario,
                      },
                    ]
                  : rest,
              )
            }}
            submitLabel="규격에 시나리오 연결"
          />
        )}
        {!!useEconomic.length && (
          <p>연결된 규격별 시나리오 {useEconomic.length}개</p>
        )}
      </details>
      <button
        className="action primary"
        disabled={
          disabled ||
          !validArea ||
          !goals.length ||
          !Number.isInteger(+count) ||
          +count < 1 ||
          +count > 10 ||
          +radius <= 0 ||
          !Number.isInteger(+time) ||
          +time < 1 ||
          +time > 600 ||
          !Number.isInteger(+seed) ||
          +seed < 0
        }
        onClick={send}
      >
        공간 대안 생성
      </button>
    </div>
  )
}
