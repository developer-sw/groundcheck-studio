import type { Campus } from './campusEvidence'
import type { Block } from './campusGeometry'
import { useLandscape } from './siteModel'
import { distance, formatXY } from './buildingLines'
import type { Item } from './siteModel'

// Do not assign nearby labels to the closest tower. Present all probes in
// the same window, with their distances from the finite footprint.
function nearbyLetters(block: Block, items: Item[]) {
  const labels = items.filter((v) => v.annex?.label)
  const hull = block.shape[0]
  return labels
    .map((item) => ({
      item,
      distance: Math.min(
        ...hull.map((p, j) =>
          distance(item.xy, p, hull[(j + 1) % hull.length]),
        ),
      ),
    }))
    .filter((v) => v.distance <= 20)
    .sort((a, b) => a.distance - b.distance)
}

export function EntranceMenu({ c }: { c: Campus }) {
  if (!c.library) return null
  return (
    <select
      aria-label="동별 출입부 대조"
      data-testid="entrance-menu"
      value=""
      onChange={(e) => {
        const block = c.library?.buildings.find((b) => b.id === e.target.value)
        if (block) c.enter(block, 'entry')
      }}
    >
      <option value="" disabled>
        출입부 대조
      </option>
      {c.library.buildings.map((b) => (
        <option key={b.id} value={b.id}>
          {b.entity.label} · 출입부
        </option>
      ))}
    </select>
  )
}

function SignSchedule() {
  const site = useLandscape()?.site
  const rows = site?.layers.annex?.schedule
  if (!site || !rows?.length) return null
  const drawing = site.drawings.find((i) => i.role === 'facility')
  return (
    <details className="entry-schedule">
      <summary>출입부 표지 수량표 · 설치 위치와 구분</summary>
      <p>
        시설물도 종이 공간에 적힌 표지 수량입니다. 출입구 수나 설치 좌표로
        사용하지 않습니다.
      </p>
      <table>
        <thead>
          <tr>
            <th>판본 · 기호</th>
            <th>시설명</th>
            <th>수량</th>
            <th>단위</th>
            <th>비고</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.layout + r.name.handle} data-sign={r.name.handle}>
              <td>
                {r.layout} · {r.symbol?.text || '—'}{' '}
                <code>{r.symbol?.handle}</code>
              </td>
              <td>
                {r.name.text} <code>{r.name.handle}</code>
                {r.placements.length > 0 && (
                  <div>
                    같은 명칭의 모형 문자 · {r.placements.join(', ')} (설치점
                    미확인)
                  </div>
                )}
              </td>
              <td>
                {r.count.text} <code>{r.count.handle}</code>
              </td>
              <td>
                {r.unit.text} <code>{r.unit.handle}</code>
              </td>
              <td>
                {r.note?.text ?? '—'} <code>{r.note?.handle}</code>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {drawing && (
        <p>
          시설물도 {drawing.name} · {drawing.source_version_id} ·{' '}
          {drawing.sha256}
        </p>
      )}
    </details>
  )
}

type Choice = { id: string; handle: string; layer: string }

function Paths({
  c,
  title,
  items,
}: {
  c: Campus
  title: string
  items: Choice[]
}) {
  return items.length ? (
    <label>
      {title}
      <select
        aria-label={title}
        value={items.find((v) => v.id === c.hit?.id)?.id ?? ''}
        onChange={(e) => c.search(e.target.value)}
      >
        <option value="" disabled>
          {items.length}개 · 원선 선택
        </option>
        {items.map((v) => (
          <option value={v.id} key={v.id}>
            {v.handle} · {v.layer}
          </option>
        ))}
      </select>
    </label>
  ) : (
    <span>{title} · 미발견</span>
  )
}

