import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { SESSION_STORAGE_KEY } from '../features/operator-session/sessionStore'
import { storedEvent } from '../test/eventFixtures'
import { jsonResponse, requestedUrls, routeFetch } from '../test/fetchStubs'
import { renderApp, TEST_SESSION } from '../test/renderApp'

const REPEATED_FAILURES = {
  rule_id: 'auth.repeated-failures',
  title: 'Repeated authentication failures',
  description: 'Someone may be guessing credentials.',
  severity: 'warning',
  enabled: true,
  threshold: 5,
  window_seconds: 300,
  source: 'authentication.toml',
  conditions: [
    { field: 'kind', operator: 'equals', value: 'security' },
    { field: 'outcome', operator: 'equals', value: 'failure' },
    { field: 'action', operator: 'one_of', value: ['login', 'sudo'] },
  ],
  finding_count: 2,
  last_finding_at: '2026-11-25T13:00:00Z',
}

const OVERHEATING = {
  rule_id: 'health.overheating',
  title: 'Overheating',
  description: null,
  severity: 'error',
  enabled: false,
  threshold: 1,
  window_seconds: 900,
  source: 'device-health.toml',
  conditions: [
    { field: 'value', operator: 'above', value: 85 },
    { field: 'attributes.zone', operator: 'equals', value: 'north' },
  ],
  finding_count: 0,
  last_finding_at: null,
}

const DEVICES = {
  devices: [
    {
      device_id: 'gateway-01',
      status: 'active',
      registered_at: '2026-11-25T10:00:00Z',
      token_issued_at: '2026-11-25T10:00:00Z',
      revoked_at: null,
      event_count: 5,
      last_received_at: '2026-11-25T12:02:00Z',
    },
  ],
}

function findingId(index: number): string {
  return `0194a1b2-0000-7000-8000-0000000000${String(index).padStart(2, '0')}`
}

function finding(index: number, overrides: Record<string, unknown> = {}) {
  return {
    finding_id: findingId(index),
    rule_id: 'auth.repeated-failures',
    title: 'Repeated authentication failures',
    severity: 'warning',
    device_id: 'gateway-01',
    first_seen_at: '2026-11-25T12:00:00Z',
    last_seen_at: '2026-11-25T12:02:00Z',
    event_count: 5,
    created_at: '2026-11-25T12:02:01Z',
    updated_at: '2026-11-25T12:02:01Z',
    ...overrides,
  }
}

const EVIDENCE = storedEvent({
  kind: 'security',
  name: 'auth.login_failed',
  severity: 'warning',
  source: { device_id: 'gateway-01' },
  payload: { category: 'authentication', action: 'login', outcome: 'failure' },
})

/** The stubbed API: two rules, one device, and two pages of findings. */
function rulesApi(
  rules: unknown = {
    rules_configured: true,
    rules: [REPEATED_FAILURES, OVERHEATING],
    hypothesis_rules: [],
  },
) {
  return routeFetch({
    '/api/v1/rules': () => jsonResponse(rules),
    '/api/v1/devices': () => jsonResponse(DEVICES),
    '/api/v1/findings': (url) => {
      if (url.searchParams.get('cursor') === 'page-2') {
        return jsonResponse({ findings: [finding(3)], next_cursor: null })
      }
      if (url.searchParams.get('rule_id') === 'health.overheating') {
        return jsonResponse({ findings: [], next_cursor: null })
      }
      return jsonResponse({
        findings: [
          finding(1),
          finding(2, { event_count: 0, first_seen_at: '2026-11-25T12:02:00Z' }),
        ],
        next_cursor: 'page-2',
      })
    },
    [`/api/v1/findings/${findingId(1)}`]: () =>
      jsonResponse({ ...finding(1), evidence: [EVIDENCE] }),
  })
}

