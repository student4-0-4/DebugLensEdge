import { screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { jsonResponse, requestedUrls, routeFetch } from '../test/fetchStubs'
import { renderApp, TEST_SESSION } from '../test/renderApp'

const INCIDENT_ID = '0194a1b2-0000-7000-8000-000000000001'
const ANALYSIS_ID = '0194a1b2-0000-7000-8000-00000000a001'
const FINDING_ID = '0194a1b2-0000-7000-8000-000000000101'
const EVENT_ID = '0193f0c2-0000-7000-8000-00000000f003'
const INCIDENT_PATH = `/api/v1/incidents/${INCIDENT_ID}`
const ANALYSES_PATH = `${INCIDENT_PATH}/analyses`
const DIGEST = 'b'.repeat(64)

const FINDING = {
  finding_id: FINDING_ID,
  rule_id: 'app.errors',
  title: 'Application errors',
  severity: 'error',
  device_id: 'gateway-01',
  first_seen_at: '2026-11-27T12:00:00Z',
  last_seen_at: '2026-11-27T12:01:00Z',
  event_count: 2,
  created_at: '2026-11-27T12:01:01Z',
  updated_at: '2026-11-27T12:01:01Z',
}

const HYPOTHESIS = {
  rank: 1,
  basis: 'time',
  relation: null,
  trace_id: null,
  cause_finding_id: FINDING_ID,
  cause_event: null,
  effect_finding_ids: [],
  evidence_event_ids: [EVENT_ID],
}

const INCIDENT = {
  incident_id: INCIDENT_ID,
  severity: 'error',
  first_seen_at: '2026-11-27T12:00:00Z',
  last_seen_at: '2026-11-27T12:01:00Z',
  finding_count: 1,
  device_ids: ['gateway-01'],
  device_count: 1,
  titles: ['Application errors'],
  hypothesis_count: 1,
  created_at: '2026-11-27T12:01:01Z',
  updated_at: '2026-11-27T12:01:01Z',
  findings: [FINDING],
  hypotheses: [HYPOTHESIS],
  cited_events: [],
  trace_ids: [],
  trace_events: [],
}

const LOCAL = {
  enabled: true,
  provider: 'ollama',
  location: 'local',
  model: 'llama3.2',
  url: 'http://127.0.0.1:11434/api/chat',
}

const PREVIEW = {
  incident_id: INCIDENT_ID,
  incident_updated_at: '2026-11-27T12:01:01Z',
  provider: 'ollama',
  location: 'local',
  model: 'llama3.2',
  url: 'http://127.0.0.1:11434/api/chat',
  headers: { 'Content-Type': 'application/json' },
  body: { model: 'llama3.2', stream: false },
  brief: { findings: [{ label: 'F1', title: 'Application errors' }] },
  sha256: DIGEST,
  bytes: 2048,
  counts: { findings: 1, hypotheses: 1, events: 2, omitted_findings: 0, omitted_events: 0 },
}

function analysis(overrides: Record<string, unknown> = {}) {
  return {
    analysis_id: ANALYSIS_ID,
    incident_id: INCIDENT_ID,
    ai_generated: true,
    status: 'completed',
    provider: 'ollama',
    location: 'local',
    model: 'llama3.2',
    answered_by: 'llama3.2:latest',
    requested_by: 'alice',
    requested_at: '2026-11-27T12:02:00Z',
    incident_updated_at: '2026-11-27T12:01:01Z',
    started_at: '2026-11-27T12:02:01Z',
    completed_at: '2026-11-27T12:02:30Z',
    request_sha256: DIGEST,
    request_bytes: 2048,
    summary: [
      {
        text: 'Storage on gateway-01 failed twice. <img src=x onerror=alert(1)>',
        finding_ids: [FINDING_ID],
        event_ids: [EVENT_ID],
      },
    ],
    ranking: [
      {
        rank: 1,
        hypothesis: HYPOTHESIS,
        reason: 'The errors are the only finding.',
        finding_ids: [FINDING_ID],
        event_ids: [],
      },
    ],
    rejected: [{ part: 'summary', reason: 'cites evidence that was not sent' }],
    cited_findings: [
      {
        finding_id: FINDING_ID,
        title: 'Application errors',
        rule_id: 'app.errors',
        device_id: 'gateway-01',
      },
    ],
    cited_events: [
      {
        event_id: EVENT_ID,
        name: 'app.io_error',
        kind: 'log',
        severity: 'error',
        device_id: 'gateway-01',
        occurred_at: '2026-11-27T12:00:00Z',
        stored: true,
      },
    ],
    error: null,
    ...overrides,
  }
}

interface ApiOptions {
  readonly provider?: unknown
  /** The analyses list, asked anew for every request. */
  readonly list?: () => unknown
  readonly post?: () => Response
  readonly previews?: readonly unknown[]
}

/** The stubbed API; previews are answered in turn, then with the last one. */
function aiApi({
  provider = LOCAL,
  list = () => ({ analyses: [] }),
  post = () => jsonResponse(analysis({ status: 'pending', summary: [], ranking: [] }), 202),
  previews = [PREVIEW],
}: ApiOptions = {}) {
  let previewed = 0
  return routeFetch({
    [INCIDENT_PATH]: () => jsonResponse(INCIDENT),
    '/api/v1/ai/provider': () => jsonResponse(provider),
    [`${INCIDENT_PATH}/analysis-request`]: () =>
      jsonResponse(previews[Math.min(previewed++, previews.length - 1)]),
    [ANALYSES_PATH]: (_url, init) => (init?.method === 'POST' ? post() : jsonResponse(list())),
    [`/api/v1/analyses/${ANALYSIS_ID}`]: () =>
      jsonResponse({
        ...analysis(),
        request: { url: 'http://127.0.0.1:11434/api/chat', body: { model: 'llama3.2' } },
        labels: { F1: { kind: 'finding', id: FINDING_ID, rank: null } },
        output: '{"summary": []}',
      }),
  })
}

async function aiPanel() {
  const heading = await screen.findByRole('heading', { level: 2, name: 'AI analysis' })
  const panel = heading.closest('section')
  if (panel === null) {
    throw new Error('the AI analysis panel is not a section')
  }
  return panel
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('AI analysis', () => {
  it('says that AI analysis is off and offers nothing to send', async () => {
    renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch: aiApi({
        provider: { enabled: false, provider: null, location: null, model: null, url: null },
      }),
      session: TEST_SESSION,
    })

    const panel = await aiPanel()
    expect(await within(panel).findByText(/AI analysis is off/)).toHaveTextContent(
      'DEBUGLENS_API_AI_PROVIDER',
    )
    expect(within(panel).queryByRole('button', { name: 'Review what would be sent' })).toBeNull()
    expect(within(panel).getByText('AI-generated · advisory')).toBeInTheDocument()
  })

  it('shows what would be sent before anything is sent, then requests the analysis', async () => {
    const apiFetch = aiApi()
    const { user } = renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch,
      session: TEST_SESSION,
    })
    const panel = await aiPanel()
    expect(
      await within(panel).findByText(/on the Ollama server at http:\/\/127.0.0.1:11434\/api\/chat/),
    ).toBeInTheDocument()
    expect(await within(panel).findByText(/No analysis of this incident/)).toBeInTheDocument()

    await user.click(within(panel).getByRole('button', { name: 'Review what would be sent' }))

    const review = await within(panel).findByRole('region', { name: 'Request to review' })
    expect(review).toHaveTextContent(
      'a brief of one finding, one hypothesis, and 2 events (2.0 KB)',
    )
    expect(review).toHaveTextContent(DIGEST)
    expect(review).not.toHaveTextContent('leave this installation')
    expect(within(review).getByText(/"title": "Application errors"/)).toBeInTheDocument()
    expect(apiFetch.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false)

    await user.click(within(review).getByRole('button', { name: 'Send to Ollama' }))

    expect(
      await within(panel).findByText(/The analysis was requested from Ollama/),
    ).toBeInTheDocument()
    const post = apiFetch.mock.calls.find(([, init]) => init?.method === 'POST')
    expect(post?.[1]?.body).toBe(JSON.stringify({ request_sha256: DIGEST }))
    const headers = new Headers(post?.[1]?.headers)
    expect(headers.get('Authorization')).toBe(`Bearer ${TEST_SESSION.token}`)
    expect(headers.get('Content-Type')).toBe('application/json')
  })

  it('warns that a remote provider receives the brief', async () => {
    const { user } = renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch: aiApi({
        provider: {
          enabled: true,
          provider: 'anthropic',
          location: 'remote',
          model: 'claude-opus-5-5',
          url: 'https://api.anthropic.com/v1/messages',
        },
        previews: [
          {
            ...PREVIEW,
            provider: 'anthropic',
            location: 'remote',
            model: 'claude-opus-5-5',
            url: 'https://api.anthropic.com/v1/messages',
          },
        ],
      }),
      session: TEST_SESSION,
    })
    const panel = await aiPanel()
    expect(await within(panel).findByText(/the brief leaves this installation/)).toBeInTheDocument()

    await user.click(within(panel).getByRole('button', { name: 'Review what would be sent' }))

    const review = await within(panel).findByRole('region', { name: 'Request to review' })
    expect(review).toHaveTextContent(
      "Sending it gives Anthropic a redacted copy of this incident's",
    )
    expect(within(review).getByRole('button', { name: 'Send to Anthropic' })).toBeInTheDocument()
  })

  it('reviews again when the incident changed since the review', async () => {
    const changed = { ...PREVIEW, sha256: 'c'.repeat(64) }
    const { user } = renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch: aiApi({
        previews: [PREVIEW, changed],
        post: () =>
          jsonResponse(
            { status: 409, detail: 'The incident changed.', reason: 'request_changed' },
            409,
          ),
      }),
      session: TEST_SESSION,
    })
    const panel = await aiPanel()
    await user.click(
      await within(panel).findByRole('button', { name: 'Review what would be sent' }),
    )
    const review = await within(panel).findByRole('region', { name: 'Request to review' })

    await user.click(within(review).getByRole('button', { name: 'Send to Ollama' }))

    expect(await within(panel).findByText(/nothing was sent/)).toBeInTheDocument()
    await waitFor(() => {
      expect(within(panel).getByRole('region', { name: 'Request to review' })).toHaveTextContent(
        'c'.repeat(64),
      )
    })
  })

  it('explains a refused request', async () => {
    const { user } = renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch: aiApi({
        post: () =>
          jsonResponse(
            {
              status: 409,
              detail: 'An analysis of this incident has not ended yet.',
              reason: 'analysis_in_progress',
            },
            409,
          ),
      }),
      session: TEST_SESSION,
    })
    const panel = await aiPanel()
    await user.click(
      await within(panel).findByRole('button', { name: 'Review what would be sent' }),
    )
    const review = await within(panel).findByRole('region', { name: 'Request to review' })

    await user.click(within(review).getByRole('button', { name: 'Send to Ollama' }))

    expect(
      await within(panel).findByText('An analysis of this incident has not ended yet.'),
    ).toBeInTheDocument()
  })

  it('reports a request that could not be sent', async () => {
    const { user } = renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch: aiApi({ post: () => jsonResponse({ status: 503 }, 503) }),
      session: TEST_SESSION,
    })
    const panel = await aiPanel()
    await user.click(
      await within(panel).findByRole('button', { name: 'Review what would be sent' }),
    )
    const review = await within(panel).findByRole('region', { name: 'Request to review' })

    await user.click(within(review).getByRole('button', { name: 'Send to Ollama' }))

    expect(await within(panel).findByRole('alert')).toHaveTextContent(
      'The analysis could not be requested. The API responded with HTTP 503.',
    )
  })

  it('shows a completed analysis as AI-generated advice that cites its evidence', async () => {
    renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch: aiApi({ list: () => ({ analyses: [analysis()] }) }),
      session: TEST_SESSION,
    })
    const panel = await aiPanel()

    const summary = await within(panel).findByRole('list', { name: 'Summary by the AI model' })
    const [statement] = within(summary).getAllByRole('listitem')
    expect(statement).toHaveTextContent(
      'Storage on gateway-01 failed twice. <img src=x onerror=alert(1)>',
    )
    expect(panel.querySelector('img')).toBeNull()
    const cited = within(statement ?? summary).getByRole('list', { name: 'Cited evidence' })
    expect(cited).toHaveTextContent('Finding: Application errors on gateway-01')
    expect(cited).toHaveTextContent('Event: app.io_error on gateway-01 at')
    const ranking = within(panel).getByRole('list', { name: 'Hypotheses ranked by the AI model' })
    expect(ranking).toHaveTextContent('1. Application errors started first')
    expect(ranking).toHaveTextContent('The errors are the only finding.')
    expect(within(panel).getByText('Completed')).toBeInTheDocument()
    expect(panel).toHaveTextContent(
      'Requested by alice from a local model; answered by llama3.2:latest.',
    )
    expect(panel).toHaveTextContent('one part of the answer left out by the checks')
    expect(panel).not.toHaveTextContent('describes an earlier state')
  })

  it('says when an analysis describes an earlier state of the incident', async () => {
    renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch: aiApi({
        list: () => ({ analyses: [analysis({ incident_updated_at: '2026-11-27T11:00:00Z' })] }),
      }),
      session: TEST_SESSION,
    })
    const panel = await aiPanel()

    expect(await within(panel).findByText(/it describes an earlier state/)).toBeInTheDocument()
  })

  it('shows why an analysis failed', async () => {
    renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch: aiApi({
        list: () => ({
          analyses: [
            analysis({
              status: 'failed',
              summary: [],
              ranking: [],
              rejected: [],
              cited_findings: [],
              cited_events: [],
              error: 'Ollama could not be reached at http://127.0.0.1:11434.',
            }),
          ],
        }),
      }),
      session: TEST_SESSION,
    })
    const panel = await aiPanel()

    expect(
      await within(panel).findByText('Ollama could not be reached at http://127.0.0.1:11434.'),
    ).toBeInTheDocument()
    expect(within(panel).getByText('Failed')).toBeInTheDocument()
  })

  it('follows an analysis until it ends', async () => {
    let ended = false
    const running = analysis({ status: 'running', summary: [], ranking: [], rejected: [] })
    const apiFetch = aiApi({ list: () => ({ analyses: [ended ? analysis() : running] }) })
    renderApp({ path: `/incidents/${INCIDENT_ID}`, apiFetch, session: TEST_SESSION })
    const panel = await aiPanel()
    expect(await within(panel).findByText('Running')).toBeInTheDocument()
    expect(panel).toHaveTextContent('Sent to the provider; waiting for its answer.')
    const before = requestedUrls(apiFetch).filter((url) => url.endsWith('/analyses')).length

    ended = true

    expect(
      await within(panel).findByRole(
        'list',
        { name: 'Summary by the AI model' },
        { timeout: 4000 },
      ),
    ).toBeInTheDocument()
    expect(requestedUrls(apiFetch).filter((url) => url.endsWith('/analyses')).length).toBe(
      before + 1,
    )
  })

  it('shows the exact request that was sent and the raw answer', async () => {
    const apiFetch = aiApi({ list: () => ({ analyses: [analysis()] }) })
    const { user } = renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch,
      session: TEST_SESSION,
    })
    const panel = await aiPanel()

    await user.click(
      await within(panel).findByText(/The request that was sent \(2.0 KB\) and the raw answer/),
    )

    expect(await within(panel).findByText(/"model": "llama3.2"/)).toBeInTheDocument()
    expect(within(panel).getByText('{"summary": []}')).toBeInTheDocument()
    expect(
      requestedUrls(apiFetch).some((url) => url.endsWith(`/api/v1/analyses/${ANALYSIS_ID}`)),
    ).toBe(true)
  })
})
