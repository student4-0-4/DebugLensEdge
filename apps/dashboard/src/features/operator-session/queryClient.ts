import { apiConfig, apiUrl, type ApiConfig } from '../../lib/config'
import { summarizeEvent } from './eventSummary'
import {
  ANALYSIS_STATUSES,
  EVENT_KINDS,
  HYPOTHESIS_BASES,
  OPERATOR_PERMISSIONS,
  RULE_OPERATORS,
  SEVERITIES,
  type AiLocation,
  type AiProviderInfo,
  type AnalysisDetail,
  type AnomalyAssessment,
  type AnomalyDetectorInfo,
  type AnomalyDirection,
  type AnomalyMethod,
  type AnalysisRecord,
  type AnalysisRejection,
  type AnalysisRequestPreview,
  type AnalysisStatement,
  type AnalysisStatus,
  type AuditEntryRecord,
  type AuditFilters,
  type AuditLogPage,
  type CitedEvent,
  type CitedFinding,
  type ConditionScalar,
  type CurrentOperator,
  type DeviceInfo,
  type EventFilters,
  type EventKind,
  type EventPage,
  type EventRecord,
  type EventSnapshot,
  type EvidenceRecord,
  type FindingDetail,
  type FindingFilters,
  type FindingKind,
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
  type IntegrationReport,
  type IntegrationState,
  type IntegrationStatus,
  type OperatorPermission,
  type RankedHypothesis,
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
export const INTEGRATIONS_PATH = '/api/v1/integrations'
export const FINDINGS_PATH = '/api/v1/findings'
export const INCIDENTS_PATH = '/api/v1/incidents'
export const AI_PROVIDER_PATH = '/api/v1/ai/provider'
export const ANALYSES_PATH = '/api/v1/analyses'
export const AUDIT_LOG_PATH = '/api/v1/audit-log'
export const AUDIT_PAGE_SIZE = 50
export const EVENTS_PAGE_SIZE = 50
export const FINDINGS_PAGE_SIZE = 50
export const INCIDENTS_PAGE_SIZE = 50

export type QueryResult<T> =
  | { readonly kind: 'ok'; readonly data: T }
  | { readonly kind: 'unauthorized' }
  | {
      readonly kind: 'failed'
      readonly reason: string
      /** The API answered `403`: the operator's role does not permit this (ADR-016). */
      readonly forbidden?: true
    }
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

/** The result of a POST: like {@link QueryResult}, or refused with the API's problem details. */
export type PostResult<T> =
  | QueryResult<T>
  | {
      readonly kind: 'refused'
      readonly status: number
      /** The problem's `detail`, written for people. */
      readonly detail: string | null
      /** The problem's `reason`, a code, when the API gives one. */
      readonly reason: string | null
    }

type NetworkFailure = Extract<Failure, { readonly kind: 'failed' } | { readonly kind: 'aborted' }>

/** Send a request to an operator endpoint: its response whatever the status, or why there is none. */
async function exchange(
  path: string,
  accept: string,
  options: QueryOptions,
  body?: unknown,
): Promise<Response | NetworkFailure> {
  const fetchFn = options.fetchFn ?? fetch
  const headers: Record<string, string> = {
    Accept: accept,
    Authorization: `Bearer ${options.token}`,
  }
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
  }
  try {
    return await fetchFn(apiUrl(path, options.config ?? apiConfig), {
      method: body === undefined ? 'GET' : 'POST',
      headers,
      body: body === undefined ? null : JSON.stringify(body),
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
}

/** A `403`: the operator's role does not permit the request, in the API's words. */
async function forbidden(response: Response): Promise<Failure> {
  let problem: unknown = null
  try {
    problem = await response.json()
  } catch {
    // A refusal without problem details is still a refusal.
  }
  const detail = isRecord(problem) && isNonEmptyString(problem.detail) ? problem.detail : null
  return {
    kind: 'failed',
    reason: detail ?? 'Your role does not permit this.',
    forbidden: true,
  }
}

/** GET an operator endpoint: the response if it succeeded, else why it did not. */
async function send(
  path: string,
  accept: string,
  options: QueryOptions,
): Promise<Response | Failure> {
  const response = await exchange(path, accept, options)
  if (!(response instanceof Response)) {
    return response
  }
  if (response.status === 401) {
    return { kind: 'unauthorized' }
  }
  if (response.status === 403) {
    return forbidden(response)
  }
  if (!response.ok) {
    return { kind: 'failed', reason: `The API responded with HTTP ${response.status}.` }
  }
  return response
}

/** Statuses with which the API refuses a request for a reason it explains. */
const REFUSALS: readonly number[] = [404, 409, 413, 415, 422, 429]

async function refusal(response: Response): Promise<PostResult<never>> {
  let problem: unknown = null
  try {
    problem = await response.json()
  } catch {
    // A refusal without problem details still has its status.
  }
  return {
    kind: 'refused',
    status: response.status,
    detail: isRecord(problem) && isNonEmptyString(problem.detail) ? problem.detail : null,
    reason: isRecord(problem) && isNonEmptyString(problem.reason) ? problem.reason : null,
  }
}

/**
 * POST a JSON body to an operator endpoint and validate the answer at runtime.
 *
 * Never throws. Refusals that the caller can explain (such as `409`) come back
 * with the API's problem details; a `401` is reported separately, as for
 * {@link getJson}.
 */
export async function postJson<T>(
  path: string,
  body: unknown,
  parse: Parser<T>,
  options: QueryOptions,
): Promise<PostResult<T>> {
  const response = await exchange(path, 'application/json', options, body)
  if (!(response instanceof Response)) {
    return response
  }
  if (response.status === 401) {
    return { kind: 'unauthorized' }
  }
  if (response.status === 403) {
    return forbidden(response)
  }
  if (REFUSALS.includes(response.status)) {
    return refusal(response)
  }
  if (!response.ok) {
    return { kind: 'failed', reason: `The API responded with HTTP ${response.status}.` }
  }
  let payload: unknown
  try {
    payload = await response.json()
  } catch {
    return { kind: 'failed', reason: 'The response body is not valid JSON.' }
  }
  const data = parse(payload)
  return data === null
    ? { kind: 'failed', reason: 'The response does not match the DebugLens API contract.' }
    : { kind: 'ok', data }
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

function isPermission(value: unknown): value is OperatorPermission {
  return OPERATOR_PERMISSIONS.some((permission) => permission === value)
}

/** Payload of `GET /api/v1/operators/me`: the operator, their role, and what it permits. */
export function parseOperator(value: unknown): CurrentOperator | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.name) ||
    !isNonEmptyString(value.role) ||
    !Array.isArray(value.permissions) ||
    !value.permissions.every((permission) => typeof permission === 'string')
  ) {
    return null
  }
  return {
    name: value.name,
    role: value.role,
    permissions: value.permissions.filter(isPermission),
  }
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

const INTEGRATION_STATES: readonly IntegrationState[] = [
  'connected',
  'disconnected',
  'configured',
  'not_configured',
  'disabled',
  'unsupported',
]

function isIntegrationState(value: unknown): value is IntegrationState {
  return INTEGRATION_STATES.some((state) => state === value)
}

function isOptionalCount(value: unknown): value is number | null {
  return value === null || isCount(value)
}

function parseIntegration(value: unknown): IntegrationStatus | null {
  if (!isRecord(value)) {
    return null
  }
  // An API from before next steps sends none.
  const nextStep: unknown = value.next_step ?? null
  if (
    !isNonEmptyString(value.integration) ||
    !isNonEmptyString(value.name) ||
    !isIntegrationState(value.state) ||
    !isNonEmptyString(value.summary) ||
    !isOptionalString(nextStep) ||
    !isOptionalString(value.last_activity_at) ||
    !isOptionalCount(value.requests) ||
    !isOptionalCount(value.events) ||
    !isOptionalCount(value.devices)
  ) {
    return null
  }
  return {
    integration: value.integration,
    name: value.name,
    state: value.state,
    summary: value.summary,
    nextStep,
    lastActivityAt: value.last_activity_at,
    requests: value.requests,
    events: value.events,
    devices: value.devices,
  }
}

/** Payload of `GET /api/v1/integrations`. */
export function parseIntegrations(value: unknown): IntegrationReport | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.checked_at) ||
    !isNonEmptyString(value.api_started_at) ||
    !isCount(value.window_seconds) ||
    !Array.isArray(value.integrations)
  ) {
    return null
  }
  const integrations = value.integrations.map(parseIntegration)
  if (!integrations.every((integration) => integration !== null)) {
    return null
  }
  return {
    checkedAt: value.checked_at,
    apiStartedAt: value.api_started_at,
    windowSeconds: value.window_seconds,
    integrations,
  }
}

