/** The operator signed in to this browser tab (ADR-010). */
export interface OperatorSession {
  readonly token: string
  readonly operatorName: string
}

export type EventKind = 'telemetry' | 'log' | 'security'

export type Severity = 'debug' | 'info' | 'notice' | 'warning' | 'error' | 'critical'

export const EVENT_KINDS: readonly EventKind[] = ['telemetry', 'log', 'security']

/** Severities from the least to the most severe. */
export const SEVERITIES: readonly Severity[] = [
  'debug',
  'info',
  'notice',
  'warning',
  'error',
  'critical',
]

/** A registered device, as listed by `GET /api/v1/devices`. */
export interface DeviceInfo {
  readonly deviceId: string
  readonly status: 'active' | 'revoked'
  readonly registeredAt: string
  readonly tokenIssuedAt: string
  readonly revokedAt: string | null
  readonly eventCount: number
  readonly lastReceivedAt: string | null
}

/** A stored event from `GET /api/v1/events`: the fields shown, plus the whole document. */
export interface EventRecord {
  readonly eventId: string
  readonly kind: EventKind
  readonly name: string
  readonly severity: Severity
  readonly occurredAt: string
  readonly receivedAt: string
  readonly deviceId: string
  readonly summary: string
  readonly document: Readonly<Record<string, unknown>>
}

export interface EventPage {
  readonly events: readonly EventRecord[]
  readonly nextCursor: string | null
}

export interface EventFilters {
  readonly deviceId?: string | undefined
  readonly kind?: EventKind | undefined
  readonly minSeverity?: Severity | undefined
}
