import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { SESSION_STORAGE_KEY } from '../features/operator-session/sessionStore'
import { jsonResponse, requestedUrls, routeFetch } from '../test/fetchStubs'
import { renderApp, TEST_SESSION, TEST_VIEWER_SESSION } from '../test/renderApp'

function integration(
  id: string,
  name: string,
  state: string,
  summary: string,
  overrides: Record<string, unknown> = {},
) {
  return {
    integration: id,
    name,
    state,
    summary,
    next_step: null,
    last_activity_at: null,
    requests: null,
    events: null,
    devices: null,
    ...overrides,
  }
}

const REPORT = {
  checked_at: '2026-11-28T12:00:00Z',
  api_started_at: '2026-11-28T09:00:00Z',
  window_seconds: 900,
  integrations: [
    integration(
      'database',
      'Database (SQLite)',
      'connected',
      'The SQLite database answered a check just now.',
      { last_activity_at: '2026-11-28T12:00:00Z' },
    ),
    integration(
      'http_ingestion',
      'HTTP ingestion (POST /api/v1/events)',
      'configured',
      'One device is registered, but none has sent events since the API started.',
      {
        next_step:
          "Send events with a registered device's token, for example simulated ones with 'debuglens-simulator run'.",
        requests: 0,
        events: 0,
        devices: 0,
      },
    ),
    integration(
      'sdk',
      'DebugLens SDK',
      'connected',
      'Batches from the DebugLens SDK arrived within the last 15 minutes.',
      { last_activity_at: '2026-11-28T11:58:00Z', requests: 2, events: 5, devices: 1 },
    ),
    integration(
      'mqtt_bridge',
      'MQTT bridge',
      'not_configured',
      'No events from an MQTT bridge since the API started.',
      {
        next_step:
          "Optional: to receive events that devices publish to an MQTT broker, run 'debuglens-mqtt-bridge' with their tokens (apps/mqtt-bridge/README.md).",
        requests: 0,
        events: 0,
        devices: 0,
      },
    ),
    integration(
      'opentelemetry_logs',
      'OpenTelemetry logs (OTLP/HTTP)',
      'disconnected',
      'OTLP log exports arrived since the API started, but none within the last 15 minutes.',
      {
        next_step: 'Check that the exporter or Collector still runs and can reach this API.',
        last_activity_at: '2026-11-28T10:00:00Z',
        requests: 1,
        events: 1,
        devices: 1,
      },
    ),
    integration(
      'opentelemetry_traces_metrics',
      'OpenTelemetry traces and metrics',
      'unsupported',
      'The API receives OpenTelemetry logs only, over OTLP/HTTP.',
      {
        next_step:
          'Nothing to do: this version cannot receive them, and no setting changes that; export logs over OTLP/HTTP instead.',
      },
    ),
    integration(
      'ai_analysis',
      'AI analysis',
      'disabled',
      'AI analysis is off (DEBUGLENS_API_AI_PROVIDER is not set); everything else works without it.',
      {
        next_step:
          'Optional: to switch it on, set DEBUGLENS_API_AI_PROVIDER (ollama or anthropic) and its settings, and restart the API.',
      },
    ),
  ],
}

function integrationsApi(answer: () => Response = () => jsonResponse(REPORT)) {
  return routeFetch({ '/api/v1/integrations': answer })
}

function integrationRequests(apiFetch: ReturnType<typeof routeFetch>): number {
  return requestedUrls(apiFetch).filter((url) => url.endsWith('/api/v1/integrations')).length
}

function cards(): HTMLElement[] {
  return within(screen.getByRole('list', { name: 'Integrations' })).getAllByRole('listitem')
}

function card(name: string): HTMLElement {
  const found = cards().find(
    (item) => within(item).queryByRole('heading', { level: 3, name }) !== null,
  )
  if (found === undefined) {
    throw new Error(`no card for ${name}`)
  }
  return found
}

