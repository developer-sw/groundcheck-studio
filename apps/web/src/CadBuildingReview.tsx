import type { Candidate } from './sourceApi'
import type { Domain } from '@groundcheck/contracts'

const reasons: Record<string, string> = {
  BUILDING_OPEN_OUTLINE: '열린 외곽선',
  BUILDING_INVALID_OUTLINE: '유효한 폐합 면이 없음',
  BUILDING_AMBIGUOUS_OUTLINE: '다른 외곽선과 겹침',
  BUILDING_AMBIGUOUS_TEXT: '표기 또는 경계 귀속이 모호함',
  BUILDING_NUMBER_MISSING: '동 번호 없음',
  BUILDING_NUMBER_CONFLICT: '여러 동 번호',
  BUILDING_FLOOR_MISSING: '층수 없음',
  BUILDING_FLOOR_CONFLICT: '여러 층수',
  BUILDING_ZONE_HELD: '경계 검토 보류',
  BUILDING_ZONE_STALE: '경계 근거 변경 · 재검토 필요',
  BUILDING_ZONE_REVIEW_LIMIT: '공통선 판독 한도 초과 · 경계 검토 보류',
  BUILDING_DUPLICATE_NUMBER: '같은 동 번호의 외곽선이 여러 개',
  BUILDING_REVIEW_LIMIT: '검수 범위 한도 초과',
  BUILDING_CLOSURE_SCALE: '축척을 먼저 검산하세요.',
  BUILDING_CLOSURE_UNSUPPORTED: '끝점 병합을 지원하지 않는 형식',
  BUILDING_CLOSURE_INVALID: '교차 또는 유효하지 않은 면',
  BUILDING_CLOSURE_DEGENERATE: '면적 또는 삼각형이 퇴화함',
  BUILDING_CLOSURE_DUPLICATE: '중복 정점 검토 필요',
  BUILDING_CLOSURE_PRECISION: '좌표 정밀도 부족',
  BUILDING_CLOSURE_GAP: '허용 간격 초과',
  BUILDING_CLOSURE_NOT_OPEN: '열린 선이 아님',
  BUILDING_CLOSURE_HELD: '검토자가 보류함',
  CALIBRATION_REQUIRED: '좌표 보정 필요',
}

export function buildingReview(candidate: Candidate) {
  const value = candidate.feature?.attributes.building_review
  if (!value || typeof value !== 'object') return null
  const fields = value as Record<string, unknown>
  const strings = (a: unknown) =>
    Array.isArray(a) ? a.filter((v): v is string => typeof v === 'string') : []
  return {
    numbers: strings(fields.numbers),
    floors: Array.isArray(fields.floors)
      ? fields.floors.filter(Number.isSafeInteger)
      : [],
    numberIds: strings(fields.number_evidence_ids),
    floorIds: strings(fields.floor_evidence_ids),
    duplicates: Number(fields.duplicate_count ?? 0),
    closure: fields.closure,
    proposal: fields.zone_proposal as Domain['HeightZoneProposal'] | undefined,
    decision: fields.zone_decision as Domain['HeightZoneDecision'] | undefined,
  }
}

export function CandidateLabel({ candidate: c }: { candidate: Candidate }) {
  const building = buildingReview(c)
  if (!building) return c.feature?.label ?? c.entity?.label ?? c.candidate_id
  return (
    <>
      {building.numbers.map((n) => n + '동').join(' / ') || '건물 외곽선'} ·{' '}
      {building.floors.map((n) => n + '층').join(' / ') || '층수 미확인'}
      {c.entity?.height_zones ? ' · 구역별 높이 가정' : c.entity ? ' · 높이 미확인' : ' · 검토 대기'}
    </>
  )
}

export function candidateReason(code: string) {
  return reasons[code] ?? code
}

export function CadBuildingReview({
  candidate,
  url,
}: {
  candidate: Candidate
  url: (id: string) => string
}) {
  const b = buildingReview(candidate)
  if (!b) return null
  return (
    <div className="cad-building-review" data-testid="building-review">
      <strong><CandidateLabel candidate={candidate} /></strong>
      {b.duplicates > 0 && <p>원본 중복점 {b.duplicates}개 · 원문 정점은 원본 판본에 보존합니다.</p>}
      {candidate.warnings.length > 0 && (
        <p>{candidate.warnings.map(candidateReason).join(' · ')}</p>
      )}
      <nav aria-label="외곽선 내부의 표기 근거">
        {[['동 번호', b.numberIds], ['층수', b.floorIds]].map(([label, ids]) =>
          Array.isArray(ids) && ids.map((id, i) => (
            <a key={label + id} href={url(id)} target="_blank" rel="noreferrer">
              {label} 원문 {i + 1}
            </a>
          )),
        )}
      </nav>
    </div>
  )
}