describe('rules', () => {
  it('asks visitors to sign in', async () => {
    renderApp({ path: '/rules', apiFetch: rulesApi() })

    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see rules' }),
    ).toBeInTheDocument()
  })

  it('lists the loaded rules in words', async () => {
    renderApp({ path: '/rules', apiFetch: rulesApi(), session: TEST_SESSION })

    const list = await screen.findByRole('list', { name: 'Detection rules' })
    const [first, second, ...rest] = Array.from(list.children).filter(
      (child): child is HTMLElement => child instanceof HTMLElement,
    )
    if (first === undefined || second === undefined) {
      throw new Error('two rules expected')
    }
    expect(rest).toEqual([])
    expect(first).toHaveTextContent('Repeated authentication failures')
    expect(first).toHaveTextContent('Enabled')
    expect(first).toHaveTextContent('Someone may be guessing credentials.')
    const conditions = within(first).getByRole('list', {
      name: 'Conditions of Repeated authentication failures',
    })
    expect(
      within(conditions)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['kind is "security"', 'outcome is "failure"', 'action is one of "login", "sudo"'])
    expect(first).toHaveTextContent('At least 5 matching events from one device within 5 minutes.')
    expect(within(first).getByRole('link', { name: '2 findings' })).toHaveAttribute(
      'href',
      '/findings?rule_id=auth.repeated-failures',
    )
    expect(second).toHaveTextContent('Disabled')
    expect(second).toHaveTextContent('attribute zone is "north"')
    expect(second).toHaveTextContent(
      'Every matching event. Matches at most 15 minutes apart are grouped into one finding.',
    )
    expect(second).toHaveTextContent('No findings yet.')
    expect(screen.getByText('2 rules, 1 enabled.')).toBeInTheDocument()
  })

  it('lists the hypothesis rules with the rules they relate', async () => {
    renderApp({
      path: '/rules',
      apiFetch: rulesApi({
        rules_configured: true,
        rules: [REPEATED_FAILURES, OVERHEATING],
        hypothesis_rules: [
          {
            rule_id: 'heat-before-guessing',
            title: 'Heat makes logins fail',
            description: 'An odd relation, for the test.',
            cause_rule_id: 'health.overheating',
            effect_rule_id: 'auth.repeated-failures',
            max_delay_seconds: 1800,
            same_device: true,
            source: 'hypotheses.toml',
          },
        ],
      }),
      session: TEST_SESSION,
    })

    const list = await screen.findByRole('list', { name: 'Hypothesis rules' })
    const [relation] = within(list).getAllByRole('listitem')
    expect(relation).toHaveTextContent('Heat makes logins fail')
    expect(relation).toHaveTextContent('An odd relation, for the test.')
    expect(relation).toHaveTextContent(
      'Applies when a finding of "Repeated authentication failures" starts on the same device at most 30 minutes after a finding of "Overheating" was last seen, and not before it started.',
    )
    expect(relation).toHaveTextContent('From hypotheses.toml.')
  })

  it('explains how to configure rules when none are', async () => {
    renderApp({
      path: '/rules',
      apiFetch: rulesApi({ rules_configured: false, rules: [], hypothesis_rules: [] }),
      session: TEST_SESSION,
    })

    expect(
      await screen.findByText(/the API host has no rules directory configured/),
    ).toBeInTheDocument()
    expect(screen.getByText('DEBUGLENS_API_RULES_DIR')).toBeInTheDocument()
  })

  it('says so when the rules directory is empty', async () => {
    renderApp({
      path: '/rules',
      apiFetch: rulesApi({ rules_configured: true, rules: [], hypothesis_rules: [] }),
      session: TEST_SESSION,
    })

    expect(await screen.findByText(/holds no rule files/)).toBeInTheDocument()
  })

  it('opens the findings of a rule', async () => {
    const apiFetch = rulesApi()
    const { user, router } = renderApp({ path: '/rules', apiFetch, session: TEST_SESSION })

    await user.click(await screen.findByRole('link', { name: '2 findings' }))

    expect(await screen.findByRole('heading', { level: 1, name: 'Findings' })).toBeInTheDocument()
    expect(router.state.location.search).toBe('?rule_id=auth.repeated-failures')
    await waitFor(() => {
      expect(screen.getByLabelText('Rule')).toHaveValue('auth.repeated-failures')
    })
    expect(
      requestedUrls(apiFetch).some((url) => url.includes('rule_id=auth.repeated-failures')),
    ).toBe(true)
  })
})

