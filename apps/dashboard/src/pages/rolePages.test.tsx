import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { SESSION_STORAGE_KEY } from '../features/operator-session/sessionStore'
import { jsonResponse, requestedUrls, routeFetch } from '../test/fetchStubs'
import {
  renderApp,
  TEST_OPERATOR_TOKEN,
  TEST_RESPONDER_SESSION,
  TEST_SESSION,
  TEST_VIEWER_SESSION,
} from '../test/renderApp'

const INCIDENT_ID = '0194a1b2-0000-7000-8000-000000000001'
const INCIDENT_PATH = `/api/v1/incidents/${INCIDENT_ID}`

const INCIDENT = {
  incident_id: INCIDENT_ID,
  severity: 'error',
  first_seen_at: '2026-11-27T12:00:00Z',
  last_seen_at: '2026-11-27T12:01:00Z',
  finding_count: 0,
  device_ids: ['gateway-01'],
  device_count: 1,
  titles: ['Application errors'],
  hypothesis_count: 0,
  created_at: '2026-11-27T12:01:01Z',
  updated_at: '2026-11-27T12:01:01Z',
  findings: [],
  hypotheses: [],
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

const VIEWER = { name: 'alice', role: 'viewer', permissions: ['read_data'] }

const REFUSAL = {
  type: 'about:blank',
  title: 'Forbidden',
  status: 403,
  detail:
    "Your role, viewer, does not permit exporting Incident Capsules: that needs the responder or admin role. Administrators change roles on the API host with 'debuglens-api operators set-role'.",
  reason: 'insufficient_role',
  role: 'viewer',
  permission: 'export_capsules',
}

/** The stubbed API of one incident, with AI analysis on. */
function incidentApi(overrides: Readonly<Record<string, () => Response>> = {}) {
  return routeFetch({
    [INCIDENT_PATH]: () => jsonResponse(INCIDENT),
    [`${INCIDENT_PATH}/analyses`]: () => jsonResponse({ analyses: [] }),
    '/api/v1/ai/provider': () => jsonResponse(LOCAL),
    ...overrides,
  })
}

describe('roles on the incident page', () => {
  it('shows viewers why they cannot export or request an analysis, without the controls', async () => {
    const apiFetch = incidentApi()
    renderApp({ path: `/incidents/${INCIDENT_ID}`, apiFetch, session: TEST_VIEWER_SESSION })

    const capsule = await screen.findByRole('region', { name: 'Incident Capsule' })
    expect(within(capsule).getByText(/Your role, viewer, does not permit exporting/)).toBeVisible()
    expect(within(capsule).queryByRole('button')).not.toBeInTheDocument()
    const ai = screen.getByRole('region', { name: 'AI analysis' })
    expect(await within(ai).findByText(/can read the analyses of this incident/)).toBeVisible()
    expect(
      within(ai).queryByRole('button', { name: 'Review what would be sent' }),
    ).not.toBeInTheDocument()
    expect(requestedUrls(apiFetch).some((url) => url.includes('/capsule'))).toBe(false)
    expect(requestedUrls(apiFetch).some((url) => url.includes('/analysis-request'))).toBe(false)
  })

  it('gives responders both controls', async () => {
    renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch: incidentApi(),
      session: TEST_RESPONDER_SESSION,
    })

    const capsule = await screen.findByRole('region', { name: 'Incident Capsule' })
    expect(within(capsule).getByRole('button', { name: 'Export capsule' })).toBeEnabled()
    const ai = screen.getByRole('region', { name: 'AI analysis' })
    expect(
      await within(ai).findByRole('button', { name: 'Review what would be sent' }),
    ).toBeEnabled()
  })

  it('explains a refusal for a role changed since sign-in, and reads the role again', async () => {
    const apiFetch = incidentApi({
      [`${INCIDENT_PATH}/capsule`]: () => jsonResponse(REFUSAL, 403),
      '/api/v1/operators/me': () => jsonResponse(VIEWER),
    })
    const { user, sessionStore } = renderApp({
      path: `/incidents/${INCIDENT_ID}`,
      apiFetch,
      session: TEST_RESPONDER_SESSION,
    })

    const capsule = await screen.findByRole('region', { name: 'Incident Capsule' })
    await user.click(within(capsule).getByRole('button', { name: 'Export capsule' }))

    await waitFor(() => {
      expect(sessionStore.getSnapshot().session?.role).toBe('viewer')
    })
    expect(within(capsule).getByText(/does not permit exporting capsules/)).toBeVisible()
    expect(within(capsule).queryByRole('button')).not.toBeInTheDocument()
    expect(screen.getByText(/\(viewer\)/)).toBeInTheDocument() // the top bar
    expect(sessionStore.getSnapshot().session?.token).toBe(TEST_OPERATOR_TOKEN)
  })

  it('shows the signed-in role in the top bar', async () => {
    renderApp({ path: '/', session: TEST_RESPONDER_SESSION })

    expect(await screen.findByText(/\(responder\)/)).toBeInTheDocument()
  })
})

describe('the session', () => {
  it('forgets a session stored before roles existed', () => {
    window.sessionStorage.setItem(
      SESSION_STORAGE_KEY,
      JSON.stringify({ token: TEST_OPERATOR_TOKEN, operatorName: 'alice' }),
    )

    renderApp({ path: '/' })

    expect(screen.getByRole('link', { name: 'Sign in' })).toBeInTheDocument()
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })

  it('keeps the role and permissions of a session', () => {
    renderApp({ path: '/', session: TEST_VIEWER_SESSION })

    expect(JSON.parse(window.sessionStorage.getItem(SESSION_STORAGE_KEY) ?? 'null')).toEqual(
      TEST_VIEWER_SESSION,
    )
  })
})