const ANOMALY_METHODS: readonly AnomalyMethod[] = ['mad', 'ewma']
const ANOMALY_DIRECTIONS: readonly AnomalyDirection[] = ['above', 'below', 'both']
const FINDING_KINDS: readonly FindingKind[] = ['rule', 'anomaly']

function isAnomalyMethod(value: unknown): value is AnomalyMethod {
  return ANOMALY_METHODS.some((method) => method === value)
}

function isAnomalyDirection(value: unknown): value is AnomalyDirection {
  return ANOMALY_DIRECTIONS.some((direction) => direction === value)
}

function isNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isOptionalNumber(value: unknown): value is number | null {
  return value === null || isNumber(value)
}

function parseAnomalyDetector(value: unknown): AnomalyDetectorInfo | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.rule_id) ||
    !isNonEmptyString(value.title) ||
    !isOptionalString(value.description) ||
    !isSeverity(value.severity) ||
    typeof value.enabled !== 'boolean' ||
    !isNonEmptyString(value.metric) ||
    !isOptionalString(value.unit) ||
    !isOptionalString(value.name) ||
    !isOptionalString(value.component) ||
    !isAnomalyMethod(value.method) ||
    !isCount(value.baseline_samples) ||
    !isCount(value.min_samples) ||
    !isNumber(value.threshold) ||
    !isAnomalyDirection(value.direction) ||
    !isNumber(value.min_deviation) ||
    !isOptionalNumber(value.alpha) ||
    !(value.max_age_seconds === null || isCount(value.max_age_seconds)) ||
    !isCount(value.window_seconds) ||
    !isNonEmptyString(value.source) ||
    !isCount(value.readings) ||
    !isCount(value.finding_count) ||
    !isOptionalString(value.last_finding_at)
  ) {
    return null
  }
  return {
    ruleId: value.rule_id,
    title: value.title,
    description: value.description,
    severity: value.severity,
    enabled: value.enabled,
    metric: value.metric,
    unit: value.unit,
    name: value.name,
    component: value.component,
    method: value.method,
    baselineSamples: value.baseline_samples,
    minSamples: value.min_samples,
    threshold: value.threshold,
    direction: value.direction,
    minDeviation: value.min_deviation,
    alpha: value.alpha,
    maxAgeSeconds: value.max_age_seconds,
    windowSeconds: value.window_seconds,
    source: value.source,
    readings: value.readings,
    findingCount: value.finding_count,
    lastFindingAt: value.last_finding_at,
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
  // An API from before anomaly detection (ADR-019) lists no detectors.
  const detectorItems: unknown = value.anomaly_detectors ?? []
  if (!Array.isArray(detectorItems)) {
    return null
  }
  const rules = value.rules.map(parseRule)
  const hypothesisRules = value.hypothesis_rules.map(parseHypothesisRule)
  const anomalyDetectors = detectorItems.map(parseAnomalyDetector)
  if (
    !rules.every((rule) => rule !== null) ||
    !hypothesisRules.every((rule) => rule !== null) ||
    !anomalyDetectors.every((detector) => detector !== null)
  ) {
    return null
  }
  return { configured: value.rules_configured, rules, hypothesisRules, anomalyDetectors }
}

