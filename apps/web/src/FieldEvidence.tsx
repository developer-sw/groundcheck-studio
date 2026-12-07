import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { Domain } from '@groundcheck/contracts'
import { candidates, jobs, sources } from './sourceApi'
import { ImpactEvidence } from './ImpactEvidence'
import { sourcesURL } from './SourcesScreen'

export function SourcePins({
  project,
  selected,
  onChange,
}: {
  project: string
  selected: string[]
  onChange: (ids: string[]) => void
}) {
  const [version, setVersion] = useState(''),
    [result, setResult] = useState(''),
    [pin, setPin] = useState('')
  const files = useQuery({
    queryKey: ['field-files', project],
    queryFn: () => sources({ project_id: project }),
  })
  const reports = useQuery({
    queryKey: ['field-imports', project],
    queryFn: () => jobs({ project_id: project }),
    enabled: !!version,
  })
  const options = useQuery({
    queryKey: ['field-source-items', project, result],
    queryFn: () => candidates(project, result),
    enabled: !!result,
  })
  return (
    <fieldset>
      <legend>도면·원문 근거</legend>
      <label>
        근거 자료 판본
        <select
          value={version}
          onChange={(e) => {
            setVersion(e.target.value)
            setResult('')
            setPin('')
          }}
        >
          <option value="">자료 선택</option>
          {files.data?.map((f) => (
            <option key={f.source_version_id} value={f.source_version_id}>
              {f.name} · {f.revision_label} · {f.sha256.slice(0, 8)}
            </option>
          ))}
        </select>
      </label>
      {version && (
        <label>
          근거 반입 결과
          <select
            value={result}
            onChange={(e) => {
              setResult(e.target.value)
              setPin('')
            }}
          >
            <option value="">반입 결과 선택</option>
            {reports.data
              ?.filter(
                (j) =>
                  j.source_version_id === version &&
                  j.type === 'source_import' &&
                  j.result_id,
              )
              .map((j) => (
                <option key={j.job_id} value={j.result_id!}>
                  {j.status} · {j.result_id}
                </option>
              ))}
          </select>
        </label>
      )}
      {result && (
        <label>
          원문 위치
          <select value={pin} onChange={(e) => setPin(e.target.value)}>
            <option value="">행·셀·도면 요소 선택</option>
            {options.data?.flatMap((c) =>
              c.feature?.evidence_id
                ? [
                    <option key={c.candidate_id} value={c.feature.evidence_id}>
                      {c.feature.key} · {c.feature.label}
                    </option>,
                  ]
                : [],
            )}
          </select>
        </label>
      )}
      <button
        type="button"
        disabled={!pin || selected.includes(pin)}
        onClick={() => onChange([...selected, pin])}
      >
        원문 추가
      </button>
      {selected.map((id) => (
        <div key={id}>
          <ImpactEvidence project={project} id={id} />{' '}
          <button
            type="button"
            onClick={() => onChange(selected.filter((s) => s !== id))}
          >
            근거 제외
          </button>
        </div>
      ))}
      <a href={sourcesURL(project)} target="_blank" rel="noreferrer">
        파일 반입 열기
      </a>
      {(files.error || reports.error || options.error) && (
        <p role="alert">
          {(files.error || reports.error || options.error)?.message}
        </p>
      )}
    </fieldset>
  )
}
export function FieldProof({
  project,
  photos,
  changePhotos,
  measurements,
  changeMeasurements,
  pins,
}: {
  project: string
  photos: string[]
  changePhotos: (x: string[]) => void
  measurements: Domain['FieldMeasurement'][]
  changeMeasurements: (x: Domain['FieldMeasurement'][]) => void
  pins: string[]
}) {
  const query = useQuery({
    queryKey: ['field-files', project],
    queryFn: () => sources({ project_id: project }),
  })
  const [anchor, setAnchor] = useState(''),
    [label, setLabel] = useState(''),
    [value, setValue] = useState(''),
    [unit, setUnit] = useState('')
  return (
    <details>
      <summary>현장 사진·측정값</summary>
      <label>
        반입한 현장 사진
        <select
          multiple
          value={photos}
          onChange={(e) =>
            changePhotos(Array.from(e.target.selectedOptions, (o) => o.value))
          }
        >
          {query.data
            ?.filter((f) => f.kind === 'image')
            .map((f) => (
              <option key={f.source_version_id} value={f.source_version_id}>
                {f.name}
              </option>
            ))}
        </select>
      </label>
      <label>
        측정 항목
        <input value={label} onChange={(e) => setLabel(e.target.value)} />
      </label>
      <label>
        측정값
        <input
          type="number"
          step="any"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      </label>
      <label>
        측정 단위
        <input value={unit} onChange={(e) => setUnit(e.target.value)} />
      </label>
      <label>
        측정 원문 근거
        <select value={anchor} onChange={(e) => setAnchor(e.target.value)}>
          <option value="">미첨부</option>
          {pins.map((id) => (
            <option key={id} value={id}>
              {id}
            </option>
          ))}
        </select>
      </label>
      <button
        type="button"
        disabled={
          !label.trim() ||
          !unit.trim() ||
          !value ||
          !Number.isFinite(Number(value))
        }
        onClick={() => {
          changeMeasurements([
            ...measurements,
            {
              label: label.trim(),
              unit: unit.trim(),
              value: Number(value),
              ...(pins.includes(anchor) ? { evidence_id: anchor } : {}),
            },
          ])
          setLabel('')
          setValue('')
          setUnit('')
        }}
      >
        측정 추가
      </button>
      {measurements.map((m, i) => (
        <p key={i}>
          {m.label} · {m.value} {m.unit}{' '}
          <button
            type="button"
            onClick={() =>
              changeMeasurements(measurements.filter((_, n) => n !== i))
            }
          >
            측정 제외
          </button>
        </p>
      ))}
    </details>
  )
}
export function ProofLinks({
  project,
  proof,
}: {
  project: string
  proof: {
    evidence_ids: string[]
    photo_version_ids: string[]
    measurements: Domain['FieldMeasurement'][]
  }
}) {
  return (
    <div className="field-links">
      {proof.evidence_ids.map((id) => (
        <ImpactEvidence key={id} project={project} id={id} />
      ))}
      {proof.photo_version_ids.map((id) => (
        <a
          key={id}
          href={sourcesURL(project, id)}
          target="_blank"
          rel="noreferrer"
        >
          현장 사진 · {id}
        </a>
      ))}
      {proof.measurements.map((m, i) => (
        <span key={i}>
          {m.label} {m.value} {m.unit}
        </span>
      ))}
    </div>
  )
}
