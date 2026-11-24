import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  hangingFetch,
  HEALTHY_PAYLOAD,
  healthyFetch,
  jsonResponse,
  stubFetch,
  unreachableFetch,
} from '../../test/fetchStubs'
import { checkHealth, isHealthLiveResponse } from './healthClient'

const URL = 'http://api.test/api/v1/health/live'

describe('isHealthLiveResponse', () => {
  it('accepts the documented payload', () => {
    expect(isHealthLiveResponse(HEALTHY_PAYLOAD)).toBe(true)
  })

  it.each([
    null,
    'ok',
    {},
    { status: 'ok' },
    { ...HEALTHY_PAYLOAD, status: 'degraded' },
    { ...HEALTHY_PAYLOAD, service: 'another-service' },
    { ...HEALTHY_PAYLOAD, version: '' },
    { ...HEALTHY_PAYLOAD, version: 1 },
  ])('rejects %j', (value) => {
    expect(isHealthLiveResponse(value)).toBe(false)
  })
})

describe('checkHealth', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('reports a healthy API together with the round-trip time', async () => {
    const clock = [100, 112]

    const result = await checkHealth({
      url: URL,
      timeoutMs: 1_000,
      fetchFn: healthyFetch(),
      now: () => clock.shift() ?? 0,
    })

    expect(result).toEqual({ kind: 'healthy', health: HEALTHY_PAYLOAD, latencyMs: 12 })
  })

  it('sends an uncached JSON request without credentials', async () => {
    const fetchFn = healthyFetch()

    await checkHealth({ url: URL, timeoutMs: 1_000, fetchFn })

    expect(fetchFn).toHaveBeenCalledTimes(1)
    const [input, init] = fetchFn.mock.calls[0] ?? []
    expect(input).toBe(URL)
    expect(init).toMatchObject({
      method: 'GET',
      cache: 'no-store',
      credentials: 'omit',
      headers: { Accept: 'application/json' },
    })
  })

  it('reports network failures as unreachable', async () => {
    const result = await checkHealth({ url: URL, timeoutMs: 1_000, fetchFn: unreachableFetch() })

    expect(result).toMatchObject({ kind: 'unreachable' })
  })

  it('reports a missing answer as unreachable once the timeout expires', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })

    const pending = checkHealth({ url: URL, timeoutMs: 1_500, fetchFn: hangingFetch() })
    await vi.advanceTimersByTimeAsync(1_500)

    await expect(pending).resolves.toEqual({
      kind: 'unreachable',
      reason: 'No response within 1.5 s.',
    })
  })

  it('reports HTTP errors as invalid responses', async () => {
    const result = await checkHealth({
      url: URL,
      timeoutMs: 1_000,
      fetchFn: stubFetch(() => jsonResponse({ detail: 'unavailable' }, 503)),
    })

    expect(result).toEqual({ kind: 'invalid', reason: 'The API responded with HTTP 503.' })
  })

  it('reports non-JSON bodies as invalid responses', async () => {
    const result = await checkHealth({
      url: URL,
      timeoutMs: 1_000,
      fetchFn: stubFetch(() => new Response('<!doctype html>', { status: 200 })),
    })

    expect(result).toEqual({ kind: 'invalid', reason: 'The response body is not valid JSON.' })
  })

  it('reports payloads from other services as invalid responses', async () => {
    const result = await checkHealth({
      url: URL,
      timeoutMs: 1_000,
      fetchFn: stubFetch(() => jsonResponse({ status: 'ok', service: 'other', version: '1.0' })),
    })

    expect(result).toEqual({
      kind: 'invalid',
      reason: 'The response does not match the DebugLens health contract.',
    })
  })

  it('reports cancellation as aborted', async () => {
    const controller = new AbortController()

    const pending = checkHealth({
      url: URL,
      timeoutMs: 1_000,
      fetchFn: hangingFetch(),
      signal: controller.signal,
    })
    controller.abort()

    await expect(pending).resolves.toEqual({ kind: 'aborted' })
  })

  it('does not send a request when already cancelled', async () => {
    const fetchFn = healthyFetch()

    const result = await checkHealth({
      url: URL,
      timeoutMs: 1_000,
      fetchFn,
      signal: AbortSignal.abort(),
    })

    expect(result).toEqual({ kind: 'aborted' })
    expect(fetchFn).not.toHaveBeenCalled()
  })
})
