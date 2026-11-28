import { describe, expect, it } from 'vitest'

import { authorizationOf, jsonResponse, stubFetch, unreachableFetch } from '../../test/fetchStubs'
import { storedEvent } from '../../test/eventFixtures'
import { TEST_OPERATOR_TOKEN } from '../../test/renderApp'
import { summarizeEvent } from './eventSummary'
import {
  eventsPath,
  getJson,
  OPERATOR_PATH,
  parseDevices,
  parseEventPage,
  parseOperator,
} from './queryClient'

const CONFIG = { baseUrl: 'http://api.test', configurationWarning: null }

describe('getJson', () => {
  it('sends the operator token as a bearer header, without cookies or caching', async () => {
    const fetchFn = stubFetch(() =>
      jsonResponse({ name: 'alice', role: 'viewer', permissions: ['read_data'] }),
    )

    const result = await getJson(OPERATOR_PATH, parseOperator, {
      token: TEST_OPERATOR_TOKEN,
      fetchFn,
      config: CONFIG,
    })

    expect(result).toEqual({
      kind: 'ok',
      data: { name: 'alice', role: 'viewer', permissions: ['read_data'] },
    })
    const [url, init] = fetchFn.mock.calls[0] ?? []
    expect(url).toBe('http://api.test/api/v1/operators/me')
    expect(authorizationOf(init)).toBe(`Bearer ${TEST_OPERATOR_TOKEN}`)
    expect(init?.credentials).toBe('omit')
    expect(init?.cache).toBe('no-store')
  })

  it.each([
    [() => jsonResponse({ status: 401 }, 401), { kind: 'unauthorized' }],
    [
      () => jsonResponse({ status: 503 }, 503),
      { kind: 'failed', reason: 'The API responded with HTTP 503.' },
    ],
    [
      () => new Response('<html>', { status: 200 }),
      { kind: 'failed', reason: 'The response body is not valid JSON.' },
    ],
    [
      () => jsonResponse({ name: 42 }),
      { kind: 'failed', reason: 'The response does not match the DebugLens API contract.' },
    ],
  ])('classifies unusable answers (%#)', async (respond, expected) => {
    const result = await getJson(OPERATOR_PATH, parseOperator, {
      token: TEST_OPERATOR_TOKEN,
      fetchFn: stubFetch(respond),
      config: CONFIG,
    })

    expect(result).toEqual(expected)
  })

  it('reports an unreachable API', async () => {
    const result = await getJson(OPERATOR_PATH, parseOperator, {
      token: TEST_OPERATOR_TOKEN,
      fetchFn: unreachableFetch(),
      config: CONFIG,
    })

    expect(result.kind).toBe('failed')
  })
})

describe('payload validation', () => {
  it('accepts the documented device list', () => {
    const devices = parseDevices({
      devices: [
        {
          device_id: 'node-1',
          status: 'active',
          registered_at: '2026-11-25T10:00:00Z',
          token_issued_at: '2026-11-25T10:00:00Z',
          revoked_at: null,
          event_count: 3,
          last_received_at: null,
        },
      ],
    })

    expect(devices).toEqual([
      {
        deviceId: 'node-1',
        status: 'active',
        registeredAt: '2026-11-25T10:00:00Z',
        tokenIssuedAt: '2026-11-25T10:00:00Z',
        revokedAt: null,
        eventCount: 3,
        lastReceivedAt: null,
      },
    ])
  })

  it.each([
    null,
    { devices: 'none' },
    { devices: [{ device_id: 'node-1', status: 'unknown' }] },
    { devices: [{ device_id: 'node-1', status: 'active', event_count: '3' }] },
  ])('rejects other device payloads (%#)', (payload) => {
    expect(parseDevices(payload)).toBeNull()
  })

  it('reads stored events and keeps their whole document', () => {
    const page = parseEventPage({ events: [storedEvent()], next_cursor: 'abc' })

    expect(page?.nextCursor).toBe('abc')
    expect(page?.events[0]).toMatchObject({
      eventId: '0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11',
      kind: 'telemetry',
      severity: 'info',
      deviceId: 'node-1',
      receivedAt: '2026-11-25T12:00:01Z',
      summary: 'temperature = 21.5 Cel',
    })
    expect(page?.events[0]?.document.schema_version).toBe('1.0')
  })

  it.each([
    { events: [storedEvent({ kind: 'metric' })], next_cursor: null },
    { events: [storedEvent({ severity: 'loud' })], next_cursor: null },
    { events: [storedEvent({ source: {} })], next_cursor: null },
    { events: [{ event: {} }], next_cursor: null },
    { events: [], next_cursor: 7 },
  ])('rejects other event payloads (%#)', (payload) => {
    expect(parseEventPage(payload)).toBeNull()
  })
})

describe('eventsPath', () => {
  it('lists only the filters that are set', () => {
    expect(eventsPath({})).toBe('/api/v1/events?limit=50')
    expect(
      eventsPath({ deviceId: 'plant/line 2', kind: 'log', minSeverity: 'warning' }, 'next', 10),
    ).toBe(
      '/api/v1/events?device_id=plant%2Fline+2&kind=log&min_severity=warning&limit=10&cursor=next',
    )
  })
})

describe('summarizeEvent', () => {
  it('describes telemetry, logs, and security events in one line', () => {
    expect(summarizeEvent('telemetry', { metric: 'rssi', value: -71 })).toBe('rssi = -71')
    expect(summarizeEvent('log', { message: 'first line\nsecond line' })).toBe('first line')
    expect(
      summarizeEvent('security', {
        category: 'authentication',
        action: 'login',
        outcome: 'failure',
      }),
    ).toBe('authentication: login (failure)')
  })

  it('shortens long messages', () => {
    const summary = summarizeEvent('log', { message: 'x'.repeat(500) })

    expect(summary).toHaveLength(160)
    expect(summary.endsWith('…')).toBe(true)
  })
})