function parseFindingKind(value: unknown): FindingKind | null {
  // An API from before anomaly detection (ADR-019) has rule findings only.
  if (value === undefined) {
    return 'rule'
  }
  return FINDING_KINDS.find((kind) => kind === value) ?? null
}

function parseFinding(value: unknown): FindingRecord | null {
  const kind = isRecord(value) ? parseFindingKind(value.kind) : null
  if (
    kind === null ||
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
    kind,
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

function parseAssessment(value: unknown): AnomalyAssessment | null {
  if (
    !isRecord(value) ||
    !isAnomalyMethod(value.method) ||
    !isNumber(value.value) ||
    !isOptionalString(value.unit) ||
    !isNumber(value.center) ||
    !isNumber(value.scale) ||
    !isNumber(value.deviation) ||
    !isOptionalNumber(value.score) ||
    !isNumber(value.threshold) ||
    !isCount(value.samples) ||
    !isAnomalyDirection(value.direction) ||
    !isNumber(value.min_deviation) ||
    !isNonEmptyString(value.explanation)
  ) {
    return null
  }
  return {
    method: value.method,
    value: value.value,
    unit: value.unit,
    center: value.center,
    scale: value.scale,
    deviation: value.deviation,
    score: value.score,
    threshold: value.threshold,
    samples: value.samples,
    direction: value.direction,
    minDeviation: value.min_deviation,
    explanation: value.explanation,
  }
}

function parseEvidence(value: unknown): EvidenceRecord | null {
  const event = parseStoredEvent(value)
  if (event === null || !isRecord(value)) {
    return null
  }
  if (value.anomaly === undefined || value.anomaly === null) {
    return { ...event, anomaly: null }
  }
  const anomaly = parseAssessment(value.anomaly)
  return anomaly === null ? null : { ...event, anomaly }
}

/** Payload of `GET /api/v1/findings/{finding_id}`. */
export function parseFindingDetail(value: unknown): FindingDetail | null {
  const finding = parseFinding(value)
  if (finding === null || !isRecord(value) || !Array.isArray(value.evidence)) {
    return null
  }
  const evidence = value.evidence.map(parseEvidence)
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

/** Path of what an AI analysis of an incident would send (ADR-015). */
export function analysisRequestPath(incidentId: string): string {
  return `${incidentPath(incidentId)}/analysis-request`
}

/** Path of an incident's AI analyses; a POST requests one. */
export function incidentAnalysesPath(incidentId: string): string {
  return `${incidentPath(incidentId)}/analyses`
}

/** Path of one AI analysis, with its exact request and raw answer. */
export function analysisPath(analysisId: string): string {
  return `${ANALYSES_PATH}/${encodeURIComponent(analysisId)}`
}

function isAiLocation(value: unknown): value is AiLocation {
  return value === 'local' || value === 'remote'
}

function isOptionalLocation(value: unknown): value is AiLocation | null {
  return value === null || isAiLocation(value)
}

function isAnalysisStatus(value: unknown): value is AnalysisStatus {
  return ANALYSIS_STATUSES.some((status) => status === value)
}

function isStringRecord(value: unknown): value is Record<string, string> {
  return isRecord(value) && Object.values(value).every((item) => typeof item === 'string')
}

/** Payload of `GET /api/v1/ai/provider`. */
export function parseAiProvider(value: unknown): AiProviderInfo | null {
  if (
    !isRecord(value) ||
    typeof value.enabled !== 'boolean' ||
    !isOptionalString(value.provider) ||
    !isOptionalLocation(value.location) ||
    !isOptionalString(value.model) ||
    !isOptionalString(value.url)
  ) {
    return null
  }
  return {
    enabled: value.enabled,
    provider: value.provider,
    location: value.location,
    model: value.model,
    url: value.url,
  }
}

/** Payload of `GET /api/v1/incidents/{incident_id}/analysis-request`. */
export function parseAnalysisPreview(value: unknown): AnalysisRequestPreview | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.incident_id) ||
    !isNonEmptyString(value.incident_updated_at) ||
    !isNonEmptyString(value.provider) ||
    !isAiLocation(value.location) ||
    !isNonEmptyString(value.model) ||
    !isNonEmptyString(value.url) ||
    !isStringRecord(value.headers) ||
    !isRecord(value.body) ||
    !isRecord(value.brief) ||
    !isNonEmptyString(value.sha256) ||
    !isCount(value.bytes) ||
    !isRecord(value.counts)
  ) {
    return null
  }
  const counts = value.counts
  if (
    !isCount(counts.findings) ||
    !isCount(counts.hypotheses) ||
    !isCount(counts.events) ||
    !isCount(counts.omitted_findings) ||
    !isCount(counts.omitted_events)
  ) {
    return null
  }
  return {
    incidentId: value.incident_id,
    incidentUpdatedAt: value.incident_updated_at,
    provider: value.provider,
    location: value.location,
    model: value.model,
    url: value.url,
    headers: value.headers,
    body: value.body,
    brief: value.brief,
    sha256: value.sha256,
    bytes: value.bytes,
    counts: {
      findings: counts.findings,
      hypotheses: counts.hypotheses,
      events: counts.events,
      omittedFindings: counts.omitted_findings,
      omittedEvents: counts.omitted_events,
    },
  }
}

