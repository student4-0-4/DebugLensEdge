import { useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'

import { OperatorSessionContext, type OperatorSessionContextValue } from './operatorSessionContext'
import { browserSessionStorage, OperatorSessionStore } from './sessionStore'

interface OperatorSessionProviderProps {
  readonly children: ReactNode
  /** Injected in tests; by default the tab's session storage backs the session. */
  readonly store?: OperatorSessionStore | undefined
  /** Injected in tests; by default the browser's fetch is used. */
  readonly fetchFn?: typeof fetch | undefined
}

const browserFetch: typeof fetch = (input, init) => fetch(input, init)

/** Shares the operator signed in to this tab with every page. */
export function OperatorSessionProvider({
  children,
  store: injected,
  fetchFn = browserFetch,
}: OperatorSessionProviderProps) {
  const [store] = useState(() => injected ?? new OperatorSessionStore(browserSessionStorage()))
  const snapshot = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot)

  const value = useMemo<OperatorSessionContextValue>(
    () => ({
      ...snapshot,
      signIn: store.signIn,
      signOut: store.signOut,
      expire: store.expire,
      fetchFn,
    }),
    [snapshot, store, fetchFn],
  )

  return <OperatorSessionContext value={value}>{children}</OperatorSessionContext>
}
