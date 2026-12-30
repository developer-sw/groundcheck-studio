import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  buildHitIndex,
  repeatIndex,
  type SurfaceClick,
  type Stack,
  type Choice,
} from './sitePicking'
import {
  layerLabels,
  layerOf,
  type Display,
  type Item,
  type Site,
  type ViewLenses,
} from './siteModel'

// This stack belongs to one pointer in a single current view. It is
// deliberately absent from the URL, command state and saved placement.
export function useSiteHits(
  site: Site | undefined,
  items: Item[],
  display: Display,
  enabled: boolean,
  lenses: ViewLenses,
  active: Item | undefined,
  select: (i: Item) => void,
) {
  const { compare, solo, layer, raw, hide, elevation } = display
  const index = useMemo(
    () => buildHitIndex(items, { compare, solo, layer }),
    [items, compare, solo, layer],
  )
  const [stack, setStack] = useState<Stack>()
  const pending = useRef<Stack | undefined>(undefined)
  const clear = useCallback(() => {
    if (pending.current) {
      pending.current = undefined
      setStack(undefined)
    }
  }, [])
  useLayoutEffect(() => {
    lenses.moved = clear
    return () => {
      delete lenses.moved
    }
  }, [lenses, clear])
  useLayoutEffect(clear, [clear, site, enabled, index, raw, hide, elevation])
  useLayoutEffect(() => {
    if (!active) clear()
  }, [active, clear])
  function pointAt(q: SurfaceClick) {
    if (!enabled) return false
    const choices = index(q)
    if (!choices.length) {
      clear()
      return false
    }
    const next = { view: q.view, cursor: q.cursor, choices }
    const start = repeatIndex(pending.current, next, active?.id ?? '')
    if (choices.length > 1) {
      pending.current = next
      setStack(next)
    } else clear()
    select(choices[start].item)
    return true
  }
  return {
    clear,
    pointAt,
    stack:
      enabled && active && stack?.choices.some((c) => c.item === active)
        ? stack
        : undefined,
  }
}
const reasons: Record<Choice['hit'], string> = {
  symbol: '앞쪽 기호',
  edge: '경계',
  inside: '내부',
  outline: '구역 내',
}
export function SiteCandidates({
  stack,
  active,
  select,
  close,
}: {
  stack: Stack
  active: Item
  select: (i: Item) => void
  close: () => void
}) {
  const { choices, view } = stack
  const i = choices.findIndex((c) => c.item === active)
  return (
    <nav
      data-testid="site-candidates"
      aria-label="같은 위치의 조경 원문"
      className="site-box site-actions site-candidates"
    >
      <strong aria-live="polite">
        {view === 'plan' ? '평면' : '입체'} · 같은 자리 {i + 1}/{choices.length}
      </strong>
      <button
        type="button"
        onClick={() => select(choices[(i + 1) % choices.length].item)}
      >
        다음 후보
      </button>
      {choices.map(({ item, hit }) => (
        <button
          type="button"
          key={item.id}
          data-candidate={item.id}
          title={layerLabels[layerOf(item)] + ' · ' + reasons[hit]}
          onClick={() => select(item)}
          aria-pressed={active === item}
        >
          {item.fixture?.kind === 'parking' ? '주차' : item.label} · {item.path}
        </button>
      ))}
      <button type="button" onClick={close}>
        후보 닫기
      </button>
      <small>같은 지점을 다시 누르면 다음 원문이 열립니다.</small>
    </nav>
  )
}
