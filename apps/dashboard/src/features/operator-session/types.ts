/** What an operator may do over HTTP, depending on their role (ADR-016). */
export type OperatorPermission =
  'read_data' | 'export_capsules' | 'request_ai_analyses' | 'read_audit_log'

export const OPERATOR_PERMISSIONS: readonly OperatorPermission[] = [
  'read_data',
  'export_capsules',
  'request_ai_analyses',
  'read_audit_log',
]

/** The signed-in operator, as `GET /api/v1/operators/me` describes them. */
export interface CurrentOperator {
  readonly name: string
  /** `viewer`, `responder`, or `admin`; shown as given, so that newer roles still read. */
  readonly role: string
  /** What the role permits; permissions this dashboard does not know are left out. */
  readonly permissions: readonly OperatorPermission[]
}

/** The operator signed in to this browser tab (ADR-010), and their role when they signed in. */
export interface OperatorSession {
  readonly token: string
  readonly operatorName: string
  readonly role: string
  readonly permissions: readonly OperatorPermission[]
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

/** How a rule condition compares an event's value (rule format version 1, ADR-012). */
export type RuleOperator =
  | 'equals'
  | 'one_of'
  | 'none_of'
  | 'contains'
  | 'starts_with'
  | 'above'
  | 'at_least'
  | 'below'
  | 'at_most'

export const RULE_OPERATORS: readonly RuleOperator[] = [
  'equals',
  'one_of',
  'none_of',
  'contains',
  'starts_with',
  'above',
  'at_least',
  'below',
  'at_most',
]

export type ConditionScalar = string | number | boolean

export interface RuleCondition {
  /** An event field, or `attributes.<name>`. */
  readonly field: string
  readonly operator: RuleOperator
  readonly value: ConditionScalar | readonly ConditionScalar[]
}

/** A detection rule, as listed by `GET /api/v1/rules`. */
export interface RuleInfo {
  readonly ruleId: string
  readonly title: string
  readonly description: string | null
  readonly severity: Severity
  readonly enabled: boolean
  readonly threshold: number
  readonly windowSeconds: number
  readonly source: string
  readonly conditions: readonly RuleCondition[]
  readonly findingCount: number
  readonly lastFindingAt: string | null
}

/** A declared relation between two rules (ADR-013), as listed by `GET /api/v1/rules`. */
export interface HypothesisRuleInfo {
  readonly ruleId: string
  readonly title: string
  readonly description: string | null
  readonly causeRuleId: string
  readonly effectRuleId: string
  readonly maxDelaySeconds: number
  readonly sameDevice: boolean
  readonly source: string
}

/** How an anomaly detector compares a reading with its baseline (ADR-019). */
export type AnomalyMethod = 'mad' | 'ewma'

/** Which deviations an anomaly detector watches. */
export type AnomalyDirection = 'above' | 'below' | 'both'

/** A statistical anomaly detector (ADR-019), as listed by `GET /api/v1/rules`. */
export interface AnomalyDetectorInfo {
  readonly ruleId: string
  readonly title: string
  readonly description: string | null
  readonly severity: Severity
  readonly enabled: boolean
  readonly metric: string
  readonly unit: string | null
  readonly name: string | null
  readonly component: string | null
  readonly method: AnomalyMethod
  readonly baselineSamples: number
  readonly minSamples: number
  readonly threshold: number
  readonly direction: AnomalyDirection
  readonly minDeviation: number
  readonly alpha: number | null
  readonly maxAgeSeconds: number | null
  readonly windowSeconds: number
  readonly source: string
  /** Readings recorded for its baselines that are still stored. */
  readonly readings: number
  readonly findingCount: number
  readonly lastFindingAt: string | null
}

export interface RuleList {
  /** Whether the API host has a rules directory configured. */
  readonly configured: boolean
  readonly rules: readonly RuleInfo[]
  readonly hypothesisRules: readonly HypothesisRuleInfo[]
  readonly anomalyDetectors: readonly AnomalyDetectorInfo[]
}

/** An integration's state, from what the API observed (`GET /api/v1/integrations`). */
export type IntegrationState =
  'connected' | 'disconnected' | 'configured' | 'not_configured' | 'disabled' | 'unsupported'

/** One integration and why it is in its state. */
export interface IntegrationStatus {
  readonly integration: string
  readonly name: string
  readonly state: IntegrationState
  readonly summary: string
  /** What to do next, in one sentence; `null` when connected (or from an older API). */
  readonly nextStep: string | null
  readonly lastActivityAt: string | null
  /** For ingestion channels: accepted requests since the API started. */
  readonly requests: number | null
  readonly events: number | null
  readonly devices: number | null
}

/** Payload of `GET /api/v1/integrations`. */
export interface IntegrationReport {
  readonly checkedAt: string
  readonly apiStartedAt: string
  readonly windowSeconds: number
  readonly integrations: readonly IntegrationStatus[]
}

/** What produced a finding: a detection rule, or an anomaly detector (ADR-019). */
export type FindingKind = 'rule' | 'anomaly'

/** What a rule or anomaly detector detected on one device, from `GET /api/v1/findings`. */
export interface FindingRecord {
  readonly findingId: string
  readonly kind: FindingKind
  readonly ruleId: string
  readonly title: string
  readonly severity: Severity
  readonly deviceId: string
  readonly firstSeenAt: string
  readonly lastSeenAt: string
  readonly eventCount: number
  readonly createdAt: string
  readonly updatedAt: string
}

export interface FindingPage {
  readonly findings: readonly FindingRecord[]
  readonly nextCursor: string | null
}

/** How an anomalous reading compared with its device's baseline (ADR-019). */
export interface AnomalyAssessment {
  readonly method: AnomalyMethod
  readonly value: number
  readonly unit: string | null
  /** The baseline's median (`mad`) or weighted mean (`ewma`). */
  readonly center: number
  /** The baseline's spread, an estimate of its standard deviation. */
  readonly scale: number
  readonly deviation: number
  /** The deviation in units of the scale; null for a constant baseline. Never a probability. */
  readonly score: number | null
  readonly threshold: number
  readonly samples: number
  readonly direction: AnomalyDirection
  readonly minDeviation: number
  /** The verdict in words, as the API states it. */
  readonly explanation: string
}

/** An evidence event of a finding; for anomaly findings, with its assessment. */
export interface EvidenceRecord extends EventRecord {
  readonly anomaly: AnomalyAssessment | null
}

/** A finding with its evidence, from `GET /api/v1/findings/{finding_id}`. */
export interface FindingDetail extends FindingRecord {
  readonly evidence: readonly EvidenceRecord[]
}

export interface FindingFilters {
  readonly ruleId?: string | undefined
  readonly deviceId?: string | undefined
  readonly minSeverity?: Severity | undefined
}

/** A group of related findings (ADR-013), from `GET /api/v1/incidents`. */
export interface IncidentRecord {
  readonly incidentId: string
  readonly severity: Severity
  readonly firstSeenAt: string
  readonly lastSeenAt: string
  readonly findingCount: number
  /** Devices of its findings, by id (at most 10). */
  readonly deviceIds: readonly string[]
  readonly deviceCount: number
  /** Distinct titles of its findings, earliest first (at most 5). */
  readonly titles: readonly string[]
  readonly hypothesisCount: number
  readonly createdAt: string
  readonly updatedAt: string
}

export interface IncidentPage {
  readonly incidents: readonly IncidentRecord[]
  readonly nextCursor: string | null
}

export interface IncidentFilters {
  readonly deviceId?: string | undefined
  readonly minSeverity?: Severity | undefined
}

/** What a hypothesis rests on, from the strongest to the weakest. */
export type HypothesisBasis = 'declared' | 'trace' | 'time'

export const HYPOTHESIS_BASES: readonly HypothesisBasis[] = ['declared', 'trace', 'time']

/** The essentials of an event, as recorded with a hypothesis. */
export interface EventSnapshot {
  readonly eventId: string
  readonly deviceId: string
  readonly kind: EventKind
  readonly name: string
  readonly severity: Severity
  readonly occurredAt: string
}

/** The hypothesis rule behind a declared hypothesis, as it was when proposed. */
export interface HypothesisRelation {
  readonly ruleId: string
  readonly title: string
  readonly description: string | null
}

/** A suspected cause of some of an incident's findings. */
export interface HypothesisRecord {
  readonly rank: number
  readonly basis: HypothesisBasis
  readonly relation: HypothesisRelation | null
  readonly traceId: string | null
  readonly causeFindingId: string | null
  readonly causeEvent: EventSnapshot | null
  readonly effectFindingIds: readonly string[]
  readonly evidenceEventIds: readonly string[]
}

/** A stored event of an incident's traces, with the incident's findings it is evidence of. */
export interface TraceEventRecord extends EventRecord {
  readonly findingIds: readonly string[]
}

/** An incident with its findings, hypotheses, and evidence, from `GET /api/v1/incidents/{id}`. */
export interface IncidentDetail extends IncidentRecord {
  readonly findings: readonly FindingRecord[]
  readonly hypotheses: readonly HypothesisRecord[]
  readonly citedEvents: readonly EventRecord[]
  readonly traceIds: readonly string[]
  readonly traceEvents: readonly TraceEventRecord[]
}

/** Where an AI provider's model runs (ADR-015): `remote` means the brief leaves the installation. */
export type AiLocation = 'local' | 'remote'

/** Whether AI analysis is on, from `GET /api/v1/ai/provider`. */
export interface AiProviderInfo {
  readonly enabled: boolean
  readonly provider: string | null
  readonly location: AiLocation | null
  readonly model: string | null
  readonly url: string | null
}

/** What a brief holds and leaves out. */
export interface BriefCounts {
  readonly findings: number
  readonly hypotheses: number
  readonly events: number
  readonly omittedFindings: number
  readonly omittedEvents: number
}

/** Exactly what a provider would receive, from `GET /api/v1/incidents/{id}/analysis-request`. */
export interface AnalysisRequestPreview {
  readonly incidentId: string
  readonly incidentUpdatedAt: string
  readonly provider: string
  readonly location: AiLocation
  readonly model: string
  readonly url: string
  readonly headers: Readonly<Record<string, string>>
  readonly body: Readonly<Record<string, unknown>>
  readonly brief: Readonly<Record<string, unknown>>
  readonly sha256: string
  readonly bytes: number
  readonly counts: BriefCounts
}

export type AnalysisStatus = 'pending' | 'running' | 'completed' | 'failed'

export const ANALYSIS_STATUSES: readonly AnalysisStatus[] = [
  'pending',
  'running',
  'completed',
  'failed',
]

/** A statement of an AI summary, with the findings and events it cites. */
export interface AnalysisStatement {
  readonly text: string
  readonly findingIds: readonly string[]
  readonly eventIds: readonly string[]
}

/** A hypothesis in an AI ranking, as it was when the analysis was requested. */
export interface RankedHypothesis {
  readonly rank: number
  readonly hypothesis: HypothesisRecord
  readonly reason: string
  readonly findingIds: readonly string[]
  readonly eventIds: readonly string[]
}

/** A part of an AI answer that was left out by the checks, and why. */
export interface AnalysisRejection {
  readonly part: 'summary' | 'ranking'
  readonly reason: string
}

/** A finding that an AI analysis cites, as its brief stated it. */
export interface CitedFinding {
  readonly findingId: string
  readonly title: string
  readonly ruleId: string
  readonly deviceId: string
}

/** An event that an AI analysis cites, as its brief stated it. */
export interface CitedEvent {
  readonly eventId: string
  readonly name: string
  readonly kind: EventKind
  readonly severity: Severity
  readonly deviceId: string
  readonly occurredAt: string
  readonly stored: boolean
}

/** An AI analysis of an incident (ADR-015): advice that cites its evidence, never a verdict. */
export interface AnalysisRecord {
  readonly analysisId: string
  readonly incidentId: string
  readonly status: AnalysisStatus
  readonly provider: string
  readonly location: AiLocation | null
  readonly model: string
  readonly answeredBy: string | null
  readonly requestedBy: string
  readonly requestedAt: string
  readonly incidentUpdatedAt: string
  readonly startedAt: string | null
  readonly completedAt: string | null
  readonly requestSha256: string
  readonly requestBytes: number
  readonly summary: readonly AnalysisStatement[]
  readonly ranking: readonly RankedHypothesis[]
  readonly rejected: readonly AnalysisRejection[]
  readonly citedFindings: readonly CitedFinding[]
  readonly citedEvents: readonly CitedEvent[]
  readonly error: string | null
}

/** An analysis with the exact request that was sent and the raw answer, from `GET /api/v1/analyses/{id}`. */
export interface AnalysisDetail extends AnalysisRecord {
  readonly request: { readonly url: string; readonly body: Readonly<Record<string, unknown>> }
  readonly output: string | null
}

/** What an audit entry records (ADR-016). */
export type AuditAction =
  | 'device.register'
  | 'device.rotate_token'
  | 'device.revoke'
  | 'device.delete'
  | 'operator.register'
  | 'operator.rotate_token'
  | 'operator.revoke'
  | 'operator.set_role'
  | 'capsule.export'
  | 'ai_analysis.review'
  | 'ai_analysis.request'
  | 'audit_log.read'
  | 'retention.delete_events'
  | 'retention.delete_audit_entries'

export const AUDIT_ACTIONS: readonly AuditAction[] = [
  'device.register',
  'device.rotate_token',
  'device.revoke',
  'device.delete',
  'operator.register',
  'operator.rotate_token',
  'operator.revoke',
  'operator.set_role',
  'capsule.export',
  'ai_analysis.review',
  'ai_analysis.request',
  'audit_log.read',
  'retention.delete_events',
  'retention.delete_audit_entries',
]

/** One entry of `GET /api/v1/audit-log`. Actions and kinds are kept as given, also unknown ones. */
export interface AuditEntryRecord {
  readonly sequence: number
  readonly occurredAt: string
  readonly actorKind: string
  readonly actorName: string
  readonly action: string
  /** `succeeded`, or `denied` when the operator's role did not permit it. */
  readonly outcome: string
  readonly targetKind: string | null
  readonly targetId: string | null
  readonly details: Readonly<Record<string, string | number | boolean>>
}

export interface AuditLogPage {
  readonly entries: readonly AuditEntryRecord[]
  readonly nextCursor: string | null
}

export interface AuditFilters {
  readonly action?: AuditAction | undefined
  readonly outcome?: 'succeeded' | 'denied' | undefined
}