function parseStatement(value: unknown): AnalysisStatement | null {
  if (
    !isRecord(value) ||
    typeof value.text !== 'string' ||
    !isStringList(value.finding_ids) ||
    !isStringList(value.event_ids)
  ) {
    return null
  }
  return { text: value.text, findingIds: value.finding_ids, eventIds: value.event_ids }
}

function parseRanked(value: unknown): RankedHypothesis | null {
  if (
    !isRecord(value) ||
    !isCount(value.rank) ||
    typeof value.reason !== 'string' ||
    !isStringList(value.finding_ids) ||
    !isStringList(value.event_ids)
  ) {
    return null
  }
  const hypothesis = parseHypothesis(value.hypothesis)
  if (hypothesis === null) {
    return null
  }
  return {
    rank: value.rank,
    hypothesis,
    reason: value.reason,
    findingIds: value.finding_ids,
    eventIds: value.event_ids,
  }
}

function parseRejection(value: unknown): AnalysisRejection | null {
  if (
    !isRecord(value) ||
    (value.part !== 'summary' && value.part !== 'ranking') ||
    !isNonEmptyString(value.reason)
  ) {
    return null
  }
  return { part: value.part, reason: value.reason }
}

function parseCitedFinding(value: unknown): CitedFinding | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.finding_id) ||
    !isNonEmptyString(value.title) ||
    !isNonEmptyString(value.rule_id) ||
    !isNonEmptyString(value.device_id)
  ) {
    return null
  }
  return {
    findingId: value.finding_id,
    title: value.title,
    ruleId: value.rule_id,
    deviceId: value.device_id,
  }
}

