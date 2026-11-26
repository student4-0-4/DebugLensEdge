import { describe, expect, it } from 'vitest'

import { describeCondition, describeField, describeTrigger, formatDuration } from './describeRule'

describe('describeField', () => {
  it.each([
    ['kind', 'kind'],
    ['name', 'event name'],
    ['device_id', 'device'],
    ['exception_type', 'exception type'],
    ['attributes.wifi.rssi', 'attribute wifi.rssi'],
    ['future_field', 'future_field'],
  ])('names %s as %s', (field, label) => {
    expect(describeField(field)).toBe(label)
  })
})

describe('describeCondition', () => {
  it.each([
    [{ field: 'kind', operator: 'equals', value: 'security' }, 'kind is "security"'],
    [
      { field: 'action', operator: 'one_of', value: ['login', 'sudo'] },
      'action is one of "login", "sudo"',
    ],
    [{ field: 'outcome', operator: 'none_of', value: ['success'] }, 'outcome is none of "success"'],
    [{ field: 'severity', operator: 'at_least', value: 'error' }, 'severity is at least "error"'],
    [{ field: 'value', operator: 'above', value: 85 }, 'value is above 85'],
    [{ field: 'value', operator: 'at_most', value: -80.5 }, 'value is at most -80.5'],
    [{ field: 'message', operator: 'contains', value: 'fault' }, 'message contains "fault"'],
    [{ field: 'name', operator: 'starts_with', value: 'app.' }, 'event name starts with "app."'],
    [
      { field: 'attributes.on_battery', operator: 'equals', value: true },
      'attribute on_battery is true',
    ],
  ] as const)('describes %o', (condition, text) => {
    expect(describeCondition(condition)).toBe(text)
  })
})

describe('formatDuration', () => {
  it.each([
    [1, '1 second'],
    [45, '45 seconds'],
    [60, '1 minute'],
    [300, '5 minutes'],
    [90, '90 seconds'],
    [3600, '1 hour'],
    [7200, '2 hours'],
    [86_400, '1 day'],
  ])('formats %d seconds as %s', (seconds, text) => {
    expect(formatDuration(seconds)).toBe(text)
  })
})

describe('describeTrigger', () => {
  it('describes a threshold', () => {
    expect(describeTrigger({ threshold: 5, windowSeconds: 300 })).toBe(
      'At least 5 matching events from one device within 5 minutes.',
    )
  })

  it('describes grouping when every match counts', () => {
    expect(describeTrigger({ threshold: 1, windowSeconds: 3600 })).toBe(
      'Every matching event. Matches at most 1 hour apart are grouped into one finding.',
    )
  })
})
