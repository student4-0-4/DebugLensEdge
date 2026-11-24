import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  hangingFetch,
  HEALTHY_PAYLOAD,
  healthyFetch,
  jsonResponse,
  stubFetch,
  unreachableFetch,
} from '../../test/fetchStubs'
import { ApiHealthMonitor } from './apiHealthMonitor'

const INTERVAL_MS = 10_000

function createMonitor(fetchFn: typeof fetch): ApiHealthMonitor {
  return new ApiHealthMonitor({
    healthUrl: 'http://api.test/api/v1/health/live',
    fetchFn,
    intervalMs: INTERVAL_MS,
    timeoutMs: 2_000,
  })
}

describe('ApiHealthMonitor', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('starts in the connecting state', () => {
    const monitor = createMonitor(healthyFetch())

    expect(monitor.getSnapshot()).toMatchObject({
      status: 'connecting',
      checking: false,
      health: null,
      lastCheckedAt: null,
    })
  })

  it('reports connected after a healthy answer', async () => {
    const monitor = createMonitor(healthyFetch())

    await monitor.checkNow()

    const snapshot = monitor.getSnapshot()
    expect(snapshot).toMatchObject({
      status: 'connected',
      checking: false,
      health: HEALTHY_PAYLOAD,
      problem: null,
    })
    expect(snapshot.lastCheckedAt).toBeInstanceOf(Date)
    expect(snapshot.latencyMs).toBeTypeOf('number')
  })

  it('reports disconnected when the API cannot be reached', async () => {
    const monitor = createMonitor(unreachableFetch())

    await monitor.checkNow()

    expect(monitor.getSnapshot()).toMatchObject({ status: 'disconnected', health: null })
    expect(monitor.getSnapshot().problem).toMatch(/network error or blocked by CORS/)
  })

  it('reports an error when the API answers unexpectedly', async () => {
    const monitor = createMonitor(stubFetch(() => jsonResponse({}, 500)))

    await monitor.checkNow()

    expect(monitor.getSnapshot()).toMatchObject({
      status: 'error',
      problem: 'The API responded with HTTP 500.',
    })
  })

  it('polls at the configured interval while started', async () => {
    const fetchFn = healthyFetch()
    const monitor = createMonitor(fetchFn)

    monitor.start()
    await vi.waitFor(() => {
      expect(monitor.getSnapshot().status).toBe('connected')
    })
    expect(fetchFn).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(INTERVAL_MS)
    expect(fetchFn).toHaveBeenCalledTimes(2)
    monitor.stop()
  })

  it('stays connected while re-checking in the background', async () => {
    const fetchFn = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse(HEALTHY_PAYLOAD))
      .mockImplementationOnce(hangingFetch())
    const monitor = createMonitor(fetchFn)

    monitor.start()
    await vi.waitFor(() => {
      expect(monitor.getSnapshot().status).toBe('connected')
    })
    await vi.advanceTimersByTimeAsync(INTERVAL_MS)

    expect(monitor.getSnapshot()).toMatchObject({ status: 'connected', checking: true })
    monitor.stop()
  })

  it('shows connecting during a manual re-check after a failure', async () => {
    const fetchFn = vi
      .fn<typeof fetch>()
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockImplementationOnce(hangingFetch())
    const monitor = createMonitor(fetchFn)
    await monitor.checkNow()
    expect(monitor.getSnapshot().status).toBe('disconnected')

    void monitor.checkNow()

    expect(monitor.getSnapshot()).toMatchObject({ status: 'connecting', checking: true })
    monitor.stop()
  })

  it('stops polling and cancels the check in flight', async () => {
    const fetchFn = hangingFetch()
    const monitor = createMonitor(fetchFn)

    monitor.start()
    expect(fetchFn).toHaveBeenCalledTimes(1)
    const signal = fetchFn.mock.calls[0]?.[1]?.signal
    monitor.stop()

    expect(signal?.aborted).toBe(true)
    expect(monitor.getSnapshot().checking).toBe(false)
    await vi.advanceTimersByTimeAsync(INTERVAL_MS * 3)
    expect(fetchFn).toHaveBeenCalledTimes(1)
  })

  it('notifies subscribers until they unsubscribe', async () => {
    const monitor = createMonitor(healthyFetch())
    const listener = vi.fn()
    const unsubscribe = monitor.subscribe(listener)

    await monitor.checkNow()
    expect(listener).toHaveBeenCalled()

    listener.mockClear()
    unsubscribe()
    await monitor.checkNow()
    expect(listener).not.toHaveBeenCalled()
  })
})
