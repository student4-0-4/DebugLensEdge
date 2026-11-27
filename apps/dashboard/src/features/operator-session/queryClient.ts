import { apiConfig, apiUrl, type ApiConfig } from '../../lib/config'
import { summarizeEvent } from './eventSummary'
import {
  EVENT_KINDS,
  HYPOTHESIS_BASES,
  RULE_OPERATORS,
  SEVERITIES,
  type ConditionScalar,
  type DeviceInfo,
  type EventFilters,
  type EventKind,
  type EventPage,
  type EventRecord,
  type EventSnapshot,
  type FindingDetail,
  type FindingFilters,
  type FindingPage,
  type FindingRecord,
  type HypothesisBasis,
  type HypothesisRecord,
  type HypothesisRelation,
  type HypothesisRuleInfo,
  type IncidentDetail,
  type IncidentFilters,
  type IncidentPage,
  type IncidentRecord,
  type RuleCondition,
  type RuleInfo,
  type RuleList,
  type RuleOperator,
  type Severity,
  type TraceEventRecord,
} from './types'

export const OPERATOR_PATH = '/api/v1/operators/me'
export const DEVICES_PATH = '/api/v1/devices'
export const EVENTS_PATH = '/api/v1/events'
export const RULES_PATH = '/api/v1/rules'
export const FINDINGS_PATH = '/api/v1/findings'
export const INCIDENTS_PATH = '/api/v1/incidents'
export const EVENTS_PAGE_SIZE = 50
export const FINDINGS_PAGE_SIZE = 50
export const INCIDENTS_PAGE_SIZE = 50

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

type Failure = Exclude<QueryResult<never>, { readonly kind: 'ok' }>

/** GET an operator endpoint: the response if it succeeded, else why it did not. */
async function send(
  path: string,
  accept: string,
  options: QueryOptions,
): Promise<Response | Failure> {
  const fetchFn = options.fetchFn ?? fetch
  let response: Response
  try {
    response = await fetchFn(apiUrl(path, options.config ?? apiConfig), {
      method: 'GET',
      headers: { Accept: accept, Authorization: `Bearer ${options.token}` },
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
  return response
}

/**
 * GET an operator endpoint that answers with a file, such as an Incident Capsule.
 *
 * Never throws, like {@link getJson}.
 */
export async function getBlob(path: string, options: QueryOptions): Promise<QueryResult<Blob>> {
  const response = await send(path, '*/*', options)
  if (!(response instanceof Response)) {
    return response
  }
  try {
    return { kind: 'ok', data: await response.blob() }
  } catch {
    if (options.signal?.aborted) {
      return { kind: 'aborted' }
    }
    return { kind: 'failed', reason: 'The download was interrupted.' }
  }
}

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
  const response = await send(path, 'application/json', options)
  if (!(response instanceof Response)) {
    return response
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

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0
}

function isScalar(value: unknown): value is ConditionScalar {
  return (
    typeof value === 'string' ||
    typeof value === 'boolean' ||
    (typeof value === 'number' && Number.isFinite(value))
  )
}

function isRuleOperator(value: unknown): value is RuleOperator {
  return RULE_OPERATORS.some((operator) => operator === value)
}

function parseCondition(value: unknown): RuleCondition | null {
  if (!isRecord(value) || !isNonEmptyString(value.field) || !isRuleOperator(value.operator)) {
    return null
  }
  const operand: unknown = value.value
  if (isScalar(operand)) {
    return { field: value.field, operator: value.operator, value: operand }
  }
  if (Array.isArray(operand) && operand.every(isScalar)) {
    return { field: value.field, operator: value.operator, value: operand }
  }
  return null
}

function parseRule(value: unknown): RuleInfo | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.rule_id) ||
    !isNonEmptyString(value.title) ||
    !isOptionalString(value.description) ||
    !isSeverity(value.severity) ||
    typeof value.enabled !== 'boolean' ||
    !isCount(value.threshold) ||
    !isCount(value.window_seconds) ||
    !isNonEmptyString(value.source) ||
    !Array.isArray(value.conditions) ||
    !isCount(value.finding_count) ||
    !isOptionalString(value.last_finding_at)
  ) {
    return null
  }
  const conditions = value.conditions.map(parseCondition)
  if (!conditions.every((condition) => condition !== null)) {
    return null
  }
  return {
    ruleId: value.rule_id,
    title: value.title,
    description: value.description,
    severity: value.severity,
    enabled: value.enabled,
    threshold: value.threshold,
    windowSeconds: value.window_seconds,
    source: value.source,
    conditions,
    findingCount: value.finding_count,
    lastFindingAt: value.last_finding_at,
  }
}

