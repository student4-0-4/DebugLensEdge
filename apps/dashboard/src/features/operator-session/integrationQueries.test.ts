import { describe, expect, it } from 'vitest'

import { parseIntegrations } from './queryClient'

const SDK = {
  integration: 'sdk',
  name: 'DebugLens SDK',
  state: 'connected',
  summary: 'Batches from the DebugLens SDK arrived within the last 15 minutes.',
  last_activity_at: '2026-11-28T11:58:00Z',
  requests: 2,
  events: 5,
  devices: 1,
}

const REPORT = {
  checked_at: '2026-11-28T12:00:00Z',
  api_started_at: '2026-11-28T09:00:00Z',
  window_seconds: 900,
  integrations: [SDK],
}

describe('parseIntegrations', () => {
  it('reads the report', () => {
    expect(parseIntegrations(REPORT)).toEqual({
      checkedAt: '2026-11-28T12:00:00Z',
      apiStartedAt: '2026-11-28T09:00:00Z',
      windowSeconds: 900,
      integrations: [
        {
          integration: 'sdk',
          name: 'DebugLens SDK',
          state: 'connected',
          summary: 'Batches from the DebugLens SDK arrived within the last 15 minutes.',
          lastActivityAt: '2026-11-28T11:58:00Z',
          requests: 2,
          events: 5,
          devices: 1,
        },
      ],
    })
  })

  it('reads every state the contract defines', () => {
    const states = [
      'connected',
      'disconnected',
      'configured',
      'not_configured',
      'disabled',
      'unsupported',
    ]
    for (const state of states) {
      const report = parseIntegrations({ ...REPORT, integrations: [{ ...SDK, state }] })
      expect(report?.integrations[0]?.state).toBe(state)
    }
  })

  it('keeps missing activity and counts as null', () => {
    const report = parseIntegrations({
      ...REPORT,
      integrations: [
        { ...SDK, last_activity_at: null, requests: null, events: null, devices: null },
      ],
    })

    expect(report?.integrations[0]).toMatchObject({
      lastActivityAt: null,
      requests: null,
      events: null,
      devices: null,
    })
  })

  it.each([
    ['an unknown state', { ...SDK, state: 'online' }],
    ['a negative count', { ...SDK, requests: -1 }],
    ['a fractional count', { ...SDK, events: 1.5 }],
    ['a missing count', { ...SDK, devices: undefined }],
    ['an empty summary', { ...SDK, summary: '' }],
    ['a missing id', { ...SDK, integration: undefined }],
  ])('rejects %s', (_case, item) => {
    expect(parseIntegrations({ ...REPORT, integrations: [item] })).toBeNull()
  })

  it('rejects a report without its times or window', () => {
    expect(parseIntegrations({ ...REPORT, checked_at: undefined })).toBeNull()
    expect(parseIntegrations({ ...REPORT, api_started_at: '' })).toBeNull()
    expect(parseIntegrations({ ...REPORT, window_seconds: '900' })).toBeNull()
    expect(parseIntegrations({ ...REPORT, integrations: null })).toBeNull()
    expect(parseIntegrations(null)).toBeNull()
  })
})
