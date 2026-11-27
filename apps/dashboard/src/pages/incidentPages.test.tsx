import { screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { SESSION_STORAGE_KEY } from '../features/operator-session/sessionStore'
import { storedEvent } from '../test/eventFixtures'
import { jsonResponse, requestedUrls, routeFetch } from '../test/fetchStubs'
import { renderApp, TEST_SESSION } from '../test/renderApp'

const TRACE = '4bf92f3577b34da6a3ce929d0e0e4736'

function incidentId(index: number): string {
  return `0194a1b2-0000-7000-8000-0000000000${String(index).padStart(2, '0')}`
}

function incident(index: number, overrides: Record<string, unknown> = {}) {
  return {
    incident_id: incidentId(index),
    severity: 'error',
    first_seen_at: '2026-11-26T12:00:00Z',
    last_seen_at: '2026-11-26T12:10:00Z',
    finding_count: 2,
    device_ids: ['gateway-01'],
    device_count: 1,
    titles: ['Device overheating', 'Burst of application errors'],
    hypothesis_count: 2,
    created_at: '2026-11-26T12:10:01Z',
    updated_at: '2026-11-26T12:10:01Z',
    ...overrides,
  }
}

function finding(id: string, ruleId: string, title: string, firstSeenAt: string) {
  return {
    finding_id: id,
    rule_id: ruleId,
    title,
    severity: 'error',
    device_id: 'gateway-01',
    first_seen_at: firstSeenAt,
    last_seen_at: firstSeenAt,
    event_count: 1,
    created_at: '2026-11-26T12:10:01Z',
    updated_at: '2026-11-26T12:10:01Z',
  }
}

const OVERHEATING = finding(
  '0194a1b2-0000-7000-8000-000000000101',
  'health.overheating',
  'Device overheating',
  '2026-11-26T12:00:00Z',
)
const ERRORS = finding(
  '0194a1b2-0000-7000-8000-000000000102',
  'health.error-burst',
  'Burst of application errors',
  '2026-11-26T12:10:00Z',
)

const STALLED = storedEvent({
  event_id: '0193f0c2-0000-7000-8000-00000000f001',
  kind: 'log',
  name: 'fan.stalled',
  severity: 'warning',
  occurred_at: '2026-11-26T11:59:00Z',
  source: { device_id: 'gateway-01' },
  payload: { message: 'Cooling fan stopped turning' },
})
const HOT = storedEvent({
  event_id: '0193f0c2-0000-7000-8000-00000000f002',
  name: 'sensor.temperature',
  severity: 'warning',
  occurred_at: '2026-11-26T12:00:00Z',
  source: { device_id: 'gateway-01' },
  payload: { metric: 'temperature', value: 91.5, unit: 'Cel' },
})

function detail(index: number) {
  return {
    ...incident(index),
    findings: [OVERHEATING, ERRORS],
    hypotheses: [
      {
        rank: 1,
        basis: 'declared',
        relation: {
          rule_id: 'health.heat-causes-errors',
          title: 'Overheating may cause application errors',
          description: 'Hot electronics fail.',
        },
        trace_id: null,
        cause_finding_id: OVERHEATING.finding_id,
        cause_event: {
          event_id: '0193f0c2-0000-7000-8000-00000000f002',
          device_id: 'gateway-01',
          kind: 'telemetry',
          name: 'sensor.temperature',
          severity: 'warning',
          occurred_at: '2026-11-26T12:00:00Z',
        },
        effect_finding_ids: [ERRORS.finding_id],
        evidence_event_ids: [
          '0193f0c2-0000-7000-8000-00000000f002',
          '0193f0c2-0000-7000-8000-00000000f003',
        ],
      },
      {
        rank: 2,
        basis: 'trace',
        relation: null,
        trace_id: TRACE,
        cause_finding_id: null,
        cause_event: {
          event_id: '0193f0c2-0000-7000-8000-00000000f001',
          device_id: 'gateway-01',
          kind: 'log',
          name: 'fan.stalled',
          severity: 'warning',
          occurred_at: '2026-11-26T11:59:00Z',
        },
        effect_finding_ids: [OVERHEATING.finding_id, ERRORS.finding_id],
        evidence_event_ids: ['0193f0c2-0000-7000-8000-00000000f001'],
      },
    ],
    cited_events: [STALLED, HOT],
    trace_ids: [TRACE],
    trace_events: [
      { ...STALLED, finding_ids: [] },
      { ...HOT, finding_ids: [OVERHEATING.finding_id] },
    ],
  }
}

const DEVICES = {
  devices: [
    {
      device_id: 'gateway-01',
      status: 'active',
      registered_at: '2026-11-26T10:00:00Z',
      token_issued_at: '2026-11-26T10:00:00Z',
      revoked_at: null,
      event_count: 12,
      last_received_at: '2026-11-26T12:10:00Z',
    },
  ],
}

/** The stubbed API: two pages of incidents, one device, and incident details. */
function capsuleResponse(): Response {
  // Bytes rather than a Blob: the test environment's Blob is not the one fetch expects.
  return new Response(new Uint8Array([0x50, 0x4b, 0x03, 0x04]), {
    headers: { 'Content-Type': 'application/zip' },
  })
}

function incidentsApi(
  firstPage: unknown = { incidents: [incident(1), incident(2)], next_cursor: 'page-2' },
  capsule: () => Response = capsuleResponse,
) {
  return routeFetch({
    '/api/v1/devices': () => jsonResponse(DEVICES),
    '/api/v1/incidents': (url) => {
      if (url.searchParams.get('cursor') === 'page-2') {
        return jsonResponse({ incidents: [incident(3, { finding_count: 1 })], next_cursor: null })
      }
      if (url.searchParams.get('device_id') === 'gateway-01') {
        return jsonResponse({ incidents: [], next_cursor: null })
      }
      return jsonResponse(firstPage)
    },
    [`/api/v1/incidents/${incidentId(1)}`]: () => jsonResponse(detail(1)),
    // An incident merged into incident 1 is served as incident 1.
    [`/api/v1/incidents/${incidentId(9)}`]: () => jsonResponse(detail(1)),
    [`/api/v1/incidents/${incidentId(1)}/capsule`]: capsule,
  })
}

/** Records the file names that the page hands to the browser to save. */
function captureDownloads(): string[] {
  const saved: string[] = []
  URL.createObjectURL = vi.fn(() => 'blob:capsule')
  URL.revokeObjectURL = vi.fn()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    saved.push(this.download)
  })
  return saved
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('incidents', () => {
  it('asks visitors to sign in', async () => {
    renderApp({ path: '/incidents', apiFetch: incidentsApi() })

    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see incidents' }),
    ).toBeInTheDocument()
  })

  it('lists incidents and loads older ones on request', async () => {
    const { user } = renderApp({
      path: '/incidents',
      apiFetch: incidentsApi(),
      session: TEST_SESSION,
    })

    const list = await screen.findByRole('list', { name: 'Incidents' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(
      within(items[0] ?? list).getByRole('link', {
        name: 'Device overheating and Burst of application errors',
      }),
    ).toHaveAttribute('href', `/incidents/${incidentId(1)}`)
    expect(items[0]).toHaveTextContent('Device gateway-01: 2 findings, from')
    expect(items[0]).toHaveTextContent('2 hypotheses.')

    await user.click(screen.getByRole('button', { name: 'Load more' }))

    await waitFor(() => {
      expect(within(list).getAllByRole('listitem')).toHaveLength(3)
    })
    expect(screen.getByText('3 incidents, no older ones.')).toBeInTheDocument()
  })

  it('never presents an empty list as an all-clear', async () => {
    const apiFetch = incidentsApi({ incidents: [], next_cursor: null })
    renderApp({ path: '/incidents', apiFetch, session: TEST_SESSION })

    const message = await screen.findByText(/No incidents match these filters/)
    expect(message.parentElement).toHaveTextContent(
      'does not mean that your devices are healthy or secure',
    )
  })

  it('filters by device', async () => {
    const apiFetch = incidentsApi()
    const { user } = renderApp({ path: '/incidents', apiFetch, session: TEST_SESSION })
    await screen.findByRole('list', { name: 'Incidents' })
    const device = screen.getByLabelText('Device')
    await waitFor(() => {
      expect(within(device).getByRole('option', { name: 'gateway-01' })).toBeInTheDocument()
    })

    await user.selectOptions(device, 'gateway-01')

    expect(await screen.findByText(/No incidents match these filters/)).toBeInTheDocument()
    expect(requestedUrls(apiFetch).some((url) => url.includes('device_id=gateway-01'))).toBe(true)
  })

  it('opens an incident with its hypotheses in words', async () => {
    const { user, router } = renderApp({
      path: '/incidents',
      apiFetch: incidentsApi(),
      session: TEST_SESSION,
    })

    await user.click(
      await screen
        .findAllByRole('link', {
          name: 'Device overheating and Burst of application errors',
        })
        .then((links) => links[0] ?? document.body),
    )

    expect(await screen.findByRole('heading', { level: 1, name: 'Incident' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe(`/incidents/${incidentId(1)}`)
    const hypotheses = await screen.findByRole('list', { name: 'Hypotheses' })
    const [declared, traced] = within(hypotheses)
      .getAllByRole('listitem')
      .filter((item) => item.parentElement === hypotheses)
    expect(declared).toHaveTextContent('Declared relation')
    expect(declared).toHaveTextContent('Overheating may cause application errors')
    expect(declared).toHaveTextContent(
      'Device overheating on gateway-01 came first; then Burst of application errors on gateway-01 10 minutes later.',
    )
    expect(declared).toHaveTextContent('Hot electronics fail.')
    expect(declared).toHaveTextContent('Hypothesis rule health.heat-causes-errors.')
    expect(declared).toHaveTextContent('Cited evidence (2 events)')
    expect(declared).toHaveTextContent('One cited event is no longer stored')
    expect(traced).toHaveTextContent('Trace order')
    expect(traced).toHaveTextContent('First warning or worse in trace 4bf92f35…')
    expect(traced).toHaveTextContent(
      'fan.stalled on gateway-01 was the first event of severity warning or higher in trace 4bf92f35…; then Device overheating on gateway-01 60 seconds later and Burst of application errors on gateway-01 11 minutes later.',
    )
  })

  it('shows the findings and the trace context of an incident', async () => {
    renderApp({
      path: `/incidents/${incidentId(1)}`,
      apiFetch: incidentsApi(),
      session: TEST_SESSION,
    })

    const findings = await screen.findByRole('list', { name: 'Findings of this incident' })
    expect(within(findings).getAllByRole('button', { name: 'Show evidence' })).toHaveLength(2)
    const traceEvents = screen.getByRole('list', { name: 'Trace events' })
    const items = within(traceEvents).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('fan.stalled')
    expect(items[0]).not.toHaveTextContent('Evidence of')
    expect(items[1]).toHaveTextContent('Evidence of Device overheating')
    expect(screen.getByText(TRACE)).toBeInTheDocument()
  })

  it('says when an incident was merged into another one', async () => {
    renderApp({
      path: `/incidents/${incidentId(9)}`,
      apiFetch: incidentsApi(),
      session: TEST_SESSION,
    })

    const text = await screen.findByText(/The incident you opened was merged into this one/)
    const note = text.closest('[role="status"]')
    if (!(note instanceof HTMLElement)) {
      throw new Error('the note is not a status message')
    }
    expect(within(note).getByRole('link')).toHaveAttribute('href', `/incidents/${incidentId(1)}`)
  })

  it('reports an incident that cannot be loaded', async () => {
    renderApp({
      path: `/incidents/${incidentId(5)}`,
      apiFetch: incidentsApi(),
      session: TEST_SESSION,
    })

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The incident could not be loaded. The API responded with HTTP 404.',
    )
  })

  it('exports an incident as a capsule', async () => {
    const saved = captureDownloads()
    const apiFetch = incidentsApi()
    const { user } = renderApp({
      path: `/incidents/${incidentId(1)}`,
      apiFetch,
      session: TEST_SESSION,
    })
    const button = await screen.findByRole('button', { name: 'Export capsule' })
    expect(screen.getByText(/contains this incident's event content as stored/)).toBeInTheDocument()

    await user.click(button)

    const done = await screen.findByText(/was handed to your browser to save/)
    expect(done).toHaveTextContent(`The capsule debuglens-capsule-${incidentId(1)}.zip (4 bytes)`)
    expect(saved).toEqual([`debuglens-capsule-${incidentId(1)}.zip`])
    const capsuleCall = requestedUrls(apiFetch).findIndex((url) => url.endsWith('/capsule'))
    const [, init] = apiFetch.mock.calls[capsuleCall] ?? []
    expect(new Headers(init?.headers).get('Authorization')).toBe(`Bearer ${TEST_SESSION.token}`)
  })

  it('reports a capsule that cannot be exported', async () => {
    const saved = captureDownloads()
    const apiFetch = incidentsApi(undefined, () => jsonResponse({ status: 503 }, 503))
    const { user } = renderApp({
      path: `/incidents/${incidentId(1)}`,
      apiFetch,
      session: TEST_SESSION,
    })

    await user.click(await screen.findByRole('button', { name: 'Export capsule' }))

    expect(await screen.findByText(/The capsule could not be exported/)).toHaveTextContent(
      'The capsule could not be exported. The API responded with HTTP 503.',
    )
    expect(saved).toEqual([])
  })

  it('signs out when the API stops accepting the token', async () => {
    const apiFetch = routeFetch({
      '/api/v1/devices': () => jsonResponse({ status: 401 }, 401),
      '/api/v1/incidents': () => jsonResponse({ status: 401 }, 401),
    })
    renderApp({ path: '/incidents', apiFetch, session: TEST_SESSION })

    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see incidents' }),
    ).toBeInTheDocument()
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })
})
