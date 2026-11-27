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

export interface RuleList {
  /** Whether the API host has a rules directory configured. */
  readonly configured: boolean
  readonly rules: readonly RuleInfo[]
  readonly hypothesisRules: readonly HypothesisRuleInfo[]
}

/** What a rule detected on one device, from `GET /api/v1/findings`. */
export interface FindingRecord {
  readonly findingId: string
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

/** A finding with its evidence, from `GET /api/v1/findings/{finding_id}`. */
export interface FindingDetail extends FindingRecord {
  readonly evidence: readonly EventRecord[]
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
