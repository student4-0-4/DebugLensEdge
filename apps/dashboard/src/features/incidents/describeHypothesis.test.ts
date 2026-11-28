import { describe, expect, it } from 'vitest'

import type { FindingRecord, HypothesisRecord } from '../operator-session/types'
import { describeHypothesis, formatDelay, joinWords, shortTraceId } from './describeHypothesis'

function finding(id: string, title: string, firstSeenAt: string, deviceId = 'gateway-01') {
  const record: FindingRecord = {
    findingId: id,
    kind: 'rule',
    ruleId: title.toLowerCase().replaceAll(' ', '.'),
    title,
    severity: 'error',
    deviceId,
    firstSeenAt,
    lastSeenAt: firstSeenAt,
    eventCount: 1,
    createdAt: firstSeenAt,
    updatedAt: firstSeenAt,
  }
  return record
}

const HEAT = finding('f1', 'Overheating', '2026-11-26T12:00:00Z')
const ERRORS = finding('f2', 'Application errors', '2026-11-26T12:10:00Z')
const DISK = finding('f3', 'Disk full', '2026-11-26T12:12:30Z', 'sensor-02')
const FINDINGS = new Map([HEAT, ERRORS, DISK].map((f) => [f.findingId, f]))

function hypothesis(overrides: Partial<HypothesisRecord>): HypothesisRecord {
  return {
    rank: 1,
    basis: 'time',
    relation: null,
    traceId: null,
    causeFindingId: 'f1',
    causeEvent: null,
    effectFindingIds: ['f2'],
    evidenceEventIds: [],
    ...overrides,
  }
}

describe('describeHypothesis', () => {
  it('describes a declared relation with its title', () => {
    const words = describeHypothesis(
      hypothesis({
        basis: 'declared',
        relation: { ruleId: 'heat-causes-errors', title: 'Heat causes errors', description: null },
        effectFindingIds: ['f2', 'f3'],
      }),
      FINDINGS,
    )

    expect(words.title).toBe('Heat causes errors')
    expect(words.statement).toBe(
      'Overheating on gateway-01 came first; then Application errors on gateway-01 10 minutes later and Disk full on sensor-02 13 minutes later.',
    )
    expect(words.causeAt).toBe('2026-11-26T12:00:00Z')
  })

  it('describes the first failure of a trace', () => {
    const words = describeHypothesis(
      hypothesis({
        basis: 'trace',
        traceId: '4bf92f3577b34da6a3ce929d0e0e4736',
        causeFindingId: null,
        causeEvent: {
          eventId: 'e1',
          deviceId: 'gateway-01',
          kind: 'log',
          name: 'fan.stalled',
          severity: 'warning',
          occurredAt: '2026-11-26T11:59:00Z',
        },
        effectFindingIds: ['f1'],
      }),
      FINDINGS,
    )

    expect(words.title).toBe('First warning or worse in trace 4bf92f35…')
    expect(words.statement).toBe(
      'fan.stalled on gateway-01 was the first event of severity warning or higher in trace 4bf92f35…; then Overheating on gateway-01 60 seconds later.',
    )
  })

  it('names the finding that a first failure is evidence of', () => {
    const words = describeHypothesis(
      hypothesis({
        basis: 'trace',
        traceId: '4bf92f3577b34da6a3ce929d0e0e4736',
        causeEvent: {
          eventId: 'e1',
          deviceId: 'gateway-01',
          kind: 'telemetry',
          name: 'sensor.temperature',
          severity: 'warning',
          occurredAt: '2026-11-26T12:00:00Z',
        },
      }),
      FINDINGS,
    )

    expect(words.statement).toContain('sensor.temperature on gateway-01, evidence of Overheating,')
  })

  it('describes the time order', () => {
    const words = describeHypothesis(hypothesis({}), FINDINGS)

    expect(words.title).toBe('Overheating started first')
    expect(words.statement).toBe(
      'Overheating on gateway-01 came first; then Application errors on gateway-01 10 minutes later.',
    )
  })

  it('copes with findings it does not know and simultaneous starts', () => {
    const words = describeHypothesis(
      hypothesis({ effectFindingIds: ['gone', 'f1'] }),
      new Map([[HEAT.findingId, HEAT]]),
    )

    expect(words.statement).toBe(
      'Overheating on gateway-01 came first; then another finding and Overheating on gateway-01 at the same time.',
    )
  })
})

describe('formatDelay', () => {
  it.each([
    [0, '0 seconds'],
    [1_000, '1 second'],
    [89_000, '89 seconds'],
    [90_000, '2 minutes'],
    [60 * 60_000, '60 minutes'],
    [3 * 3_600_000, '3 hours'],
    [72 * 3_600_000, '3 days'],
    [-5_000, '0 seconds'],
  ])('%d ms is %s', (milliseconds, expected) => {
    expect(formatDelay(milliseconds)).toBe(expected)
  })
})

describe('joinWords', () => {
  it('joins one, two, and more words', () => {
    expect(joinWords([])).toBe('')
    expect(joinWords(['a'])).toBe('a')
    expect(joinWords(['a', 'b'])).toBe('a and b')
    expect(joinWords(['a', 'b', 'c'])).toBe('a, b, and c')
  })
})

describe('shortTraceId', () => {
  it('keeps the first eight digits', () => {
    expect(shortTraceId('4bf92f3577b34da6a3ce929d0e0e4736')).toBe('4bf92f35…')
  })
})
