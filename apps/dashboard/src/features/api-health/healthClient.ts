import type { HealthLiveResponse } from './types'

export const HEALTH_LIVE_PATH = '/api/v1/health/live'

export type HealthCheckResult =
  | { readonly kind: 'healthy'; readonly health: HealthLiveResponse; readonly latencyMs: number }
  | { readonly kind: 'unreachable'; readonly reason: string }
  | { readonly kind: 'invalid'; readonly reason: string }
  | { readonly kind: 'aborted' }

export interface HealthCheckOptions {
  readonly url: string
  readonly timeoutMs: number
  readonly signal?: AbortSignal | undefined
  readonly fetchFn?: typeof fetch | undefined
  readonly now?: (() => number) | undefined
}

/** Runtime check of the health payload; the API is never trusted blindly. */
export function isHealthLiveResponse(value: unknown): value is HealthLiveResponse {
  if (typeof value !== 'object' || value === null) {
    return false
  }
  const candidate = value as Record<string, unknown>
  return (
    candidate.status === 'ok' &&
    candidate.service === 'debuglens-api' &&
    typeof candidate.version === 'string' &&
    candidate.version.length > 0
  )
}

/**
 * Call the liveness endpoint once and classify the outcome.
 *
 * Never throws: network failures, timeouts, HTTP errors, and malformed
 * payloads are all reported as results.
 */
export async function checkHealth(options: HealthCheckOptions): Promise<HealthCheckResult> {
  const { url, timeoutMs, signal } = options
  const fetchFn = options.fetchFn ?? fetch
  const now = options.now ?? (() => performance.now())

  if (signal?.aborted) {
    return { kind: 'aborted' }
  }
  const controller = new AbortController()
  const timer = setTimeout(() => {
    controller.abort(new DOMException('Health check timed out.', 'TimeoutError'))
  }, timeoutMs)
  const timedOut = () => {
    const reason: unknown = controller.signal.reason
    return reason instanceof DOMException && reason.name === 'TimeoutError'
  }
  const forwardAbort = () => {
    controller.abort()
  }
  signal?.addEventListener('abort', forwardAbort, { once: true })
  const startedAt = now()

  try {
    let response: Response
    try {
      response = await fetchFn(url, {
        method: 'GET',
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        credentials: 'omit',
        signal: controller.signal,
      })
    } catch {
      if (timedOut()) {
        return { kind: 'unreachable', reason: `No response within ${timeoutMs / 1000} s.` }
      }
      if (signal?.aborted) {
        return { kind: 'aborted' }
      }
      return {
        kind: 'unreachable',
        reason: 'The request failed before reaching the API (network error or blocked by CORS).',
      }
    }

    if (!response.ok) {
      return { kind: 'invalid', reason: `The API responded with HTTP ${response.status}.` }
    }
    let payload: unknown
    try {
      payload = await response.json()
    } catch {
      if (timedOut()) {
        return { kind: 'unreachable', reason: `No response within ${timeoutMs / 1000} s.` }
      }
      if (signal?.aborted) {
        return { kind: 'aborted' }
      }
      return { kind: 'invalid', reason: 'The response body is not valid JSON.' }
    }
    if (!isHealthLiveResponse(payload)) {
      return {
        kind: 'invalid',
        reason: 'The response does not match the DebugLens health contract.',
      }
    }
    return { kind: 'healthy', health: payload, latencyMs: Math.max(0, now() - startedAt) }
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', forwardAbort)
  }
}
