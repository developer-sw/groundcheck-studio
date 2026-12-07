import { useEffect, useRef, useState } from 'react'
import type { Domain } from '@groundcheck/contracts'
import { useQuery } from '@tanstack/react-query'
import type { Studio } from './api'
import {
  activeEconomicInput,
  analyzeImpact,
  type ImpactRun,
  type Scenario,
} from './changeImpactApi'
import { ImpactScenarioForm } from './ImpactScenarioForm'
import { ChangeImpactResult } from './ChangeImpactResult'
import { impactURL } from './impactApi'

export function ChangeImpactPanel({
  studio,
  preview,
  focus,
}: {
  studio: Studio
  preview: Domain['ChangePreview']
  focus: (id: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [result, setResult] = useState<ImpactRun | null>(null)
  const [error, setError] = useState('')
  const [working, setWorking] = useState('')
  const flight = useRef<AbortController | null>(null)
  useEffect(() => () => flight.current?.abort(), [])
  const criteria = useQuery({
    queryKey: ['active-economic-input', studio.project.project_id, studio.etag],
    queryFn: () => activeEconomicInput(studio),
    enabled: open,
    retry: false,
  })
  async function start(scenario: Scenario | null) {
    if (!criteria.data || flight.current) return
    const controller = new AbortController()
    flight.current = controller
    setError('')
    setResult(null)
    try {
      const report = await analyzeImpact(
        studio,
        preview,
        criteria.data.basis.impact_basis_version_id,
        scenario,
        controller.signal,
        setWorking,
      )
      if (!controller.signal.aborted) setResult(report)
    } catch (err) {
      if (!controller.signal.aborted)
        setError(err instanceof Error ? err.message : '분석 요청 실패')
    } finally {
      if (!controller.signal.aborted) setWorking('')
      flight.current = null
    }
  }
  return (
    <details
      className="change-impact-panel"
      data-testid="change-impact-panel"
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>연관 변경·경제·공정 영향 분석</summary>
      {open && (
        <>
          {criteria.isPending && <p>활성 업무 기준 조회 중…</p>}
          {criteria.data === null && (
            <p>
              활성 업무 기준이 없습니다.{' '}
              <a href={impactURL(studio.project.project_id) + '&tab=basis'}>
                업무 기준 열기
              </a>
            </p>
          )}
          {criteria.data && (
            <>
              <p>업무 기준 · {criteria.data.basis.impact_basis_version_id}</p>
              <ImpactScenarioForm
                key={criteria.data.input.input_version_id}
                input={criteria.data.input}
                candidate={preview.candidate_review_context_id}
                disabled={!!working}
                onRun={start}
              />
            </>
          )}
          {working && <p role="status">{working}</p>}
          {(error || criteria.error) && (
            <p role="alert">{error || criteria.error?.message}</p>
          )}
          {result && (
            <ChangeImpactResult key={result.run_id} run={result} focus={focus} />
          )}
        </>
      )}
    </details>
  )
}
