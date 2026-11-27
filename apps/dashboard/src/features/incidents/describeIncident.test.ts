import { describe, expect, it } from 'vitest'

import type { IncidentRecord } from '../operator-session/types'
import { countOf, deviceList, incidentDevices, incidentHeadline } from './describeIncident'

function incident(overrides: Partial<IncidentRecord> = {}): IncidentRecord {
  return {
    incidentId: '0194a1b2-0000-7000-8000-000000000001',
    severity: 'error',
    firstSeenAt: '2026-11-26T12:00:00Z',
    lastSeenAt: '2026-11-26T12:10:00Z',
    findingCount: 2,
    deviceIds: ['gateway-01'],
    deviceCount: 1,
    titles: ['Device overheating', 'Burst of application errors'],
    hypothesisCount: 1,
    createdAt: '2026-11-26T12:10:01Z',
    updatedAt: '2026-11-26T12:10:01Z',
    ...overrides,
  }
}

describe('incidentHeadline', () => {
  it('names the titles of the findings', () => {
    expect(incidentHeadline(incident())).toBe('Device overheating and Burst of application errors')
  })

  it('counts findings beyond the distinct titles', () => {
    expect(incidentHeadline(incident({ findingCount: 7 }))).toBe(
      'Device overheating and Burst of application errors, 7 findings in all',
    )
  })

  it('falls back to a plain name without titles', () => {
    expect(incidentHeadline(incident({ titles: [], findingCount: 0 }))).toBe('Incident')
  })
})

describe('devices of an incident', () => {
  it('lists the devices and says how many more there are', () => {
    const many = incident({ deviceIds: ['a', 'b'], deviceCount: 5 })

    expect(deviceList(many)).toBe('a, b, and 3 more')
    expect(incidentDevices(many)).toBe('Devices a, b, and 3 more')
    expect(incidentDevices(incident())).toBe('Device gateway-01')
  })
})

describe('countOf', () => {
  it('uses the singular for one and the plural otherwise', () => {
    expect(countOf(1, 'finding')).toBe('one finding')
    expect(countOf(0, 'finding')).toBe('0 findings')
    expect(countOf(3, 'hypothesis', 'hypotheses')).toBe('3 hypotheses')
  })
})
