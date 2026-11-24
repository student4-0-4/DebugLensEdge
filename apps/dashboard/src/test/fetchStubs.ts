import { vi, type Mock } from 'vitest'

export const HEALTHY_PAYLOAD = {
  status: 'ok',
  service: 'debuglens-api',
  version: '0.1.0',
} as const

export type FetchMock = Mock<typeof fetch>

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/** A fetch that answers each request with a fresh response from `respond`. */
export function stubFetch(respond: () => Response): FetchMock {
  return vi.fn<typeof fetch>(() => Promise.resolve(respond()))
}

/** A fetch backed by a healthy API reporting `version`. */
export function healthyFetch(version: string = HEALTHY_PAYLOAD.version): FetchMock {
  return stubFetch(() => jsonResponse({ ...HEALTHY_PAYLOAD, version }))
}

/** A fetch failing the way browsers fail for unreachable servers or CORS denials. */
export function unreachableFetch(): FetchMock {
  return vi.fn<typeof fetch>(() => Promise.reject(new TypeError('Failed to fetch')))
}

/** A fetch that never answers but, like the real one, rejects once aborted. */
export function hangingFetch(): FetchMock {
  return vi.fn<typeof fetch>(
    (_input, init) =>
      new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener(
          'abort',
          () => {
            reject(new DOMException('The operation was aborted.', 'AbortError'))
          },
          { once: true },
        )
      }),
  )
}