describe('integrations', () => {
  it('asks visitors to sign in', async () => {
    renderApp({ path: '/integrations', apiFetch: integrationsApi() })

    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see integrations' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/The state of each integration is shown to operators only\./),
    ).toBeInTheDocument()
  })

  it('shows every integration with its state in words', async () => {
    renderApp({ path: '/integrations', apiFetch: integrationsApi(), session: TEST_SESSION })

    await screen.findByRole('list', { name: 'Integrations' })
    expect(cards()).toHaveLength(7)
    const states = {
      'Database (SQLite)': 'Connected',
      'HTTP ingestion (POST /api/v1/events)': 'Configured',
      'DebugLens SDK': 'Connected',
      'MQTT bridge': 'Not configured',
      'OpenTelemetry logs (OTLP/HTTP)': 'Disconnected',
      'OpenTelemetry traces and metrics': 'Unsupported',
      'AI analysis': 'Disabled',
    }
    for (const [name, state] of Object.entries(states)) {
      expect(within(card(name)).getByText(state)).toBeInTheDocument()
    }
    expect(card('MQTT bridge')).toHaveTextContent(
      'No events from an MQTT bridge since the API started.',
    )
    expect(screen.getByText(/Connected means activity within the last 15 minutes\./)).toBeVisible()
  })

  it('counts traffic only where some arrived', async () => {
    renderApp({ path: '/integrations', apiFetch: integrationsApi(), session: TEST_SESSION })
    await screen.findByRole('list', { name: 'Integrations' })

    const sdk = card('DebugLens SDK')
    expect(sdk).toHaveTextContent(
      'Since the API started: 2 requests, 5 stored events, from 1 device.',
    )
    expect(sdk).toHaveTextContent('Latest activity')
    expect(card('OpenTelemetry logs (OTLP/HTTP)')).toHaveTextContent(
      'Since the API started: 1 request, 1 stored event, from 1 device.',
    )
    expect(card('MQTT bridge')).not.toHaveTextContent('Since the API started')
    expect(card('MQTT bridge')).not.toHaveTextContent('Latest activity')
    expect(card('AI analysis')).not.toHaveTextContent('Since the API started')
  })

  it('says what to do next for every state but connected', async () => {
    renderApp({ path: '/integrations', apiFetch: integrationsApi(), session: TEST_SESSION })
    await screen.findByRole('list', { name: 'Integrations' })

    for (const name of ['Database (SQLite)', 'DebugLens SDK']) {
      expect(within(card(name)).queryByText('Next step:')).not.toBeInTheDocument()
    }
    expect(card('MQTT bridge')).toHaveTextContent(
      "Next step: Optional: to receive events that devices publish to an MQTT broker, run 'debuglens-mqtt-bridge' with their tokens",
    )
    expect(card('OpenTelemetry traces and metrics')).toHaveTextContent(
      'Next step: Nothing to do: this version cannot receive them',
    )
    expect(card('OpenTelemetry logs (OTLP/HTTP)')).toHaveTextContent(
      'Next step: Check that the exporter or Collector still runs and can reach this API.',
    )
    expect(card('AI analysis')).toHaveTextContent('Next step: Optional: to switch it on')
    expect(card('HTTP ingestion (POST /api/v1/events)')).toHaveTextContent(
      "Next step: Send events with a registered device's token",
    )
  })

  it('shows a report without next steps from an older API', async () => {
    const older = {
      ...REPORT,
      integrations: REPORT.integrations.map((item) => {
        const withoutNextStep: Record<string, unknown> = { ...item }
        delete withoutNextStep.next_step
        return withoutNextStep
      }),
    }
    renderApp({
      path: '/integrations',
      apiFetch: integrationsApi(() => jsonResponse(older)),
      session: TEST_SESSION,
    })

    expect(await screen.findByRole('list', { name: 'Integrations' })).toBeInTheDocument()
    expect(cards()).toHaveLength(7)
    expect(screen.queryByText('Next step:')).not.toBeInTheDocument()
  })

  it('refuses a next step that is not text', async () => {
    const broken = {
      ...REPORT,
      integrations: [
        integration('mqtt_bridge', 'MQTT bridge', 'not_configured', 'None.', {
          next_step: 42,
        }),
      ],
    }
    renderApp({
      path: '/integrations',
      apiFetch: integrationsApi(() => jsonResponse(broken)),
      session: TEST_SESSION,
    })

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The response does not match the DebugLens API contract.',
    )
  })

  it('is open to viewers too', async () => {
    renderApp({ path: '/integrations', apiFetch: integrationsApi(), session: TEST_VIEWER_SESSION })

    expect(await screen.findByRole('list', { name: 'Integrations' })).toBeInTheDocument()
  })

  it('checks again on request', async () => {
    let bridgeForwarded = false
    const apiFetch = integrationsApi(() =>
      jsonResponse(
        bridgeForwarded
          ? {
              ...REPORT,
              integrations: [
                integration(
                  'mqtt_bridge',
                  'MQTT bridge',
                  'connected',
                  'Batches forwarded by the MQTT bridge arrived within the last 15 minutes.',
                  { last_activity_at: '2026-11-28T12:01:00Z', requests: 1, events: 4, devices: 2 },
                ),
              ],
            }
          : REPORT,
      ),
    )
    const { user } = renderApp({ path: '/integrations', apiFetch, session: TEST_SESSION })
    await screen.findByRole('list', { name: 'Integrations' })
    expect(within(card('MQTT bridge')).getByText('Not configured')).toBeInTheDocument()
    const before = integrationRequests(apiFetch)

    bridgeForwarded = true
    await user.click(screen.getByRole('button', { name: 'Refresh' }))

    await waitFor(() => {
      expect(within(card('MQTT bridge')).getByText('Connected')).toBeInTheDocument()
    })
    expect(card('MQTT bridge')).toHaveTextContent(
      'Since the API started: 1 request, 4 stored events, from 2 devices.',
    )
    expect(integrationRequests(apiFetch)).toBe(before + 1)
  })

  it('says so when the status cannot be loaded', async () => {
    renderApp({
      path: '/integrations',
      apiFetch: integrationsApi(() => jsonResponse({ status: 503 }, 503)),
      session: TEST_SESSION,
    })

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The integration status could not be loaded.',
    )
    expect(screen.queryByRole('list', { name: 'Integrations' })).not.toBeInTheDocument()
  })

  it('refuses a state it does not know instead of guessing', async () => {
    const unknown = {
      ...REPORT,
      integrations: [integration('database', 'Database (SQLite)', 'online', 'It is up.')],
    }
    renderApp({
      path: '/integrations',
      apiFetch: integrationsApi(() => jsonResponse(unknown)),
      session: TEST_SESSION,
    })

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The response does not match the DebugLens API contract.',
    )
  })

  it('signs out when the API stops accepting the token', async () => {
    renderApp({
      path: '/integrations',
      apiFetch: integrationsApi(() => jsonResponse({ status: 401 }, 401)),
      session: TEST_SESSION,
    })

    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see integrations' }),
    ).toBeInTheDocument()
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })
})
