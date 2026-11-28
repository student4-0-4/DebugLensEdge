import { describe, expect, it } from 'vitest'

import { jsonResponse, stubFetch } from '../../test/fetchStubs'
import { TEST_OPERATOR_TOKEN } from '../../test/renderApp'
import {
  auditLogPath,
  getBlob,
  getJson,
  OPERATOR_PATH,
  parseAuditLogPage,
  parseOperator,
  postJson,
} from './queryClient'

const CONFIG = { baseUrl: 'http://api.test', configurationWarning: null }
const OPTIONS = { token: TEST_OPERATOR_TOKEN, config: CONFIG }

const REFUSAL = {
  type: 'about:blank',
  title: 'Forbidden',
  status: 403,
  detail: 'Your role, viewer, does not permit reading the audit log.',
  reason: 'insufficient_role',
}

describe('parseOperator', () => {
  it('reads the name, role, and permissions', () => {
    expect(
      parseOperator({
        name: 'bob',
        role: 'responder',
        permissions: ['read_data', 'export_capsules'],
      }),
    ).toEqual({ name: 'bob', role: 'responder', permissions: ['read_data', 'export_capsules'] })
  })

  it('ignores permissions it does not know and keeps unknown role names', () => {
    expect(
      parseOperator({ name: 'bob', role: 'auditor', permissions: ['read_data', 'fly'] }),
    ).toEqual({ name: 'bob', role: 'auditor', permissions: ['read_data'] })
  })

  it.each([
    { name: 'bob' },
    { name: 'bob', role: '', permissions: [] },
    { name: 'bob', role: 'viewer', permissions: 'read_data' },
    { name: 'bob', role: 'viewer', permissions: [1] },
    { role: 'viewer', permissions: [] },
  ])('refuses a payload without a valid role or permissions: %j', (payload) => {
    expect(parseOperator(payload)).toBeNull()
  })
})

describe('refusals for a role', () => {
  it('reports a 403 with the API explanation', async () => {
    const fetchFn = stubFetch(() => jsonResponse(REFUSAL, 403))

    expect(await getJson('/api/v1/audit-log', parseAuditLogPage, { ...OPTIONS, fetchFn })).toEqual({
      kind: 'failed',
      reason: REFUSAL.detail,
      forbidden: true,
    })
    expect(await getBlob('/api/v1/incidents/x/capsule', { ...OPTIONS, fetchFn })).toEqual({
      kind: 'failed',
      reason: REFUSAL.detail,
      forbidden: true,
    })
    expect(
      await postJson('/api/v1/incidents/x/analyses', {}, parseOperator, { ...OPTIONS, fetchFn }),
    ).toEqual({ kind: 'failed', reason: REFUSAL.detail, forbidden: true })
  })

  it('reports a 403 without problem details in its own words', async () => {
    const fetchFn = stubFetch(() => new Response('denied', { status: 403 }))

    expect(await getJson(OPERATOR_PATH, parseOperator, { ...OPTIONS, fetchFn })).toEqual({
      kind: 'failed',
      reason: 'Your role does not permit this.',
      forbidden: true,
    })
  })
})

describe('the audit log', () => {
  it('asks for pages of 50 with the filters and the cursor', () => {
    expect(auditLogPath({})).toBe('/api/v1/audit-log?limit=50')
    expect(auditLogPath({ action: 'capsule.export', outcome: 'denied' }, 'abc')).toBe(
      '/api/v1/audit-log?limit=50&action=capsule.export&outcome=denied&cursor=abc',
    )
  })

  it('reads entries with and without a target', () => {
    const page = parseAuditLogPage({
      entries: [
        {
          sequence: 2,
          occurred_at: '2026-11-28T12:00:00Z',
          actor: { kind: 'operator', name: 'alice' },
          action: 'capsule.export',
          outcome: 'succeeded',
          target: { kind: 'incident', id: 'abc' },
          details: { events: 12, complete: true, bytes: 2048, note: 'x' },
        },
        {
          sequence: 1,
          occurred_at: '2026-11-28T11:00:00Z',
          actor: { kind: 'system', name: 'retention' },
          action: 'retention.delete_audit_entries',
          outcome: 'succeeded',
          target: { kind: 'audit_log', id: null },
          details: {},
        },
      ],
      next_cursor: null,
    })

    expect(page).toEqual({
      entries: [
        {
          sequence: 2,
          occurredAt: '2026-11-28T12:00:00Z',
          actorKind: 'operator',
          actorName: 'alice',
          action: 'capsule.export',
          outcome: 'succeeded',
          targetKind: 'incident',
          targetId: 'abc',
          details: { events: 12, complete: true, bytes: 2048, note: 'x' },
        },
        {
          sequence: 1,
          occurredAt: '2026-11-28T11:00:00Z',
          actorKind: 'system',
          actorName: 'retention',
          action: 'retention.delete_audit_entries',
          outcome: 'succeeded',
          targetKind: 'audit_log',
          targetId: null,
          details: {},
        },
      ],
      nextCursor: null,
    })
  })

  const valid = {
    sequence: 1,
    occurred_at: '2026-11-28T12:00:00Z',
    actor: { kind: 'host', name: 'root' },
    action: 'device.register',
    outcome: 'succeeded',
    target: null,
    details: {},
  }

  it.each([
    { ...valid, sequence: -1 },
    { ...valid, actor: { kind: 'host' } },
    { ...valid, target: { kind: 'device' } },
    { ...valid, details: { nested: { a: 1 } } },
    { ...valid, details: null },
    { ...valid, action: '' },
  ])('refuses a page with an invalid entry: %j', (invalid) => {
    expect(parseAuditLogPage({ entries: [valid, invalid], next_cursor: null })).toBeNull()
  })

  it('refuses a payload without entries', () => {
    expect(parseAuditLogPage({ next_cursor: null })).toBeNull()
    expect(parseAuditLogPage({ entries: [], next_cursor: 3 })).toBeNull()
  })
})