function parseHypothesisRule(value: unknown): HypothesisRuleInfo | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.rule_id) ||
    !isNonEmptyString(value.title) ||
    !isOptionalString(value.description) ||
    !isNonEmptyString(value.cause_rule_id) ||
    !isNonEmptyString(value.effect_rule_id) ||
    !isCount(value.max_delay_seconds) ||
    typeof value.same_device !== 'boolean' ||
    !isNonEmptyString(value.source)
  ) {
    return null
  }
  return {
    ruleId: value.rule_id,
    title: value.title,
    description: value.description,
    causeRuleId: value.cause_rule_id,
    effectRuleId: value.effect_rule_id,
    maxDelaySeconds: value.max_delay_seconds,
    sameDevice: value.same_device,
    source: value.source,
  }
}

/** Payload of `GET /api/v1/rules`. */
export function parseRules(value: unknown): RuleList | null {
  if (!isRecord(value) || typeof value.rules_configured !== 'boolean') {
    return null
  }
  if (!Array.isArray(value.rules) || !Array.isArray(value.hypothesis_rules)) {
    return null
  }
  const rules = value.rules.map(parseRule)
  const hypothesisRules = value.hypothesis_rules.map(parseHypothesisRule)
  if (!rules.every((rule) => rule !== null) || !hypothesisRules.every((rule) => rule !== null)) {
    return null
  }
  return { configured: value.rules_configured, rules, hypothesisRules }
}

function parseFinding(value: unknown): FindingRecord | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.finding_id) ||
    !isNonEmptyString(value.rule_id) ||
    !isNonEmptyString(value.title) ||
    !isSeverity(value.severity) ||
    !isNonEmptyString(value.device_id) ||
    !isNonEmptyString(value.first_seen_at) ||
    !isNonEmptyString(value.last_seen_at) ||
    !isCount(value.event_count) ||
    !isNonEmptyString(value.created_at) ||
    !isNonEmptyString(value.updated_at)
  ) {
    return null
  }
  return {
    findingId: value.finding_id,
    ruleId: value.rule_id,
    title: value.title,
    severity: value.severity,
    deviceId: value.device_id,
    firstSeenAt: value.first_seen_at,
    lastSeenAt: value.last_seen_at,
    eventCount: value.event_count,
    createdAt: value.created_at,
    updatedAt: value.updated_at,
  }
}

/** Payload of `GET /api/v1/findings`. */
export function parseFindingPage(value: unknown): FindingPage | null {
  if (!isRecord(value) || !Array.isArray(value.findings) || !isOptionalString(value.next_cursor)) {
    return null
  }
  const findings = value.findings.map(parseFinding)
  return findings.every((finding) => finding !== null)
    ? { findings, nextCursor: value.next_cursor }
    : null
}

/** Payload of `GET /api/v1/findings/{finding_id}`. */
export function parseFindingDetail(value: unknown): FindingDetail | null {
  const finding = parseFinding(value)
  if (finding === null || !isRecord(value) || !Array.isArray(value.evidence)) {
    return null
  }
  const evidence = value.evidence.map(parseStoredEvent)
  return evidence.every((event) => event !== null) ? { ...finding, evidence } : null
}

/** Path and query of one page of findings. */
export function findingsPath(
  filters: FindingFilters,
  cursor: string | null = null,
  limit: number = FINDINGS_PAGE_SIZE,
): string {
  const query = new URLSearchParams()
  if (filters.ruleId) {
    query.set('rule_id', filters.ruleId)
  }
  if (filters.deviceId) {
    query.set('device_id', filters.deviceId)
  }
  if (filters.minSeverity) {
    query.set('min_severity', filters.minSeverity)
  }
  query.set('limit', String(limit))
  if (cursor !== null) {
    query.set('cursor', cursor)
  }
  return `${FINDINGS_PATH}?${query.toString()}`
}

/** Path of one finding. */
export function findingPath(findingId: string): string {
  return `${FINDINGS_PATH}/${encodeURIComponent(findingId)}`
}

function isStringList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every(isNonEmptyString)
}

function isHypothesisBasis(value: unknown): value is HypothesisBasis {
  return HYPOTHESIS_BASES.some((basis) => basis === value)
}

function parseIncident(value: unknown): IncidentRecord | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.incident_id) ||
    !isSeverity(value.severity) ||
    !isNonEmptyString(value.first_seen_at) ||
    !isNonEmptyString(value.last_seen_at) ||
    !isCount(value.finding_count) ||
    !isStringList(value.device_ids) ||
    !isCount(value.device_count) ||
    !isStringList(value.titles) ||
    !isCount(value.hypothesis_count) ||
    !isNonEmptyString(value.created_at) ||
    !isNonEmptyString(value.updated_at)
  ) {
    return null
  }
  return {
    incidentId: value.incident_id,
    severity: value.severity,
    firstSeenAt: value.first_seen_at,
    lastSeenAt: value.last_seen_at,
    findingCount: value.finding_count,
    deviceIds: value.device_ids,
    deviceCount: value.device_count,
    titles: value.titles,
    hypothesisCount: value.hypothesis_count,
    createdAt: value.created_at,
    updatedAt: value.updated_at,
  }
}

