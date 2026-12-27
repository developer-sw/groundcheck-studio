import { createContext, useContext } from 'react'
import type { Domain } from '@groundcheck/contracts'
import type { Focus } from './siteModel'
export type SunOverlay = {
  study: Domain['SunStudy']
  model: Domain['SunResult']
  index: number
  pick: (index: number) => void
  focus?: Focus
}
export const SunContext = createContext<SunOverlay | null>(null)
export const useSun = () => useContext(SunContext)
