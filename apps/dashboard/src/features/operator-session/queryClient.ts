import { apiConfig, apiUrl, type ApiConfig } from '../../lib/config'
import { summarizeEvent } from './eventSummary'
import {
  EVENT_KINDS,
  SEVERITIES,
  type DeviceInfo,
  type EventFilters,
  type EventKind,
  type EventPage,
  type EventRecord,
  type Severity,
} from './types'

export const OPERATOR_PATH = '/api/v1/operators/me'
export const DEVICES_PATH = '/api/v1/devices'
export const EVENTS_PATH = '/api/v1/events'
export const EVENTS_PAGE_SIZE = 50

export type QueryResult<T> =
  | { readonly kind: 'ok'; readonly data: T }
  | { readonly kind: 'unauthorized' }
  | { readonly kind: 'failed'; readonly reason: string }
  | { readonly kind: 'aborted' }

export interface QueryOptions {
  /** The operator token, sent as a bearer header. */
  readonly token: string
  readonly fetchFn?: typeof fetch | undefined
  readonly config?: ApiConfig | undefined
  readonly signal?: AbortSignal | undefined
}

type Parser<T> = (value: unknown) => T | null

/**
 * GET an operator endpoint and validate the payload at runtime.
 *
 * Never throws: network failures, HTTP errors, and malformed payloads are
 * results. A `401` is reported separately so that callers can sign out.
 */
export async function getJson<T>(
  path: string,
  parse: Parser<T>,
  options: QueryOptions,
): Promise<QueryResult<T>> {
  const fetchFn = options.fetchFn ?? fetch
  let response: Response
  try {
    response = await fetchFn(apiUrl(path, options.config ?? apiConfig), {
      method: 'GET',
      headers: { Accept: 'application/json', Authorization: `Bearer ${options.token}` },
      cache: 'no-store',
      credentials: 'omit',
      signal: options.signal ?? null,
    })
  } catch {
    if (options.signal?.aborted) {
      return { kind: 'aborted' }
    }
    return {
      kind: 'failed',
      reason: 'The API could not be reached (network error or blocked by CORS).',
    }
  }
  if (response.status === 401) {
    return { kind: 'unauthorized' }
  }
  if (!response.ok) {
    return { kind: 'failed', reason: `The API responded with HTTP ${response.status}.` }
  }
  let payload: unknown
  try {
    payload = await response.json()
  } catch {
    if (options.signal?.aborted) {
      return { kind: 'aborted' }
    }
    return { kind: 'failed', reason: 'The response body is not valid JSON.' }
  }
  const data = parse(payload)
  if (data === null) {
    return { kind: 'failed', reason: 'The response does not match the DebugLens API contract.' }
  }
  return { kind: 'ok', data }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0
}

function isOptionalString(value: unknown): value is string | null {
  return value === null || isNonEmptyString(value)
}

function isEventKind(value: unknown): value is EventKind {
  return EVENT_KINDS.some((kind) => kind === value)
}

function isSeverity(value: unknown): value is Severity {
  return SEVERITIES.some((severity) => severity === value)
}

/** Payload of `GET /api/v1/operators/me`. */
export function parseOperator(value: unknown): { readonly name: string } | null {
  return isRecord(value) && isNonEmptyString(value.name) ? { name: value.name } : null
}

function parseDevice(value: unknown): DeviceInfo | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.device_id) ||
    (value.status !== 'active' && value.status !== 'revoked') ||
    !isNonEmptyString(value.registered_at) ||
    !isNonEmptyString(value.token_issued_at) ||
    !isOptionalString(value.revoked_at) ||
    typeof value.event_count !== 'number' ||
    !isOptionalString(value.last_received_at)
  ) {
    return null
  }
  return {
    deviceId: value.device_id,
    status: value.status,
    registeredAt: value.registered_at,
    tokenIssuedAt: value.token_issued_at,
    revokedAt: value.revoked_at,
    eventCount: value.event_count,
    lastReceivedAt: value.last_received_at,
  }
}

/** Payload of `GET /api/v1/devices`. */
export function parseDevices(value: unknown): readonly DeviceInfo[] | null {
  if (!isRecord(value) || !Array.isArray(value.devices)) {
    return null
  }
  const devices = value.devices.map(parseDevice)
  return devices.every((device) => device !== null) ? devices : null
}

function parseStoredEvent(value: unknown): EventRecord | null {
  if (!isRecord(value) || !isNonEmptyString(value.received_at) || !isRecord(value.event)) {
    return null
  }
  const event = value.event
  const source = event.source
  if (
    !isNonEmptyString(event.event_id) ||
    !isEventKind(event.kind) ||
    !isNonEmptyString(event.name) ||
    !isSeverity(event.severity) ||
    !isNonEmptyString(event.occurred_at) ||
    !isRecord(source) ||
    !isNonEmptyString(source.device_id) ||
    !isRecord(event.payload)
  ) {
    return null
  }
  return {
    eventId: event.event_id,
    kind: event.kind,
    name: event.name,
    severity: event.severity,
    occurredAt: event.occurred_at,
    receivedAt: value.received_at,
    deviceId: source.device_id,
    summary: summarizeEvent(event.kind, event.payload),
    document: event,
  }
}

/** Payload of `GET /api/v1/events`. */
export function parseEventPage(value: unknown): EventPage | null {
  if (!isRecord(value) || !Array.isArray(value.events) || !isOptionalString(value.next_cursor)) {
    return null
  }
  const events = value.events.map(parseStoredEvent)
  if (!events.every((event) => event !== null)) {
    return null
  }
  return { events, nextCursor: value.next_cursor }
}

/** Path and query of one page of events. */
export function eventsPath(
  filters: EventFilters,
  cursor: string | null = null,
  limit: number = EVENTS_PAGE_SIZE,
): string {
  const query = new URLSearchParams()
  if (filters.deviceId) {
    query.set('device_id', filters.deviceId)
  }
  if (filters.kind) {
    query.set('kind', filters.kind)
  }
  if (filters.minSeverity) {
    query.set('min_severity', filters.minSeverity)
  }
  query.set('limit', String(limit))
  if (cursor !== null) {
    query.set('cursor', cursor)
  }
  return `${EVENTS_PATH}?${query.toString()}`
}
