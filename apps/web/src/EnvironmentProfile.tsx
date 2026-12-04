import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type Studio } from './api'
import {
  activateExistingProfile,
  activateProfile,
  analyzerNames,
  getProfile,
  type Profile,
} from './environmentApi'
import { sources, upload } from './sourceApi'

const physicalFields = [
  'walk_routes',
  'slab_limits',
  'solar',
  'drainage',
  'parameters',
] as const
function advancedInputs(p: Profile) {
  return Object.fromEntries(
    physicalFields.filter((k) => p[k] !== undefined).map((k) => [k, p[k]]),
  )
}
const solarNumbers = [
  ['latitude_deg', '위도 (°)', -90, 90],
  ['longitude_deg', '경도 (°)', -180, 180],
  ['north_rotation_deg', '진북 회전각 (°)', -360, 360],
  ['fixed_altitude_deg', '고정 태양 고도 (°)', -90, 90],
  ['fixed_azimuth_deg', '고정 태양 방위각 (°)', 0, 360],
] as const
function readFields(text: string) {
  const value = JSON.parse(text)
  if (
    !value ||
    typeof value !== 'object' ||
    Array.isArray(value) ||
    Object.keys(value).some((k) => !physicalFields.some((field) => field === k))
  )
    throw Error(
      'walk_routes, slab_limits, solar, drainage, parameters 키의 JSON 객체를 입력하세요.',
    )
  return value as Partial<Pick<Profile, (typeof physicalFields)[number]>>
}