/** Payload of `GET /api/v1/incidents`. */
export function parseIncidentPage(value: unknown): IncidentPage | null {
  if (!isRecord(value) || !Array.isArray(value.incidents) || !isOptionalString(value.next_cursor)) {
    return null
  }
  const incidents = value.incidents.map(parseIncident)
  return incidents.every((incident) => incident !== null)
    ? { incidents, nextCursor: value.next_cursor }
    : null
}

function parseSnapshot(value: unknown): EventSnapshot | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.event_id) ||
    !isNonEmptyString(value.device_id) ||
    !isEventKind(value.kind) ||
    !isNonEmptyString(value.name) ||
    !isSeverity(value.severity) ||
    !isNonEmptyString(value.occurred_at)
  ) {
    return null
  }
  return {
    eventId: value.event_id,
    deviceId: value.device_id,
    kind: value.kind,
    name: value.name,
    severity: value.severity,
    occurredAt: value.occurred_at,
  }
}

function parseRelation(value: unknown): HypothesisRelation | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.rule_id) ||
    !isNonEmptyString(value.title) ||
    !isOptionalString(value.description)
  ) {
    return null
  }
  return { ruleId: value.rule_id, title: value.title, description: value.description }
}

function parseHypothesis(value: unknown): HypothesisRecord | null {
  if (
    !isRecord(value) ||
    !isCount(value.rank) ||
    !isHypothesisBasis(value.basis) ||
    !isOptionalString(value.trace_id) ||
    !isOptionalString(value.cause_finding_id) ||
    !isStringList(value.effect_finding_ids) ||
    !isStringList(value.evidence_event_ids)
  ) {
    return null
  }
  const relation = value.relation === null ? null : parseRelation(value.relation)
  const causeEvent = value.cause_event === null ? null : parseSnapshot(value.cause_event)
  if (
    (value.relation !== null && relation === null) ||
    (value.cause_event !== null && causeEvent === null)
  ) {
    return null
  }
  return {
    rank: value.rank,
    basis: value.basis,
    relation,
    traceId: value.trace_id,
    causeFindingId: value.cause_finding_id,
    causeEvent,
    effectFindingIds: value.effect_finding_ids,
    evidenceEventIds: value.evidence_event_ids,
  }
}

function parseTraceEvent(value: unknown): TraceEventRecord | null {
  const event = parseStoredEvent(value)
  if (event === null || !isRecord(value) || !Array.isArray(value.finding_ids)) {
    return null
  }
  const findingIds: unknown[] = value.finding_ids
  return findingIds.every(isNonEmptyString) ? { ...event, findingIds } : null
}

function allParsed<T>(items: readonly (T | null)[]): items is readonly T[] {
  return items.every((item) => item !== null)
}

/** Payload of `GET /api/v1/incidents/{incident_id}`. */
export function parseIncidentDetail(value: unknown): IncidentDetail | null {
  const incident = parseIncident(value)
  if (
    incident === null ||
    !isRecord(value) ||
    !Array.isArray(value.findings) ||
    !Array.isArray(value.hypotheses) ||
    !Array.isArray(value.cited_events) ||
    !isStringList(value.trace_ids) ||
    !Array.isArray(value.trace_events)
  ) {
    return null
  }
  const findings = value.findings.map(parseFinding)
  const hypotheses = value.hypotheses.map(parseHypothesis)
  const citedEvents = value.cited_events.map(parseStoredEvent)
  const traceEvents = value.trace_events.map(parseTraceEvent)
  if (
    !allParsed(findings) ||
    !allParsed(hypotheses) ||
    !allParsed(citedEvents) ||
    !allParsed(traceEvents)
  ) {
    return null
  }
  return {
    ...incident,
    findings,
    hypotheses,
    citedEvents,
    traceIds: value.trace_ids,
    traceEvents,
  }
}

/** Path and query of one page of incidents. */
export function incidentsPath(
  filters: IncidentFilters,
  cursor: string | null = null,
  limit: number = INCIDENTS_PAGE_SIZE,
): string {
  const query = new URLSearchParams()
  if (filters.deviceId) {
    query.set('device_id', filters.deviceId)
  }
  if (filters.minSeverity) {
    query.set('min_severity', filters.minSeverity)
  }
  query.set('limit', String(limit))
  if (cursor !== null) {
    query.set('cursor', cursor)
  }
  return `${INCIDENTS_PATH}?${query.toString()}`
}

/** Path of one incident. */
export function incidentPath(incidentId: string): string {
  return `${INCIDENTS_PATH}/${encodeURIComponent(incidentId)}`
}

/** Path of an incident's Incident Capsule (a ZIP file, ADR-014). */
export function incidentCapsulePath(incidentId: string): string {
  return `${incidentPath(incidentId)}/capsule`
}

/** The file name of an incident's capsule, as the API names it. */
export function capsuleFileName(incidentId: string): string {
  return `debuglens-capsule-${incidentId}.zip`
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