export function EntranceProof({ c, b }: { c: Campus; b: Block }) {
  const state = useLandscape()
  const e = c.entrance
  if (!e || !state) return null
  const nearby = nearbyLetters(b, state.items)
  return (
    <section
      className="entry-proof"
      data-testid="entry-proof"
      data-tower={b.id}
    >
      <div className="cv-row">
        <strong>{b.entity.label} 출입부 근거</strong>
        <span className="entry-wait">
          자료 부족 · 출입문 위치·수량·유효 폭 보류
        </span>
        {e.tiles.length ? (
          <button onClick={() => c.enter(b, 'tiles')}>
            점자블록 {e.tiles.length}개 · 원문 확인
          </button>
        ) : (
          <span>점자블록 미발견</span>
        )}
        {e.passage.length > 0 && (
          <button onClick={() => c.enter(b, 'passage')}>
            필로티 표기 · 단면 보류 근거
          </button>
        )}
        {b.extensions.length > 0 && (
          <button onClick={() => c.enter(b, 'projection')}>
            돌출 평면 · 수직 범위 보류
          </button>
        )}
      </div>
      <div className="cv-row">
        {c.entryQuery.isError ? (
          <button type="button" onClick={() => c.entryQuery.refetch()}>
            내부선 조회 실패 · 재시도
          </button>
        ) : c.entryQuery.isPending ? (
          '내부 원선 대조 중…'
        ) : e.source ? (
          <Paths c={c} items={e.opened} title="개구 기호 후보" />
        ) : (
          <span>원본 판본·보정 대응 미확인 · 내부선 보류</span>
        )}
        <Paths c={c} items={e.plan} title="접근선 후보" />
        {e.fills.length > 0 && (
          <Paths c={c} items={e.fills} title="관련 해치" />
        )}
        <Paths c={c} items={e.guides} title="지시선 계열" />
        <span>
          {e.names.length
            ? '출입 문자 후보 · ' +
              e.names.map((t) => t.text + ' ' + t.handle).join(' / ')
            : '직접적인 출입 문자 미발견'}
        </span>
      </div>
      {nearby.length > 0 && (
        <div className="cv-row">
          <b>20 m 이내 인근 문자 · 동 소속 미확인</b>
          {nearby.map(({ item, distance }) => (
            <button
              type="button"
              data-letter={item.id}
              key={item.id}
              onClick={() => state.locate(item)}
            >
              {item.label} · {item.path} · 외곽까지 {distance.toFixed(3)} m
            </button>
          ))}
        </div>
      )}
      {e.fills.map((v) => (
        <div key={v.id} className="cv-row" data-plan-hatch={v.handle}>
          <span>
            해치 {v.handle} ·{' '}
            {v.boundaries.length
              ? '참조 경계 ' + v.boundaries.join(', ')
              : '경계 참조 미확인'}{' '}
            · 별도 접근선으로 세지 않음
          </span>
        </div>
      ))}
      {c.opening && e.source && (
        <div className="cv-row" data-opening={c.opening.id}>
          <strong>
            {c.opening.handle} · {c.opening.layer}
          </strong>
          <span>
            {e.source.insert_path.join(' → ')} → 정의 {e.source.definition_id}
          </span>
          <span>{c.opening.ends.map(formatXY).join(' → ')} m</span>
          <details>
            <summary>개구 원선 판본 확인</summary>
            <div>모형 공간 · {c.opening.id}</div>
            <div>
              원문 변환본 {e.source.source_version_id} ·{' '}
              {e.source.source_sha256}
            </div>
            <div>
              보정 {e.source.calibration_id} · 장면{' '}
              {state.site.scene_revision_id} · 검토{' '}
              {state.site.review_context_id}
            </div>
            {e.source.originals.map((o) => (
              <div key={o.conversion_id}>
                원본 {o.source_version_id} · {o.sha256}
              </div>
            ))}
          </details>
        </div>
      )}
      <p>
        보라색은 개구 계열 원선입니다. 교차 기호와 지시선만으로 문이나 통행을
        판단할 수 없습니다. 접근선은 본도 외곽 1 m 이내 원선을 대조했습니다.
      </p>
      <SignSchedule />
    </section>
  )
}