export function EnvironmentProfile({
  project,
  initial,
  studio,
  canEdit,
  refresh,
  versions,
}: {
  project: string
  initial: Profile
  studio: Studio
  canEdit: boolean
  refresh: () => Promise<unknown>
  versions: string[]
}) {
  const [timezone, setTimezone] = useState(initial.timezone)
  const [enabled, setEnabled] = useState(initial.enabled_analyzers)
  const [assumptions, setAssumptions] = useState(initial.assumptions.join('\n'))
  const [inputs, setInputs] = useState(() =>
    JSON.stringify(advancedInputs(initial), null, 2),
  )
  const [specialists, setSpecialists] = useState(
    initial.specialist_source_version_ids ?? [],
  )
  const [inputError, setInputError] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [synthetic, setSynthetic] = useState(false)
  const [previousId, setPreviousId] = useState('')
  const previous = useQuery({
    queryKey: ['environment-profile', project, previousId],
    queryFn: () => getProfile(project, previousId),
    enabled: !!previousId,
    staleTime: Infinity,
    retry: false,
  })
  const restore = useMutation({
    mutationFn: () => activateExistingProfile(studio, previous.data!),
    onSuccess: async () => {
      await refresh()
    },
    retry: false,
  })
  const client = useQueryClient()
  const sourceList = useQuery({
    queryKey: ['specialist-sources', project],
    queryFn: () => sources({ project_id: project }),
    retry: false,
  })
  const reports =
    sourceList.data?.filter((s) => s.kind === 'specialist_result') ?? []
  function withInputs(
    update: (
      old: ReturnType<typeof readFields>,
    ) => ReturnType<typeof readFields>,
  ) {
    try {
      setInputs(JSON.stringify(update(readFields(inputs)), null, 2))
      setInputError('')
    } catch (e) {
      setInputError((e as Error).message)
    }
  }
  let parsed: ReturnType<typeof readFields> | null = null
  let parseError = ''
  try {
    parsed = readFields(inputs)
  } catch (error) {
    parseError = (error as Error).message
  }
  const save = useMutation({
    mutationFn: async () => {
      const advanced = readFields(inputs)
      const draft: Profile = {
        project_id: project,
        analysis_profile_version_id: initial.analysis_profile_version_id,
        timezone: timezone.trim(),
        enabled_analyzers: enabled,
        assumptions: assumptions
          .split('\n')
          .map((s) => s.trim())
          .filter(Boolean),
        parameters: [],
        ...advanced,
        specialist_source_version_ids: specialists,
      }
      return activateProfile(studio, draft)
    },
    onSuccess: async () => {
      await refresh()
    },
    retry: false,
  })
  const uploadFile = useMutation({
    mutationFn: async () => {
      if (!file) throw Error('전문 결과 JSON 파일을 선택하세요.')
      return upload(project, file, synthetic, false)
    },
    onSuccess: async (s) => {
      await client.invalidateQueries({
        queryKey: ['specialist-sources', project],
      })
      setSpecialists((old) => [...new Set([...old, s.source_version_id])])
      setFile(null)
    },
    retry: false,
  })
  return (
    <section className="environment-profile" data-testid="environment-profile">
      <h3>분석 프로필</h3>
      <p>
        활성 버전 <code>{initial.analysis_profile_version_id}</code>
      </p>
      <fieldset disabled={!canEdit || save.isPending || restore.isPending}>
        <legend>실행 기준</legend>
        <label>
          시간대
          <input
            aria-label="시간대"
            value={timezone}
            onChange={(e) => setTimezone(e.target.value)}
            placeholder="Asia/Seoul"
          />
        </label>
        <fieldset>
          <legend>사용할 분석</legend>
          {Object.entries(analyzerNames).map(([key, name]) => (
            <label key={key}>
              <input
                type="checkbox"
                checked={enabled.includes(key)}
                onChange={(e) =>
                  setEnabled(
                    e.target.checked
                      ? [...enabled, key]
                      : enabled.filter((x) => x !== key),
                  )
                }
              />
              {name}
            </label>
          ))}
        </fieldset>
        <label>
          가정 및 한계
          <textarea
            aria-label="가정 및 한계"
            value={assumptions}
            onChange={(e) => setAssumptions(e.target.value)}
            placeholder="항목마다 한 줄"
          />
        </label>
        <fieldset disabled={!parsed}>
          <legend>태양 위치와 관측 시각</legend>
          <p>진북 회전각은 로컬 +Y에서 진북까지 시계 방향으로 잰 각도입니다.</p>
          {solarNumbers.map(([k, label, min, max]) => (
            <label key={k}>
              {label}
              <input
                type="number"
                aria-label={label}
                min={min}
                max={max}
                step="any"
                value={parsed?.solar?.[k] ?? ''}
                onChange={(e) => {
                  const value = e.target.valueAsNumber
                  withInputs((p) => {
                    const solar = { evidence_ids: [], ...p.solar }
                    if (Number.isFinite(value)) solar[k] = value
                    else delete solar[k]
                    return { ...p, solar }
                  })
                }}
              />
            </label>
          ))}
          <label>
            분석 시각
            <textarea
              aria-label="분석 시각"
              placeholder="2026-06-21T09:00:00+09:00, 2026-06-21T15:00:00+09:00"
              defaultValue={(parsed?.solar?.times ?? []).join(', ')}
              key={(parsed?.solar?.times ?? []).join(',')}
              onBlur={(e) =>
                withInputs((p) => ({
                  ...p,
                  solar: {
                    evidence_ids: [],
                    ...p.solar,
                    times: e.target.value.split(/[,\s]+/).filter(Boolean),
                  },
                }))
              }
            />
          </label>
        </fieldset>
        <details>
          <summary>분석 입력 JSON 편집</summary>
          <p>
            보행 경로·장애물, 슬래브 제한, 수광면·차폐 객체, 표고 기준과 지형
            삼각형에 장면 객체 ID와 근거 ID를 지정합니다.
          </p>
          <label>
            분석 입력 JSON
            <textarea
              aria-label="분석 입력 JSON"
              className="environment-json"
              rows={14}
              spellCheck={false}
              value={inputs}
              onChange={(e) => {
                setInputs(e.target.value)
                setInputError('')
              }}
            />
          </label>
        </details>
        <fieldset>
          <legend>외부 전문 결과</legend>
          <label>
            전문 결과 JSON
            <input
              type="file"
              aria-label="전문 결과 JSON"
              accept=".json,application/json"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={synthetic}
              onChange={(e) => setSynthetic(e.target.checked)}
            />
            합성 시연 자료
          </label>
          <button
            type="button"
            disabled={!file || uploadFile.isPending}
            onClick={() => uploadFile.mutate()}
          >
            전문 결과 업로드
          </button>
          {uploadFile.error && <p role="alert">{uploadFile.error.message}</p>}
          {reports.map((s) => (
            <label key={s.source_version_id}>
              <input
                type="checkbox"
                data-source-version-id={s.source_version_id}
                checked={specialists.includes(s.source_version_id)}
                onChange={(e) =>
                  setSpecialists(
                    e.target.checked
                      ? [...specialists, s.source_version_id]
                      : specialists.filter((x) => x !== s.source_version_id),
                  )
                }
              />
              {s.name} · {s.source_version_id}
            </label>
          ))}
          {sourceList.error && <p role="alert">{sourceList.error.message}</p>}
          <details>
            <summary>전문 결과 파일 형식</summary>
            <p>
              groundcheck.specialist.v1 JSON에 제공자(provider), 방법(method),
              보고 시각(reported_at), 장면·좌표계 버전과 features를 기록하세요.
              각 레코드에는 대상 entity_id, 폴리곤 범위 scope_entity_id,
              metric_key, label, value, unit, observed_at이 필요합니다.
            </p>
            <dl>
              <dt>유효 토심</dt>
              <dd>effective_soil_depth_m (m)</dd>
              <dt>보행 접근성</dt>
              <dd>effective_width_m (m)</dd>
              <dt>일조·그림자</dt>
              <dd>
                direct_sun_hours (hour), sunlit_fraction (ratio), shadow_area_m2
                (m2)
              </dd>
              <dt>지표 배수</dt>
              <dd>peak_flow_lps (L/s), ponding_depth_m (m)</dd>
            </dl>
            <pre>
              {JSON.stringify(
                {
                  schema_version: 'groundcheck.specialist.v1',
                  analyzer_key: 'drainage_screening',
                  scene_revision_id: studio.scene.scene_revision_id,
                  frame_version_id: studio.scene.frame_version_id,
                  provider: '합성 예시',
                  method: '합성 사례 계산',
                  reported_at: '2026-06-21T09:00:00+09:00',
                  features: [
                    {
                      entity_id: '대상 객체 ID',
                      scope_entity_id: '범위 폴리곤 ID',
                      metric_key: 'ponding_depth_m',
                      label: '침수 깊이',
                      value: 0.12,
                      unit: 'm',
                      observed_at: '2026-06-21T09:00:00+09:00',
                    },
                  ],
                },
                null,
                2,
              )}
            </pre>
          </details>
        </fieldset>
        <button
          type="button"
          disabled={!parsed || !timezone.trim() || uploadFile.isPending}
          onClick={() => save.mutate()}
        >
          프로필 버전 활성화
        </button>
      </fieldset>
      {versions.some((v) => v !== initial.analysis_profile_version_id) && (
        <section>
          <label>
            이전 분석 프로필
            <select
              aria-label="이전 분석 프로필"
              value={previousId}
              onChange={(e) => setPreviousId(e.target.value)}
            >
              <option value="">실행 이력이 있는 버전 선택</option>
              {versions
                .filter((v) => v !== initial.analysis_profile_version_id)
                .map((v) => (
                  <option key={v}>{v}</option>
                ))}
            </select>
          </label>
          {previous.data && (
            <details>
              <summary>이전 프로필 입력 보기</summary>
              <pre>{JSON.stringify(previous.data, null, 2)}</pre>
            </details>
          )}
          <button
            type="button"
            disabled={
              !canEdit || !previous.data || save.isPending || restore.isPending
            }
            onClick={() => restore.mutate()}
          >
            이전 프로필 다시 활성화
          </button>
        </section>
      )}
      {!canEdit && (
        <p>현재 저장 장면에서 소유자·편집자가 프로필을 변경할 수 있습니다.</p>
      )}
      {(inputError ||
        parseError ||
        save.error ||
        restore.error ||
        previous.error) && (
        <p role="alert">
          {inputError ||
            parseError ||
            (save.error ?? restore.error ?? previous.error)?.message}
        </p>
      )}
    </section>
  )
}
