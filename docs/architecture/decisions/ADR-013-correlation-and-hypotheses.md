# ADR-013: Incidents, correlation, and root-cause hypotheses

- **Status:** Accepted
- **Date:** 2026-11-26

## Context

Detection rules ([ADR-012](ADR-012-detection-rules.md)) turn events into
findings, one rule and one device at a time. An operator facing several
findings still has to work out which of them belong together and where a
problem started. The evidence pipeline ([ADR-006](ADR-006-data-flow.md)) puts
correlation after detection: findings and events are grouped by device, time,
and trace context into incident hypotheses that cite their evidence. The
event contract carries the trace context for this
([ADR-003](ADR-003-event-model.md)): an optional W3C `trace_id` and `span_id`,
and a `parent_event_id`. Everything must stay deterministic, local, and
explainable; AI may only add to it ([ADR-005](ADR-005-optional-ai.md)), as the
optional AI analysis does by ranking the hypotheses
([ADR-015](ADR-015-ai-incident-analysis.md)).
Phase 6 adds correlation.

## Decision

### 1. An incident is a group of related findings

- Two findings are related when:
  - they concern the same device, and their activity (from the first to the
    last evidence event) is at most the correlation window apart:
    `DEBUGLENS_API_CORRELATION_WINDOW_SECONDS`, 1800 seconds by default;
  - or their evidence events share a W3C `trace_id`, on any devices;
  - or an evidence event of one is the `parent_event_id` of an evidence event
    of the other, or their evidence events have the same parent.
- An incident holds every finding that is related to another of its findings,
  directly or through others: incidents are the connected groups of related
  findings. Every finding belongs to exactly one incident; a lone finding is
  an incident of its own.
- Devices are only grouped through explicit links (traces and parents), never
  by time alone: two devices that report problems at the same time are not
  assumed to share a cause.
- When a new finding relates incidents to each other, they merge into the
  oldest one. The merged incidents' ids stay valid as aliases, so a link to a
  merged incident leads to the incident it joined.
- An incident's severity is the highest severity of its findings, and its span
  runs from its earliest to its latest evidence event.

### 2. Correlation runs in the background

- When a finding is created or gains evidence, its new evidence events are
  queued for correlation in the same transaction. A background task in the API
  correlates the queue in batches of 100, one transaction per batch, like the
  rule evaluator; only one of the two works at a time (SQLite serializes
  writers, and on PostgreSQL both take the same advisory lock). A failed batch
  is rolled back, stays queued, and is retried after a pause. Correlation never
  slows down ingestion or rule evaluation.
- For each queued evidence event, the correlator reads its `trace_id` and
  `parent_event_id` from the stored document and records them for the
  finding, then puts the finding into an incident (new, existing, or merged)
  and recomputes the hypotheses of every incident that changed.
- Findings that exist when an installation is upgraded are queued by the
  migration, so they are correlated too.

### 3. Root-cause hypotheses are deterministic and cite their evidence

Each incident gets hypotheses about where it started. A hypothesis names a
suspected cause (a finding or an event), the findings it may explain, and the
evidence events it rests on. There are three bases, ranked from strongest to
weakest:

1. **Declared relation.** An operator declared in a rule file that one rule's
   findings can cause another's (section 4). The incident contains a finding of
   the cause rule that started no later than a finding of the effect rule, and
   the effect started at most `max_delay_seconds` after the cause was last
   seen. Each effect is attributed to its closest preceding cause.
2. **Trace order.** Within a trace that the incident's evidence belongs to, the
   earliest event of severity `warning` or higher (looking back at most one
   correlation window before the incident) came before the findings' evidence
   in that trace. The event may be evidence of a finding, or an event that no
   rule matched.
3. **Time order.** The incident's earliest finding started before the others.
   This is a starting point for investigation, not a conclusion, and it is
   omitted when a stronger hypothesis already names the same cause for the
   same findings.

- Hypotheses are recomputed whenever their incident changes and stored with a
  snapshot of the cause (rule title, or the cause event's device, name,
  severity, and time), so they stay readable when evidence expires. Hypotheses
  carry no numeric confidence: the basis states how much they rest on.
- Hypotheses are advice for people. They trigger no action on devices and no
  remediation, and they cannot be edited over HTTP.

### 4. Declared relations live in the rule files

- A rule file may hold `[[hypotheses]]` tables beside or instead of
  `[[rules]]`: an `id`, a `title`, an optional `description`, the `cause` and
  `effect` rule ids, `max_delay_seconds` (1 to 86400, default 1800), and
  `same_device` (default true; false also relates findings of different devices
  in one incident).
- This is a new optional key, so the rule format stays version 1
  ([versioning rules](../../api/contracts.md#versioning-rules)):
  `schemas/rules-v1.schema.json` describes it, and the loader checks what the
  schema cannot express: `cause` and `effect` must name different rules of the
  loaded rule files, and ids are unique across rules and hypotheses.
- Like rules, relations are data, are checked by `debuglens-api rules check`,
  and apply when the API restarts.

### 5. Trace context is indexed

- Events stored from this version on record their `trace_id` in an indexed
  column. The correlator also records it for evidence events stored before the
  upgrade; other events stored before the upgrade are not indexed, so they do
  not appear as trace context.
- An incident shows the stored events of its evidence's traces from one
  correlation window before to one after the incident (at most 100 events from
  at most 20 traces), so operators see what happened around the findings,
  including events that no rule matched.

### 6. Read-only API and dashboard

- Operators read incidents over the query API (`GET /api/v1/incidents` and
  `GET /api/v1/incidents/{incident_id}`) and in the dashboard's Incidents
  pages. `GET /api/v1/rules` also lists the declared relations.
- Incidents cannot be acknowledged, closed, or deleted over HTTP until
  operator roles and an audit log exist.

### 7. Storage

- Schema version 4 (SQLite) and version 3 (PostgreSQL) add the incidents, the
  hypotheses, the incident aliases, the correlation queue, the findings'
  references (traces and parents), the findings' incident, and the events'
  trace index.
- Deleting a device deletes the incidents its findings belong to; the other
  devices' findings in those incidents are queued again and regrouped.
  Retention removes evidence and trace context, not incidents or hypotheses.

## Consequences

**Positive**

- Operators see related findings together, with explainable hypotheses that
  cite the events they rest on, without sending data anywhere.
- Devices that propagate W3C trace context are correlated across devices, and
  events that no rule matched still appear as context and as possible causes.
- Operators can encode domain knowledge (what can cause what) as reviewable
  data, next to the rules it refers to.

**Negative**

- Correlation is only as good as the trace context devices send; without it,
  incidents are limited to one device.
- A device with a long-lasting problem accumulates one long incident, because
  each new finding is related to the previous one.
- Incidents appear shortly after their findings, not at once, and a merge can
  change which incident a finding belongs to.
- Events stored before the upgrade (other than evidence) are not indexed by
  trace.
- The heuristics are simple: time order and trace order suggest where to look,
  not what caused an incident.

## Alternatives considered

- **Grouping devices by time alone.** Rejected: coincident problems on
  unrelated devices would be merged into misleading incidents.
- **Computing hypotheses when they are read.** Rejected: stored hypotheses keep
  a stable snapshot that later phases (Incident Capsule, AI enrichment) can
  cite, and listing incidents stays cheap.
- **Numeric confidence scores.** Rejected: there is no calibrated model behind
  them, and invented precision would mislead operators.
- **Hypotheses from a language model.** Deferred to the optional, advisory AI
  adapters (ADR-005); deterministic hypotheses must work without them.
- **Acknowledging and closing incidents.** Deferred until operator roles and an
  audit log exist.
