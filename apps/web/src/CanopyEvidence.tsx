import type { Fixture, Site } from './siteModel'
import { canopyOf, memberTop } from './siteCanopy'

export function CanopyEvidence({ item, site }: { item: Fixture; site: Site }) {
  const measured = canopyOf(item),
    evidence = item.canopy
  const source = site.drawings.find((d) => d.role === 'facility')
  const peers = site.layers.fixtures.filter(
    (f) => f.kind === 'pergola' && f.label === item.label,
  )
  if (!measured?.frame)
    return (
      <p className="site-caution">
        {evidence?.reason ?? '원문 외곽 판독 정보 없음 · 입체 표시 보류'} · 평면
        기호만 검토하세요.
      </p>
    )
  const { frame, leaders, schedule } = measured
  return (
    <section
      className="roof-evidence"
      aria-label="파고라 판독 근거"
      data-testid="canopy-evidence"
      data-version={measured.edition}
    >
      <div className="site-facts">
        <div>
          <b>도면 외곽 · {frame.handle}</b>
          <p>
            {item.width_m.toFixed(3)} × {item.depth_m.toFixed(3)} m · 첫 변 방향{' '}
            {item.angle_deg.toFixed(4)}°
          </p>
          <span>삽입 변환과 평면 보정을 반영한 윤곽</span>
        </div>
        <div>
          <b>입체 표현 가정</b>
          <p>상단 {memberTop(item).toFixed(2)} m · 기준면 대비</p>
          <span>높이·기둥·지붕 살·재료는 미확인</span>
        </div>
      </div>
      {(leaders.length > 0 || schedule.length > 0) && (
        <p>
          {source?.name} · {source?.sha256.slice(0, 12)}
        </p>
      )}
      {leaders.map((l, i) => (
        <p key={i}>
          {l.path === item.path
            ? '이 배치의 인출선'
            : '같은 정의의 다른 배치에서 추정'}{' '}
          · {l.path} · {l.leader} → {l.text} {l.label}
          {l.note && (
            <>
              {' '}
              · 인접 표기 {l.note_text} {l.note}
            </>
          )}
        </p>
      ))}
      <p>
        같은 명칭의 모형 기호 {peers.length}곳 · 상세 안{' '}
        {peers.filter((f) => f.inside_detail).length}곳 · 밖{' '}
        {peers.filter((f) => !f.inside_detail).length}곳
        {schedule.map((r) => (
          <span key={r.cell}>
            {' '}
            · 종이 공간 표 {r.value} ({r.label} / {r.cell})
          </span>
        ))}
        {schedule.length !== 1 || schedule[0].value !== peers.length
          ? ' · 수량 대조 필요'
          : ' · 기호 기준 대조'}
      </p>
    </section>
  )
}
