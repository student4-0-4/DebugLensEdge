import { useCallback, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'

import { OperatorSessionContext, type OperatorSessionContextValue } from './operatorSessionContext'
import { getJson, OPERATOR_PATH, parseOperator } from './queryClient'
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

  const refresh = useCallback(async () => {
    const session = store.getSnapshot().session
    if (session === null) {
      return
    }
    const result = await getJson(OPERATOR_PATH, parseOperator, { token: session.token, fetchFn })
    if (store.getSnapshot().session?.token !== session.token) {
      return // signed out or in again meanwhile
    }
    if (result.kind === 'ok') {
      store.signIn({
        token: session.token,
        operatorName: result.data.name,
        role: result.data.role,
        permissions: result.data.permissions,
      })
    } else if (result.kind === 'unauthorized') {
      store.expire()
    }
  }, [store, fetchFn])

  const value = useMemo<OperatorSessionContextValue>(
    () => ({
      ...snapshot,
      signIn: store.signIn,
      signOut: store.signOut,
      expire: store.expire,
      refresh,
      fetchFn,
    }),
    [snapshot, store, refresh, fetchFn],
  )

  return <OperatorSessionContext value={value}>{children}</OperatorSessionContext>
}
