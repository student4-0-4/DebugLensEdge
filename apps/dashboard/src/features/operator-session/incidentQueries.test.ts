import { describe, expect, it, vi } from 'vitest'

import { storedEvent } from '../../test/eventFixtures'
import { requestedUrls } from '../../test/fetchStubs'
import {
  capsuleFileName,
  getBlob,
  incidentCapsulePath,
  incidentPath,
  incidentsPath,
  parseIncidentDetail,
  parseIncidentPage,
} from './queryClient'

const INCIDENT = {
  incident_id: '0194a1b2-0000-7000-8000-0000000000a1',
  severity: 'error',
  first_seen_at: '2026-11-26T12:00:00Z',
  last_seen_at: '2026-11-26T12:10:00Z',
  finding_count: 2,
  device_ids: ['gateway-01'],
  device_count: 1,
  titles: ['Overheating', 'Application errors'],
  hypothesis_count: 1,
  created_at: '2026-11-26T12:10:01Z',
  updated_at: '2026-11-26T12:10:01Z',
}

const FINDING = {
  finding_id: '0194a1b2-0000-7000-8000-000000000001',
  rule_id: 'health.overheating',
  title: 'Overheating',
  severity: 'error',
  device_id: 'gateway-01',
  first_seen_at: '2026-11-26T12:00:00Z',
  last_seen_at: '2026-11-26T12:00:00Z',
  event_count: 1,
  created_at: '2026-11-26T12:00:01Z',
  updated_at: '2026-11-26T12:00:01Z',
}

const HYPOTHESIS = {
  rank: 1,
  basis: 'trace',
  relation: null,
  trace_id: '4bf92f3577b34da6a3ce929d0e0e4736',
  cause_finding_id: null,
  cause_event: {
    event_id: '0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11',
    device_id: 'gateway-01',
    kind: 'log',
    name: 'fan.stalled',
    severity: 'warning',
    occurred_at: '2026-11-26T11:59:00Z',
  },
  effect_finding_ids: [FINDING.finding_id],
  evidence_event_ids: ['0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11'],
}

function detail(overrides: Record<string, unknown> = {}) {
  return {
    ...INCIDENT,
    findings: [FINDING],
    hypotheses: [HYPOTHESIS],
    cited_events: [storedEvent()],
    trace_ids: ['4bf92f3577b34da6a3ce929d0e0e4736'],
    trace_events: [{ ...storedEvent(), finding_ids: [FINDING.finding_id] }],
    ...overrides,
  }
}

describe('parseIncidentPage', () => {
  it('reads incidents and the next cursor', () => {
    const page = parseIncidentPage({ incidents: [INCIDENT], next_cursor: 'next' })

    expect(page).toEqual({
      incidents: [
        {
          incidentId: INCIDENT.incident_id,
          severity: 'error',
          firstSeenAt: '2026-11-26T12:00:00Z',
          lastSeenAt: '2026-11-26T12:10:00Z',
          findingCount: 2,
          deviceIds: ['gateway-01'],
          deviceCount: 1,
          titles: ['Overheating', 'Application errors'],
          hypothesisCount: 1,
          createdAt: '2026-11-26T12:10:01Z',
          updatedAt: '2026-11-26T12:10:01Z',
        },
      ],
      nextCursor: 'next',
    })
  })

  it.each([
    { incidents: [] },
    { incidents: [{ ...INCIDENT, severity: 'fatal' }], next_cursor: null },
    { incidents: [{ ...INCIDENT, device_ids: 'gateway-01' }], next_cursor: null },
    { incidents: [{ ...INCIDENT, titles: [''] }], next_cursor: null },
    { incidents: [{ ...INCIDENT, finding_count: -1 }], next_cursor: null },
  ])('refuses a payload outside the contract: %o', (payload) => {
    expect(parseIncidentPage(payload)).toBeNull()
  })
})

