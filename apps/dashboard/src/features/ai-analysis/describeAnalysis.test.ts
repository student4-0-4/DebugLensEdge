import { describe, expect, it } from 'vitest'

import type { AnalysisRecord } from '../operator-session/types'
import {
  briefWords,
  describesEarlierState,
  destinationWords,
  eventCitation,
  findingCitation,
  isWaiting,
  providerName,
  rejectionWords,
} from './describeAnalysis'

function analysis(overrides: Partial<AnalysisRecord> = {}): AnalysisRecord {
  return {
    analysisId: '0194a1b2-0000-7000-8000-00000000a001',
    incidentId: '0194a1b2-0000-7000-8000-000000000001',
    status: 'completed',
    provider: 'ollama',
    location: 'local',
    model: 'llama3.2',
    answeredBy: 'llama3.2:latest',
    requestedBy: 'alice',
    requestedAt: '2026-11-27T12:00:00Z',
    incidentUpdatedAt: '2026-11-27T11:59:00Z',
    startedAt: '2026-11-27T12:00:01Z',
    completedAt: '2026-11-27T12:00:30Z',
    requestSha256: 'a'.repeat(64),
    requestBytes: 2048,
    summary: [],
    ranking: [],
    rejected: [],
    citedFindings: [],
    citedEvents: [],
    error: null,
    ...overrides,
  }
}

describe('describeAnalysis', () => {
  it('names the providers', () => {
    expect(providerName('ollama')).toBe('Ollama')
    expect(providerName('anthropic')).toBe('Anthropic')
    expect(providerName('other')).toBe('other')
  })

  it('says who receives the brief', () => {
    expect(
      destinationWords({
        provider: 'ollama',
        location: 'local',
        model: 'llama3.2',
        url: 'http://127.0.0.1:11434/api/chat',
      }),
    ).toBe(
      'The model llama3.2 on the Ollama server at http://127.0.0.1:11434/api/chat, which your organization runs: the brief stays on machines you control.',
    )
    expect(
      destinationWords({
        provider: 'anthropic',
        location: 'remote',
        model: 'claude-opus-5-5',
        url: 'https://api.anthropic.com/v1/messages',
      }),
    ).toContain('a remote service: the brief leaves this installation')
  })

  it('knows which analyses have not ended', () => {
    expect(isWaiting(analysis({ status: 'pending' }))).toBe(true)
    expect(isWaiting(analysis({ status: 'running' }))).toBe(true)
    expect(isWaiting(analysis({ status: 'completed' }))).toBe(false)
    expect(isWaiting(analysis({ status: 'failed' }))).toBe(false)
  })

  it('notices when the incident changed after the analysis was requested', () => {
    expect(describesEarlierState(analysis(), '2026-11-27T11:59:00Z')).toBe(false)
    expect(describesEarlierState(analysis(), '2026-11-27T12:05:00Z')).toBe(true)
  })

  it('describes what a brief holds and leaves out', () => {
    expect(
      briefWords({
        findings: 2,
        hypotheses: 1,
        events: 12,
        omittedFindings: 0,
        omittedEvents: 0,
      }),
    ).toBe('2 findings, one hypothesis, and 12 events')
    expect(
      briefWords({
        findings: 40,
        hypotheses: 0,
        events: 60,
        omittedFindings: 3,
        omittedEvents: 1,
      }),
    ).toBe(
      "40 findings, 0 hypotheses, and 60 events; 3 findings and one event left out by the brief's limits",
    )
  })

  it('words rejections and citations', () => {
    expect(rejectionWords({ part: 'summary', reason: 'cites evidence that was not sent' })).toBe(
      'A statement cites evidence that was not sent.',
    )
    expect(rejectionWords({ part: 'ranking', reason: 'repeats a hypothesis' })).toBe(
      'A ranked hypothesis repeats a hypothesis.',
    )
    expect(
      findingCitation({
        findingId: 'f',
        title: 'Application errors',
        ruleId: 'app.errors',
        deviceId: 'node-1',
      }),
    ).toBe('Application errors on node-1')
    const event = {
      eventId: 'e',
      name: 'app.io_error',
      kind: 'log' as const,
      severity: 'error' as const,
      deviceId: 'node-1',
      occurredAt: 'not a date',
      stored: false,
    }
    expect(eventCitation(event)).toBe('app.io_error on node-1 at not a date (no longer stored)')
    expect(eventCitation({ ...event, stored: true })).toBe('app.io_error on node-1 at not a date')
  })
})