function parseCitedEvent(value: unknown): CitedEvent | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.event_id) ||
    !isNonEmptyString(value.name) ||
    !isEventKind(value.kind) ||
    !isSeverity(value.severity) ||
    !isNonEmptyString(value.device_id) ||
    !isNonEmptyString(value.occurred_at) ||
    typeof value.stored !== 'boolean'
  ) {
    return null
  }
  return {
    eventId: value.event_id,
    name: value.name,
    kind: value.kind,
    severity: value.severity,
    deviceId: value.device_id,
    occurredAt: value.occurred_at,
    stored: value.stored,
  }
}

/** One analysis of `GET /api/v1/incidents/{incident_id}/analyses`, or the `POST` answer. */
export function parseAnalysis(value: unknown): AnalysisRecord | null {
  if (
    !isRecord(value) ||
    !isNonEmptyString(value.analysis_id) ||
    !isNonEmptyString(value.incident_id) ||
    value.ai_generated !== true ||
    !isAnalysisStatus(value.status) ||
    !isNonEmptyString(value.provider) ||
    !isOptionalLocation(value.location) ||
    !isNonEmptyString(value.model) ||
    !isOptionalString(value.answered_by) ||
    !isNonEmptyString(value.requested_by) ||
    !isNonEmptyString(value.requested_at) ||
    !isNonEmptyString(value.incident_updated_at) ||
    !isOptionalString(value.started_at) ||
    !isOptionalString(value.completed_at) ||
    !isNonEmptyString(value.request_sha256) ||
    !isCount(value.request_bytes) ||
    !Array.isArray(value.summary) ||
    !Array.isArray(value.ranking) ||
    !Array.isArray(value.rejected) ||
    !Array.isArray(value.cited_findings) ||
    !Array.isArray(value.cited_events) ||
    !isOptionalString(value.error)
  ) {
    return null
  }
  const summary = value.summary.map(parseStatement)
  const ranking = value.ranking.map(parseRanked)
  const rejected = value.rejected.map(parseRejection)
  const citedFindings = value.cited_findings.map(parseCitedFinding)
  const citedEvents = value.cited_events.map(parseCitedEvent)
  if (
    !allParsed(summary) ||
    !allParsed(ranking) ||
    !allParsed(rejected) ||
    !allParsed(citedFindings) ||
    !allParsed(citedEvents)
  ) {
    return null
  }
  return {
    analysisId: value.analysis_id,
    incidentId: value.incident_id,
    status: value.status,
    provider: value.provider,
    location: value.location,
    model: value.model,
    answeredBy: value.answered_by,
    requestedBy: value.requested_by,
    requestedAt: value.requested_at,
    incidentUpdatedAt: value.incident_updated_at,
    startedAt: value.started_at,
    completedAt: value.completed_at,
    requestSha256: value.request_sha256,
    requestBytes: value.request_bytes,
    summary,
    ranking,
    rejected,
    citedFindings,
    citedEvents,
    error: value.error,
  }
}

