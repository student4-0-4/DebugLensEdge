import { OPERATOR_PERMISSIONS, type OperatorPermission, type OperatorSession } from './types'

/** Session storage key of the signed-in operator; the token lives only as long as the tab. */
export const SESSION_STORAGE_KEY = 'debuglens.operator-session'

const OPERATOR_TOKEN = /^dlo_[A-Za-z0-9_-]{43}$/

export interface SessionSnapshot {
  readonly session: OperatorSession | null
  /** The API stopped accepting the token (it was rotated or revoked). */
  readonly expired: boolean
}

/** Whether `value` has the shape of an operator token (the API decides whether it is valid). */
export function isOperatorToken(value: string): boolean {
  return OPERATOR_TOKEN.test(value)
}

function isPermission(value: unknown): value is OperatorPermission {
  return OPERATOR_PERMISSIONS.some((permission) => permission === value)
}

/** A stored session; sessions stored before roles existed have none and are dropped. */
function isOperatorSession(value: unknown): value is OperatorSession {
  if (typeof value !== 'object' || value === null) {
    return false
  }
  const candidate = value as Record<string, unknown>
  return (
    typeof candidate.token === 'string' &&
    isOperatorToken(candidate.token) &&
    typeof candidate.operatorName === 'string' &&
    candidate.operatorName.length > 0 &&
    typeof candidate.role === 'string' &&
    candidate.role.length > 0 &&
    Array.isArray(candidate.permissions) &&
    candidate.permissions.every(isPermission)
  )
}

function readSession(storage: Storage | null): OperatorSession | null {
  if (storage === null) {
    return null
  }
  try {
    const raw = storage.getItem(SESSION_STORAGE_KEY)
    if (raw === null) {
      return null
    }
    const value: unknown = JSON.parse(raw)
    if (isOperatorSession(value)) {
      return {
        token: value.token,
        operatorName: value.operatorName,
        role: value.role,
        permissions: [...value.permissions],
      }
    }
    storage.removeItem(SESSION_STORAGE_KEY)
  } catch {
    // Unreadable or disabled storage: start signed out.
  }
  return null
}

/** The tab's session storage, or null where the browser refuses access to it. */
export function browserSessionStorage(): Storage | null {
  try {
    return window.sessionStorage
  } catch {
    return null
  }
}

/**
 * Keeps the signed-in operator for this browser tab only: in session storage
 * (gone when the tab closes), never in cookies or local storage. Framework
 * independent; React reads it through `useSyncExternalStore`.
 */
export class OperatorSessionStore {
  readonly #storage: Storage | null
  readonly #listeners = new Set<() => void>()
  #snapshot: SessionSnapshot

  constructor(storage: Storage | null) {
    this.#storage = storage
    this.#snapshot = { session: readSession(storage), expired: false }
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener)
    return () => {
      this.#listeners.delete(listener)
    }
  }

  readonly getSnapshot = (): SessionSnapshot => this.#snapshot

  readonly signIn = (session: OperatorSession): void => {
    this.#persist(session)
    this.#publish({ session, expired: false })
  }

  readonly signOut = (): void => {
    this.#persist(null)
    this.#publish({ session: null, expired: false })
  }

  /** Sign out because the API no longer accepts the token. */
  readonly expire = (): void => {
    if (this.#snapshot.session === null) {
      return
    }
    this.#persist(null)
    this.#publish({ session: null, expired: true })
  }

  #persist(session: OperatorSession | null): void {
    if (this.#storage === null) {
      return
    }
    try {
      if (session === null) {
        this.#storage.removeItem(SESSION_STORAGE_KEY)
      } else {
        this.#storage.setItem(SESSION_STORAGE_KEY, JSON.stringify(session))
      }
    } catch {
      // Storage refused: the session lives in memory until the page reloads.
    }
  }

  #publish(snapshot: SessionSnapshot): void {
    this.#snapshot = snapshot
    for (const listener of this.#listeners) {
      listener()
    }
  }
}
