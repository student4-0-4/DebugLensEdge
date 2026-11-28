import { createContext, use } from 'react'

import type { SessionSnapshot } from './sessionStore'
import type { OperatorPermission, OperatorSession } from './types'

export interface OperatorSessionContextValue extends SessionSnapshot {
  readonly signIn: (session: OperatorSession) => void
  readonly signOut: () => void
  /** Sign out because the API no longer accepts the token. */
  readonly expire: () => void
  /** Read the operator's role again, for example after the API refused a request for it. */
  readonly refresh: () => Promise<void>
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

/**
 * Whether the signed-in operator's role permits `permission`, as the API said
 * at sign-in (ADR-016). The API checks again on every request.
 */
export function mayDo(session: OperatorSession | null, permission: OperatorPermission): boolean {
  return session?.permissions.includes(permission) ?? false
}
