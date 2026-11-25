import { createContext, use } from 'react'

import type { SessionSnapshot } from './sessionStore'
import type { OperatorSession } from './types'

export interface OperatorSessionContextValue extends SessionSnapshot {
  readonly signIn: (session: OperatorSession) => void
  readonly signOut: () => void
  /** Sign out because the API no longer accepts the token. */
  readonly expire: () => void
  /** Fetch used for the operator endpoints (injected in tests). */
  readonly fetchFn: typeof fetch
}

export const OperatorSessionContext = createContext<OperatorSessionContextValue | null>(null)

/** The signed-in operator, if any. Must be used inside `<OperatorSessionProvider>`. */
export function useOperatorSession(): OperatorSessionContextValue {
  const value = use(OperatorSessionContext)
  if (value === null) {
    throw new Error('useOperatorSession() must be used inside <OperatorSessionProvider>.')
  }
  return value
}