function entry(sequence: number, overrides: Record<string, unknown> = {}) {
  return {
    sequence,
    occurred_at: '2026-11-28T12:00:00Z',
    actor: { kind: 'host', name: 'root' },
    action: 'device.register',
    outcome: 'succeeded',
    target: { kind: 'device', id: `node-${String(sequence)}` },
    details: {},
    ...overrides,
  }
}

describe('the audit log page', () => {
  it('is in the navigation and asks signed-out visitors to sign in', async () => {
    renderApp({ path: '/audit-log' })

    const navigation = screen.getByRole('navigation', { name: 'Primary' })
    expect(within(navigation).getByRole('link', { name: 'Audit log' })).toBeInTheDocument()
    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see audit entries' }),
    ).toBeInTheDocument()
  })

  it('tells operators without the admin role why they cannot read it, without asking the API', async () => {
    const apiFetch = routeFetch({})
    renderApp({ path: '/audit-log', apiFetch, session: TEST_RESPONDER_SESSION })

    expect(
      await screen.findByRole('heading', { name: 'Only administrators read the audit log' }),
    ).toBeInTheDocument()
    expect(screen.getByText(/Your role, responder, does not permit/)).toBeVisible()
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it('lists entries newest first, as text, and loads older ones', async () => {
    const apiFetch = routeFetch({
      '/api/v1/audit-log': (url) => {
        if (url.searchParams.get('cursor') === 'older') {
          return jsonResponse({ entries: [entry(1)], next_cursor: null })
        }
        return jsonResponse({
          entries: [
            entry(3, {
              actor: { kind: 'operator', name: 'mallory' },
              action: 'capsule.export',
              outcome: 'denied',
              target: { kind: 'incident', id: INCIDENT_ID },
              details: { role: 'viewer', permission: 'export_capsules' },
            }),
            entry(2, {
              actor: { kind: 'system', name: 'retention' },
              action: 'retention.delete_events',
              target: { kind: 'events', id: null },
              details: { telemetry: 12, complete: true, note: '<img src=x onerror=alert(1)>' },
            }),
          ],
          next_cursor: 'older',
        })
      },
    })
    const { user } = renderApp({ path: '/audit-log', apiFetch, session: TEST_SESSION })

    const table = await screen.findByRole('table', { name: 'Audit entries, newest first' })
    const [denied, retention] = within(table).getAllByRole('row').slice(1)
    expect(denied).toHaveTextContent('Capsule export')
    expect(denied).toHaveTextContent('mallory (operator)')
    expect(denied).toHaveTextContent(`Incident ${INCIDENT_ID}`)
    expect(denied).toHaveTextContent('Denied by role')
    expect(denied).toHaveTextContent('permission:export_capsules')
    expect(retention).toHaveTextContent('Expired events deleted')
    expect(retention).toHaveTextContent('retention (DebugLens)')
    expect(retention).toHaveTextContent('Stored events')
    expect(retention).toHaveTextContent('complete:yes')
    expect(retention).toHaveTextContent('<img src=x onerror=alert(1)>')
    expect(document.querySelector('img')).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Load older entries' }))

    expect(await within(table).findByText('root (API host account)')).toBeInTheDocument()
    expect(screen.getByText('3 entries, no older ones.')).toBeInTheDocument()
    expect(requestedUrls(apiFetch).at(-1)).toContain('cursor=older')
  })

  it('filters by action and outcome', async () => {
    const apiFetch = routeFetch({
      '/api/v1/audit-log': () => jsonResponse({ entries: [], next_cursor: null }),
    })
    const { user } = renderApp({ path: '/audit-log', apiFetch, session: TEST_SESSION })

    expect(await screen.findByText(/The audit log is empty/)).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Outcome'), 'denied')
    await user.selectOptions(screen.getByLabelText('Action'), 'Capsule export')

    expect(await screen.findByText('No audit entries match these filters.')).toBeInTheDocument()
    const last = new URL(requestedUrls(apiFetch).at(-1) ?? '')
    expect(last.searchParams.get('outcome')).toBe('denied')
    expect(last.searchParams.get('action')).toBe('capsule.export')
    expect(last.searchParams.get('limit')).toBe('50')
  })

  it('reads the role again when the API refuses an admin whose role was lowered', async () => {
    const apiFetch = routeFetch({
      '/api/v1/audit-log': () =>
        jsonResponse(
          {
            ...REFUSAL,
            detail: 'Your role, viewer, does not permit reading the audit log.',
            permission: 'read_audit_log',
          },
          403,
        ),
      '/api/v1/operators/me': () => jsonResponse(VIEWER),
    })
    const { sessionStore } = renderApp({ path: '/audit-log', apiFetch, session: TEST_SESSION })

    expect(
      await screen.findByRole('heading', { name: 'Only administrators read the audit log' }),
    ).toBeInTheDocument()
    expect(sessionStore.getSnapshot().session?.permissions).toEqual(['read_data'])
  })

  it('explains when the audit log cannot be loaded', async () => {
    renderApp({
      path: '/audit-log',
      apiFetch: routeFetch({ '/api/v1/audit-log': () => jsonResponse({ entries: 'nope' }) }),
      session: TEST_SESSION,
    })

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The audit log could not be loaded. The response does not match the DebugLens API contract.',
    )
  })
})
