/** One item of `GET /api/v1/events`, with event fields replaced by `overrides`. */
export function storedEvent(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    received_at: '2026-11-25T12:00:01Z',
    event: {
      schema_version: '1.0',
      event_id: '0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11',
      kind: 'telemetry',
      name: 'sensor.temperature',
      occurred_at: '2026-11-25T12:00:00Z',
      severity: 'info',
      source: { device_id: 'node-1' },
      payload: { metric: 'temperature', value: 21.5, unit: 'Cel' },
      ...overrides,
    },
  }
}
