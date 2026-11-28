import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { storedEvent } from '../test/eventFixtures'
import { SESSION_STORAGE_KEY } from '../features/operator-session/sessionStore'
import { authorizationOf, jsonResponse, requestedUrls, routeFetch } from '../test/fetchStubs'
import { renderApp, TEST_OPERATOR_TOKEN, TEST_SESSION } from '../test/renderApp'

const DEVICES = {
  devices: [
    {
      device_id: 'greenhouse-node-07',
      status: 'active',
      registered_at: '2026-11-25T10:00:00Z',
      token_issued_at: '2026-11-25T10:00:00Z',
      revoked_at: null,
      event_count: 3,
      last_received_at: '2026-11-25T12:00:01Z',
    },
    {
      device_id: 'old-node',
      status: 'revoked',
      registered_at: '2026-11-20T10:00:00Z',
      token_issued_at: '2026-11-20T10:00:00Z',
      revoked_at: '2026-11-21T10:00:00Z',
      event_count: 0,
      last_received_at: null,
    },
  ],
}

function eventWithId(index: number, overrides: Record<string, unknown> = {}) {
  return storedEvent({
    event_id: `0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a${String(index).padStart(2, '0')}`,
    ...overrides,
  })
}

/** The stubbed API: one operator, two devices, and two pages of events. */
function operatorApi() {
  return routeFetch({
    '/api/v1/operators/me': (_url, init) =>
      authorizationOf(init) === `Bearer ${TEST_OPERATOR_TOKEN}`
        ? jsonResponse({
            name: 'alice',
            role: 'admin',
            permissions: ['read_data', 'export_capsules', 'request_ai_analyses', 'read_audit_log'],
          })
        : jsonResponse({ status: 401 }, 401),
    '/api/v1/devices': () => jsonResponse(DEVICES),
    '/api/v1/events': (url) => {
      if (url.searchParams.get('cursor') === 'page-2') {
        return jsonResponse({ events: [eventWithId(3)], next_cursor: null })
      }
      if (url.searchParams.get('kind') === 'log') {
        return jsonResponse({
          events: [
            eventWithId(9, {
              kind: 'log',
              name: 'app.log',
              severity: 'error',
              payload: { message: '<script>alert(1)</script> disk full' },
            }),
          ],
          next_cursor: null,
        })
      }
      return jsonResponse({ events: [eventWithId(1), eventWithId(2)], next_cursor: 'page-2' })
    },
  })
}

describe('signing in', () => {
  it('checks the token with the API and opens the events', async () => {
    const apiFetch = operatorApi()
    const { user, router } = renderApp({ path: '/sign-in', apiFetch })

    await user.type(await screen.findByLabelText('Operator token'), TEST_OPERATOR_TOKEN)
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('heading', { level: 1, name: 'Events' })).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/events')
    expect(screen.getByText('alice')).toBeInTheDocument() // top bar: "Signed in as alice"
    expect(JSON.parse(window.sessionStorage.getItem(SESSION_STORAGE_KEY) ?? 'null')).toEqual(
      TEST_SESSION,
    )
  })

  it('returns to the page that asked for the sign-in', async () => {
    const { user, router } = renderApp({ path: '/devices', apiFetch: operatorApi() })

    const prompt = await screen.findByRole('heading', { level: 2, name: 'Sign in to see devices' })
    await user.click(
      within(prompt.parentElement ?? document.body).getByRole('link', { name: 'Sign in' }),
    )
    await user.type(await screen.findByLabelText('Operator token'), TEST_OPERATOR_TOKEN)
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByText('greenhouse-node-07')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/devices')
  })

  it('explains a token that is not an operator token without asking the API', async () => {
    const apiFetch = operatorApi()
    const { user } = renderApp({ path: '/sign-in', apiFetch })

    await user.type(await screen.findByLabelText('Operator token'), `dlt_${'a'.repeat(43)}`)
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('not an operator token')
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it('reports a token the API does not accept', async () => {
    const { user } = renderApp({ path: '/sign-in', apiFetch: operatorApi() })

    await user.type(await screen.findByLabelText('Operator token'), `dlo_${'b'.repeat(43)}`)
    await user.click(screen.getByRole('button', { name: 'Sign in' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('did not accept this token')
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })

  it('signs out from the top bar', async () => {
    const { user } = renderApp({ path: '/devices', apiFetch: operatorApi(), session: TEST_SESSION })
    await screen.findByText('greenhouse-node-07')

    await user.click(screen.getByRole('button', { name: 'Sign out' }))

    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see devices' }),
    ).toBeInTheDocument()
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })
})

describe('devices', () => {
  it('lists registered devices with their status and events', async () => {
    renderApp({ path: '/devices', apiFetch: operatorApi(), session: TEST_SESSION })

    const table = await screen.findByRole('table', { name: 'Registered devices' })
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(3)
    expect(rows[1]).toHaveTextContent('greenhouse-node-07')
    expect(rows[1]).toHaveTextContent('Active')
    expect(rows[1]).toHaveTextContent('3')
    expect(rows[2]).toHaveTextContent('Revoked')
    expect(rows[2]).toHaveTextContent('Never')
  })

  it('says so when no device is registered', async () => {
    const apiFetch = routeFetch({ '/api/v1/devices': () => jsonResponse({ devices: [] }) })
    renderApp({ path: '/devices', apiFetch, session: TEST_SESSION })

    expect(await screen.findByText(/No devices are registered yet/)).toBeInTheDocument()
  })

  it('reports an answer that does not match the contract', async () => {
    const apiFetch = routeFetch({ '/api/v1/devices': () => jsonResponse({ devices: 'none' }) })
    renderApp({ path: '/devices', apiFetch, session: TEST_SESSION })

    expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded')
  })
})

describe('events', () => {
  it('lists stored events and loads older ones on request', async () => {
    const { user } = renderApp({ path: '/events', apiFetch: operatorApi(), session: TEST_SESSION })

    const list = await screen.findByRole('list', { name: 'Stored events' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    expect(within(list).getAllByText('temperature = 21.5 Cel')).toHaveLength(2)

    await user.click(screen.getByRole('button', { name: 'Load more' }))

    await waitFor(() => {
      expect(within(list).getAllByRole('listitem')).toHaveLength(3)
    })
    expect(screen.getByText('3 events, no older ones.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
  })

  it('filters by kind and shows event content as text only', async () => {
    const apiFetch = operatorApi()
    const { user } = renderApp({ path: '/events', apiFetch, session: TEST_SESSION })
    await screen.findByRole('list', { name: 'Stored events' })

    await user.selectOptions(screen.getByLabelText('Kind'), 'log')

    expect(await screen.findByText('<script>alert(1)</script> disk full')).toBeInTheDocument()
    expect(document.querySelector('script')).toBeNull()
    expect(requestedUrls(apiFetch).some((url) => url.includes('kind=log'))).toBe(true)
  })

  it('offers registered devices as a filter', async () => {
    renderApp({ path: '/events', apiFetch: operatorApi(), session: TEST_SESSION })

    const device = await screen.findByLabelText('Device')
    await waitFor(() => {
      expect(within(device).getByRole('option', { name: 'greenhouse-node-07' })).toBeInTheDocument()
    })
  })

  it('signs out when the API stops accepting the token', async () => {
    const apiFetch = routeFetch({
      '/api/v1/devices': () => jsonResponse({ status: 401 }, 401),
      '/api/v1/events': () => jsonResponse({ status: 401 }, 401),
    })
    renderApp({ path: '/events', apiFetch, session: TEST_SESSION })

    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see events' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('no longer accepts your operator token')
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })
})