describe('parseIncidentDetail', () => {
  it('reads findings, hypotheses, cited events, and the trace context', () => {
    const incident = parseIncidentDetail(detail())

    expect(incident?.findings.map((finding) => finding.findingId)).toEqual([FINDING.finding_id])
    expect(incident?.hypotheses).toEqual([
      {
        rank: 1,
        basis: 'trace',
        relation: null,
        traceId: '4bf92f3577b34da6a3ce929d0e0e4736',
        causeFindingId: null,
        causeEvent: {
          eventId: '0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11',
          deviceId: 'gateway-01',
          kind: 'log',
          name: 'fan.stalled',
          severity: 'warning',
          occurredAt: '2026-11-26T11:59:00Z',
        },
        effectFindingIds: [FINDING.finding_id],
        evidenceEventIds: ['0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11'],
      },
    ])
    expect(incident?.citedEvents).toHaveLength(1)
    expect(incident?.traceIds).toEqual(['4bf92f3577b34da6a3ce929d0e0e4736'])
    expect(incident?.traceEvents[0]?.findingIds).toEqual([FINDING.finding_id])
  })

  it('reads a declared relation', () => {
    const incident = parseIncidentDetail(
      detail({
        hypotheses: [
          {
            ...HYPOTHESIS,
            basis: 'declared',
            trace_id: null,
            relation: { rule_id: 'heat-causes-errors', title: 'Heat', description: 'Why.' },
          },
        ],
      }),
    )

    expect(incident?.hypotheses[0]?.relation).toEqual({
      ruleId: 'heat-causes-errors',
      title: 'Heat',
      description: 'Why.',
    })
  })

  it.each([
    detail({ findings: [{ ...FINDING, severity: 'fatal' }] }),
    detail({ hypotheses: [{ ...HYPOTHESIS, basis: 'hunch' }] }),
    detail({ hypotheses: [{ ...HYPOTHESIS, relation: { rule_id: 'x' } }] }),
    detail({ hypotheses: [{ ...HYPOTHESIS, cause_event: { name: 'x' } }] }),
    detail({ hypotheses: [{ ...HYPOTHESIS, effect_finding_ids: [7] }] }),
    detail({ cited_events: [{ event: {} }] }),
    detail({ trace_ids: [1] }),
    detail({ trace_events: [storedEvent()] }),
    detail({ trace_events: [{ ...storedEvent(), finding_ids: [''] }] }),
    { ...INCIDENT },
  ])('refuses a payload outside the contract: %#', (payload) => {
    expect(parseIncidentDetail(payload)).toBeNull()
  })
})

describe('getBlob', () => {
  const options = {
    token: 'dlo_token',
    config: { baseUrl: 'http://127.0.0.1:8000', configurationWarning: null },
  }

  it('returns the file of a successful response', async () => {
    const fetchFn = vi.fn<typeof fetch>(() =>
      Promise.resolve(new Response('zip', { headers: { 'Content-Type': 'application/zip' } })),
    )

    const result = await getBlob('/api/v1/incidents/x/capsule', { ...options, fetchFn })

    expect(result.kind).toBe('ok')
    expect(result.kind === 'ok' ? await result.data.text() : null).toBe('zip')
    expect(requestedUrls(fetchFn)).toEqual(['http://127.0.0.1:8000/api/v1/incidents/x/capsule'])
    const [, init] = fetchFn.mock.calls[0] ?? []
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer dlo_token')
    expect(init?.credentials).toBe('omit')
  })

  it.each([
    [401, { kind: 'unauthorized' }],
    [404, { kind: 'failed', reason: 'The API responded with HTTP 404.' }],
  ])('reports HTTP %d', async (status, expected) => {
    const fetchFn = vi.fn<typeof fetch>(() => Promise.resolve(new Response('', { status })))

    expect(await getBlob('/api/v1/incidents/x/capsule', { ...options, fetchFn })).toEqual(expected)
  })

  it('reports an unreachable API', async () => {
    const fetchFn = vi.fn<typeof fetch>(() => Promise.reject(new TypeError('Failed to fetch')))

    expect((await getBlob('/x', { ...options, fetchFn })).kind).toBe('failed')
  })
})

describe('incident paths', () => {
  it('names the capsule of an incident', () => {
    expect(incidentCapsulePath('abc')).toBe('/api/v1/incidents/abc/capsule')
    expect(capsuleFileName('abc')).toBe('debuglens-capsule-abc.zip')
  })

  it('builds the list path with filters, limit, and cursor', () => {
    expect(incidentsPath({})).toBe('/api/v1/incidents?limit=50')
    expect(incidentsPath({ deviceId: 'gateway 01', minSeverity: 'error' }, 'abc', 10)).toBe(
      '/api/v1/incidents?device_id=gateway+01&min_severity=error&limit=10&cursor=abc',
    )
  })

  it('escapes the incident id', () => {
    expect(incidentPath('a/b')).toBe('/api/v1/incidents/a%2Fb')
  })
})
