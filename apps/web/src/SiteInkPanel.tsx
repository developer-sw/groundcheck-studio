import type { Domain } from '@groundcheck/contracts'
import type { Landscape } from './siteModel'

const mm = (m: number) => (m * 1000).toFixed(6)
const coords = (v: number[]) => v.map((n) => n.toFixed(6)).join(' / ')
const angle = (a: number) => ((180 * a) / Math.PI).toFixed(6)
function Trace({
  value: t,
  caption,
}: {
  value: Domain['SiteInkTrace']
  caption: string
}) {
  const arcs = t.edges.filter((e) => e.kind === 'arc')
  const ellipse = t.edges.find((e) => e.kind === 'ellipse')
  return (
    <div>
      <strong>
        {caption} · {t.handle}
      </strong>
      　{t.kind} · {t.layer}
      {t.stroke_m != null && <> · 원문 획 폭 {mm(t.stroke_m)} mm</>}
      <br />
      {ellipse?.major && ellipse.minor && ellipse.center ? (
        <>
          타원 중심 {coords(ellipse.center)} m · 반장축{' '}
          {Math.hypot(...ellipse.major).toFixed(6)} m · 반단축{' '}
          {Math.hypot(...ellipse.minor).toFixed(6)} m · 장축 방향{' '}
          {angle(Math.atan2(ellipse.major[1], ellipse.major[0]))}°
        </>
      ) : (
        <>
          원선 {t.edges.length}구간 · 유효 원호 {arcs.length}개
        </>
      )}
      {t.issues.map((s, k) => (
        <p key={k} className="site-caution">
          {s}
        </p>
      ))}
      <details>
        <summary>진행 방향과 구간별 원선</summary>
        <div>
          프로젝트 평면 m · 법선 {t.normal.join(' / ')} · 양의 회전은 반시계
          방향
        </div>
        <ol start={0}>
          {t.edges.map((e, i) => (
            <li key={i}>
              {
                {
                  zero: '길이 0인 현',
                  tiny: '극소 현',
                  arc: '원호',
                  ellipse: '타원',
                  line: '직선',
                }[e.kind]
              }
              　{coords(e.start)} → {coords(e.end)}
              {e.bulge !== undefined && <> · bulge {e.bulge}</>}
              {e.chord_units !== undefined && (
                <> · 변환본 현 {e.chord_units} 도면 단위</>
              )}
              {e.center && <> · 중심 {coords(e.center)} m</>}
              {e.radius_m !== undefined && (
                <> · 반경 {e.radius_m.toFixed(9)} m</>
              )}
              {e.major && (
                <>
                  {' '}
                  · 주축 벡터 {coords(e.major)} · 축비 {e.ratio}
                </>
              )}
              {e.start_rad !== undefined && <> · 시작 {angle(e.start_rad)}°</>}
              {e.sweep_rad !== undefined && <> · 회전 {angle(e.sweep_rad)}°</>}
            </li>
          ))}
        </ol>
      </details>
    </div>
  )
}

export function SiteInkPanel({ state }: { state: Landscape }) {
  const x = state.active
  if (!x) return null
  const a = x.ink,
    f = x.symbol,
    other = a?.compare
  if (!a && !f) {
    const warnings = state.site.layers.plan_review?.warnings
    return warnings?.length && (x.fixture || x.area) ? (
      <p className="site-caution">{warnings.join(' ')}</p>
    ) : null
  }
  const base = state.site.drawings.find((s) => s.role === 'base')
  return (
    <section
      className="site-ink"
      aria-label="배치 원선 대조"
      data-testid="site-ink"
      data-site-id={x.id}
    >
      {a && (
        <>
          <div className="site-actions">
            <b>모형 공간 · 원선 검토</b>
            {(a.base || a.hatches.length > 0) && (
              <button
                aria-pressed={state.overlay}
                onClick={state.toggleOverlay}
              >
                {a.base ? '건축 기준' : '해치'} 겹쳐 보기
              </button>
            )}
            <span>
              선택 외곽은 실선{state.overlay ? ' · 대조 원문은 청색 파선' : ''}{' '}
              · 승인 형상과 합계는 그대로 유지
            </span>
          </div>
          {a.reason && <p className="site-caution">{a.reason}</p>}
          {!a.source.edges.length ? (
            <p className="site-caution">
              세부 원선 확인 불가 · 표시 외곽만 강조합니다.
            </p>
          ) : (
            (x.area?.repaired || !a.source.closed) && (
              <p className="site-caution">
                원선만 선택 가능 · 내부 면적 확정 보류
              </p>
            )
          )}
          {other && (
            <p>
              정점 최대 편차 {mm(other.max_vertex_m)} mm · 평균 이동량 X{' '}
              {mm(other.translation_m[0])}, Y {mm(other.translation_m[1])} mm
              <br />
              비교용 이동 제거 후 정점 {mm(other.residual_m)} mm · 구간 중점
              최대 {mm(other.midpoint_m)} mm
              {other.midpoint_m > 1e-7 && (
                <>
                  {' '}
                  · 상세 {other.worst_edge}번 / 건축 {other.base_edge}번 (0부터)
                </>
              )}{' '}
              · 원본 좌표 유지
            </p>
          )}
          <div className="site-facts">
            <Trace
              value={a.source}
              caption={a.drawing === 'green' ? '구적' : '시설 상세'}
            />
            {a.base && (
              <Trace
                value={a.base}
                caption={
                  '건축 기준 ' + base?.name + ' ' + base?.sha256.slice(0, 12)
                }
              />
            )}
            {a.hatches.map((h) => (
              <Trace
                key={h.handle}
                value={h}
                caption="연결 해치 · 별도 합산 제외"
              />
            ))}
          </div>
        </>
      )}
      {f && (
        <>
          <b>
            모형 공간 · 배치 {f.path} · 정의 {f.insert.definition_id} · BLOCK{' '}
            {f.insert.block_handle}
          </b>
          {x.fixture?.kind === 'parking' && (
            <>　주차 평면 기호 · 실제 대수 미확정</>
          )}
          <p>
            부호 있는 배율 {f.insert.scale.join(' / ')}　기준점{' '}
            {coords(f.insert.base)}　법선 {f.insert.extrusion.join(' / ')}　회전{' '}
            {f.insert.rotation_deg.toFixed(6)}°
          </p>
          <details>
            <summary>
              표시선 {f.children.length}개 · 자식 원문 및 삽입 경로
            </summary>
            {f.children.map((c, i) => (
              <p key={i}>
                {[
                  f.path,
                  ...c.chain.map(
                    (e) =>
                      e.handle + (e.cell ? '[' + e.cell.join(',') + ']' : ''),
                  ),
                  c.handle,
                ].join(' → ')}{' '}
                · {c.layer} · {c.kind}
                {c.closed ? ' · 폐합' : ''}
              </p>
            ))}
          </details>
        </>
      )}
    </section>
  )
}
