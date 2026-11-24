import { createContext, use } from 'react'

import type { ApiHealthSnapshot } from './types'

export interface ApiHealthContextValue extends ApiHealthSnapshot {
  /** URL of the liveness endpoint being polled. */
  readonly healthUrl: string
  /** Delay between automatic checks. */
  readonly intervalMs: number
  /** Run a check immediately. */
  readonly checkNow: () => void
}

export const ApiHealthContext = createContext<ApiHealthContextValue | null>(null)

/** Current API connection state. Must be used inside `<ApiHealthProvider>`. */
export function useApiHealth(): ApiHealthContextValue {
  const value = use(ApiHealthContext)
  if (value === null) {
    throw new Error('useApiHealth() must be used inside <ApiHealthProvider>.')
  }
  return value
}
