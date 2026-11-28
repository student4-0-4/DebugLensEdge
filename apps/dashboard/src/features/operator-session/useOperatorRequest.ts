import { useEffect, useState } from 'react'

import { useOperatorSession } from './operatorSessionContext'
import { getJson } from './queryClient'

export type RequestState<T> =
  | { readonly status: 'loading' }
  | { readonly status: 'ready'; readonly data: T }
  | { readonly status: 'failed'; readonly reason: string }

const LOADING = { status: 'loading' } as const

/**
 * Load an operator endpoint for the signed-in operator, again whenever `path`
 * or `reloadKey` changes. A `401` signs the operator out of the tab; a `403`
 * (the role changed since sign-in) makes the session read the role again.
 *
 * `parse` must be a stable function (defined at module level).
 */
export function useOperatorRequest<T>(
  path: string,
  parse: (value: unknown) => T | null,
  reloadKey = 0,
): RequestState<T> {
  const { session, fetchFn, expire, refresh } = useOperatorSession()
  const token = session?.token ?? null
  const requestKey = `${path}#${reloadKey}#${token ?? ''}`
  const [result, setResult] = useState<{
    readonly key: string
    readonly state: RequestState<T>
  } | null>(null)

  useEffect(() => {
    if (token === null) {
      return
    }
    const controller = new AbortController()
    void getJson(path, parse, { token, fetchFn, signal: controller.signal }).then((outcome) => {
      if (outcome.kind === 'aborted') {
        return
      }
      if (outcome.kind === 'unauthorized') {
        expire()
        return
      }
      if (outcome.kind === 'failed' && outcome.forbidden === true) {
        void refresh()
      }
      setResult({
        key: requestKey,
        state:
          outcome.kind === 'ok'
            ? { status: 'ready', data: outcome.data }
            : { status: 'failed', reason: outcome.reason },
      })
    })
    return () => {
      controller.abort()
    }
  }, [path, parse, token, fetchFn, expire, refresh, requestKey])

  return result !== null && result.key === requestKey ? result.state : LOADING
}
