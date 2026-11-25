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

type Route = (url: URL, init: RequestInit | undefined) => Response

function requestUrl(input: RequestInfo | URL): URL {
  if (typeof input === 'string') {
    return new URL(input)
  }
  return new URL(input instanceof URL ? input.href : input.url)
}

/** A fetch that answers by path (the query string goes to the route); other paths get 404. */
export function routeFetch(routes: Readonly<Record<string, Route>>): FetchMock {
  return vi.fn<typeof fetch>((input, init) => {
    const url = requestUrl(input)
    const route = routes[url.pathname]
    return Promise.resolve(
      route === undefined
        ? jsonResponse({ type: 'about:blank', title: 'Not Found', status: 404 }, 404)
        : route(url, init),
    )
  })
}

/** The URLs a fetch mock was called with, in order. */
export function requestedUrls(fetchMock: FetchMock): string[] {
  return fetchMock.mock.calls.map(([input]) => requestUrl(input).href)
}

/** The Authorization header that a recorded fetch call sent. */
export function authorizationOf(init: RequestInit | undefined): string | null {
  return new Headers(init?.headers).get('Authorization')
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