describe('findings', () => {
  it('asks visitors to sign in', async () => {
    renderApp({ path: '/findings', apiFetch: rulesApi() })

    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see findings' }),
    ).toBeInTheDocument()
  })

  it('lists findings and loads older ones on request', async () => {
    const { user } = renderApp({ path: '/findings', apiFetch: rulesApi(), session: TEST_SESSION })

    const list = await screen.findByRole('list', { name: 'Findings' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent('Repeated authentication failures')
    expect(items[0]).toHaveTextContent('Device gateway-01: 5 evidence events, from')
    expect(items[1]).toHaveTextContent('no evidence events left (they were deleted), at')

    await user.click(screen.getByRole('button', { name: 'Load more' }))

    await waitFor(() => {
      expect(within(list).getAllByRole('listitem')).toHaveLength(3)
    })
    expect(screen.getByText('3 findings, no older ones.')).toBeInTheDocument()
  })

  it('filters by rule', async () => {
    const apiFetch = rulesApi()
    const { user } = renderApp({ path: '/findings', apiFetch, session: TEST_SESSION })
    await screen.findByRole('list', { name: 'Findings' })
    const rule = screen.getByLabelText('Rule')
    await waitFor(() => {
      expect(within(rule).getByRole('option', { name: 'Overheating' })).toBeInTheDocument()
    })

    await user.selectOptions(rule, 'health.overheating')

    expect(await screen.findByText(/No findings match these filters/)).toBeInTheDocument()
    expect(requestedUrls(apiFetch).some((url) => url.includes('rule_id=health.overheating'))).toBe(
      true,
    )
  })

  it('shows the evidence of a finding on request', async () => {
    const { user } = renderApp({ path: '/findings', apiFetch: rulesApi(), session: TEST_SESSION })
    const list = await screen.findByRole('list', { name: 'Findings' })
    const [first] = within(list).getAllByRole('listitem')
    if (first === undefined) {
      throw new Error('no finding listed')
    }
    const toggle = within(first).getByRole('button', { name: 'Show evidence' })

    await user.click(toggle)

    const evidence = await within(first).findByRole('list', {
      name: 'Evidence of Repeated authentication failures',
    })
    expect(within(evidence).getByText('auth.login_failed')).toBeInTheDocument()
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(toggle).toHaveTextContent('Hide evidence')

    await user.click(toggle)

    expect(within(first).queryByRole('list', { name: /Evidence of/ })).not.toBeInTheDocument()
  })

  it('keeps a rule from the address selectable when it is no longer loaded', async () => {
    const apiFetch = rulesApi()
    renderApp({ path: '/findings?rule_id=gone.rule', apiFetch, session: TEST_SESSION })

    const rule = await screen.findByLabelText('Rule')
    await waitFor(() => {
      expect(
        within(rule).getByRole('option', { name: 'gone.rule (not loaded)' }),
      ).toBeInTheDocument()
    })
    expect(rule).toHaveValue('gone.rule')
    expect(requestedUrls(apiFetch).some((url) => url.includes('rule_id=gone.rule'))).toBe(true)
  })

  it('signs out when the API stops accepting the token', async () => {
    const apiFetch = routeFetch({
      '/api/v1/rules': () => jsonResponse({ status: 401 }, 401),
      '/api/v1/devices': () => jsonResponse({ status: 401 }, 401),
      '/api/v1/findings': () => jsonResponse({ status: 401 }, 401),
    })
    renderApp({ path: '/findings', apiFetch, session: TEST_SESSION })

    expect(
      await screen.findByRole('heading', { level: 2, name: 'Sign in to see findings' }),
    ).toBeInTheDocument()
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBeNull()
  })
})