/** Payload of `GET /api/v1/incidents/{incident_id}/analyses`. */
export function parseAnalysisList(value: unknown): readonly AnalysisRecord[] | null {
  if (!isRecord(value) || !Array.isArray(value.analyses)) {
    return null
  }
  const analyses = value.analyses.map(parseAnalysis)
  return allParsed(analyses) ? analyses : null
}

/** Payload of `GET /api/v1/analyses/{analysis_id}`. */
export function parseAnalysisDetail(value: unknown): AnalysisDetail | null {
  const analysis = parseAnalysis(value)
  const output = isRecord(value) ? value.output : undefined
  if (analysis === null || !isRecord(value) || (output !== null && typeof output !== 'string')) {
    return null
  }
  const request = value.request
  if (!isRecord(request) || !isNonEmptyString(request.url) || !isRecord(request.body)) {
    return null
  }
  return { ...analysis, request: { url: request.url, body: request.body }, output }
}

/** `GET /api/v1/audit-log` with filters, continuing after `cursor`. */
export function auditLogPath(filters: AuditFilters, cursor: string | null = null): string {
  const params = new URLSearchParams({ limit: String(AUDIT_PAGE_SIZE) })
  if (filters.action !== undefined) {
    params.set('action', filters.action)
  }
  if (filters.outcome !== undefined) {
    params.set('outcome', filters.outcome)
  }
  if (cursor !== null) {
    params.set('cursor', cursor)
  }
  return `${AUDIT_LOG_PATH}?${params.toString()}`
}

function isDetailValue(value: unknown): value is string | number | boolean {
  return (
    typeof value === 'string' ||
    typeof value === 'boolean' ||
    (typeof value === 'number' && Number.isFinite(value))
  )
}

function parseAuditEntry(value: unknown): AuditEntryRecord | null {
  if (
    !isRecord(value) ||
    !isCount(value.sequence) ||
    !isNonEmptyString(value.occurred_at) ||
    !isRecord(value.actor) ||
    !isNonEmptyString(value.actor.kind) ||
    !isNonEmptyString(value.actor.name) ||
    !isNonEmptyString(value.action) ||
    !isNonEmptyString(value.outcome) ||
    !(value.target === null || isRecord(value.target)) ||
    !isRecord(value.details)
  ) {
    return null
  }
  let targetKind: string | null = null
  let targetId: string | null = null
  if (value.target !== null) {
    const { kind, id } = value.target
    if (!isNonEmptyString(kind) || !isOptionalString(id)) {
      return null
    }
    targetKind = kind
    targetId = id
  }
  const details: Record<string, string | number | boolean> = {}
  for (const [key, item] of Object.entries(value.details)) {
    if (!isDetailValue(item)) {
      return null
    }
    details[key] = item
  }
  return {
    sequence: value.sequence,
    occurredAt: value.occurred_at,
    actorKind: value.actor.kind,
    actorName: value.actor.name,
    action: value.action,
    outcome: value.outcome,
    targetKind,
    targetId,
    details,
  }
}

/** Payload of `GET /api/v1/audit-log`. */
export function parseAuditLogPage(value: unknown): AuditLogPage | null {
  if (!isRecord(value) || !Array.isArray(value.entries) || !isOptionalString(value.next_cursor)) {
    return null
  }
  const entries = value.entries.map(parseAuditEntry)
  return allParsed(entries) ? { entries, nextCursor: value.next_cursor } : null
}
