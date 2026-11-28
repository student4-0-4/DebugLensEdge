import { describe, expect, it } from 'vitest'

import { AUDIT_ACTIONS, type AuditEntryRecord } from '../operator-session/types'
import {
  ACTION_WORDS,
  actionWords,
  actorWords,
  detailPairs,
  outcomePresentation,
  targetWords,
} from './describeAuditEntry'

const ENTRY: AuditEntryRecord = {
  sequence: 1,
  occurredAt: '2026-11-28T12:00:00Z',
  actorKind: 'host',
  actorName: 'root',
  action: 'device.delete',
  outcome: 'succeeded',
  targetKind: 'device',
  targetId: 'node-1',
  details: { events: 12, findings: 2, incidents: 0 },
}

describe('describeAuditEntry', () => {
  it('has words for every action the API records', () => {
    expect(Object.keys(ACTION_WORDS).sort()).toEqual([...AUDIT_ACTIONS].sort())
    expect(actionWords('operator.set_role')).toBe('Role change')
  })

  it('shows actions it does not know by their code', () => {
    expect(actionWords('device.teleport')).toBe('device.teleport')
  })

  it('names the actor and its kind', () => {
    expect(actorWords(ENTRY)).toBe('root (API host account)')
    expect(actorWords({ ...ENTRY, actorKind: 'operator', actorName: 'alice' })).toBe(
      'alice (operator)',
    )
    expect(actorWords({ ...ENTRY, actorKind: 'system', actorName: 'retention' })).toBe(
      'retention (DebugLens)',
    )
    expect(actorWords({ ...ENTRY, actorKind: 'robot', actorName: 'r2' })).toBe('r2 (robot)')
  })

  it('names the target, if any', () => {
    expect(targetWords(ENTRY)).toBe('Device node-1')
    expect(targetWords({ ...ENTRY, targetKind: 'events', targetId: null })).toBe('Stored events')
    expect(targetWords({ ...ENTRY, targetKind: null, targetId: null })).toBeNull()
  })

  it('labels outcomes with text', () => {
    expect(outcomePresentation('succeeded')).toEqual({ label: 'Succeeded', tone: 'success' })
    expect(outcomePresentation('denied')).toEqual({ label: 'Denied by role', tone: 'warning' })
    expect(outcomePresentation('postponed')).toEqual({ label: 'postponed', tone: 'neutral' })
  })

  it('lists details sorted by key', () => {
    expect(detailPairs({ request_sha256: 'abc', complete: false, bytes: 2048 })).toEqual([
      ['bytes', '2048'],
      ['complete', 'no'],
      ['request sha256', 'abc'],
    ])
    expect(detailPairs({})).toEqual([])
  })
})
