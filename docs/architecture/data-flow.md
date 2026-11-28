# Data flow

This document describes how data moves through DebugLens Edge: first the flows
that exist today, then the full evidence pipeline, of which the first stages
exist. The decisions behind the flow are recorded in
[ADR-006](decisions/ADR-006-data-flow.md) and, for ingestion,
[ADR-008](decisions/ADR-008-authenticated-ingestion.md); reading and deleting
stored data in [ADR-010](decisions/ADR-010-operator-access-and-retention.md);
detection rules and findings in
[ADR-012](decisions/ADR-012-detection-rules.md); incidents and hypotheses in
[ADR-013](decisions/ADR-013-correlation-and-hypotheses.md); exporting an
incident in [ADR-014](decisions/ADR-014-incident-capsule.md); the optional
AI analysis in [ADR-015](decisions/ADR-015-ai-incident-analysis.md); and
operator roles and the audit log in
[ADR-016](decisions/ADR-016-operator-roles-and-audit-log.md); OpenTelemetry
log ingestion in
[ADR-018](decisions/ADR-018-opentelemetry-log-ingestion.md); and anomaly
detection in [ADR-019](decisions/ADR-019-statistical-anomaly-detection.md).

## OpenTelemetry log ingestion (implemented, Phase 11)

Applications and Collectors that use OpenTelemetry send log records with an
OTLP/HTTP exporter. The API turns each record into a log event of the device
whose token the exporter sends, and from there the events take the same path as
those of `POST /api/v1/events`.

```mermaid
sequenceDiagram
    autonumber
    participant E as OTLP/HTTP exporter (device)
    participant A as API (debuglens-api)
    participant M as OTLP reader and mapping (standard library)
    participant S as SDK (debuglens, in-process)
    participant DB as Database (SQLite or PostgreSQL)

    E->>A: POST /api/v1/otlp/v1/logs<br/>Authorization: Bearer token, Protobuf or JSON, maybe gzip
    alt token missing, unknown, rotated, or revoked
        A-->>E: 401 (google.rpc.Status): not retried
    else device over its rate limit (shared with POST /api/v1/events)
        A-->>E: 429 with Retry-After: retried later
    else unsupported type or encoding, over 4 MiB, broken, or too many records
        A-->>E: 415, 413, or 400: not retried
    else
        A->>M: decompress (bounded), decode, map each record
        M->>S: build an Event per record, then redact it
        S-->>M: a valid, redacted Event, or why it does not fit
        A->>DB: store the events (one transaction, once per event id)
        A-->>E: 200: empty, or a partial success counting rejected records
    end
    Note over A: Logs device_id, encoding, and counts only
```

Event ids derive from the device, the request's content, and each record's
position, so an exporter's retry of the same request stores nothing twice.

## Roles and the audit log (implemented, Phase 9)

```mermaid
sequenceDiagram
    autonumber
    participant H as Administrator (API host)
    participant B as Browser (dashboard)
    participant A as API (debuglens-api)
    participant D as Database

    H->>A: debuglens-api operators add bob --role responder
    A->>D: one transaction: the operator (role, token hash)<br/>and the audit entry operator.register (host account)
    B->>A: GET /api/v1/operators/me
    A-->>B: 200 {"name": "bob", "role": "responder", "permissions": [...]}
    Note over B: shows only the actions the role permits
    B->>A: GET /api/v1/incidents/{incident_id}/capsule
    A->>D: the audit entry capsule.export, before the capsule is sent
    A-->>B: 200 the capsule
    B->>A: GET /api/v1/audit-log
    A->>D: the audit entry audit_log.read, outcome denied
    A-->>B: 403 "reason": "insufficient_role"
    H->>A: debuglens-api audit list
    A-->>H: the entries, newest first (or JSON lines)
```

Every change to devices and operators goes through the `debuglens-api`
command on the API host, which writes the change and its audit entry in one
transaction. Over HTTP, operators only read and request; what their role does
not permit is refused and recorded. Entries are only added; retention, if
configured, deletes old ones and records how many.

## AI analysis of an incident (implemented, Phase 8, optional)

Only when a provider is configured, and only when an operator asks: the
operator reviews exactly what would be sent, approves it by its digest, and
reads the checked answer later.

```mermaid
sequenceDiagram
    autonumber
    participant O as Operator (dashboard)
    participant A as API
    participant DB as Database
    participant W as AI worker (background)
    participant P as Provider (Ollama or Anthropic)

    O->>A: GET .../incidents/{incident_id}/analysis-request
    A->>DB: read the incident, findings, hypotheses, events (bounded)
    Note over A: build the brief: essentials only, SDK redactor,<br/>labels instead of ids, at most 64 KiB
    A-->>O: 200 the exact request body and its SHA-256 digest
    O->>A: POST .../incidents/{incident_id}/analyses {"request_sha256"}
    Note over A: build the request again: if the digest differs,<br/>409 request_changed, nothing is stored or sent
    A->>DB: store the analysis (pending) with the exact request
    A-->>O: 202 pending
    W->>DB: claim the oldest pending analysis
    W->>P: the stored request, exactly as approved
    P-->>W: an answer (JSON in the requested shape)
    Note over W: check the answer: citations must name labels<br/>that were sent; map them back to ids
    W->>DB: store the checked result and the raw answer
    O->>A: GET .../incidents/{incident_id}/analyses (polls)
    A-->>O: the analysis, labeled as AI-generated advice
```

## Exporting an incident (implemented, Phase 7)

An operator exports an incident as an Incident Capsule: a ZIP file that leaves
the installation only when the operator chooses to share it.

```mermaid
sequenceDiagram
    autonumber
    participant O as Operator (dashboard)
    participant A as API
    participant DB as Database
    participant R as Reviewer (offline)

    O->>A: GET /api/v1/incidents/{incident_id}/capsule<br/>Authorization: Bearer operator token
    A->>DB: read the incident, its findings and hypotheses,<br/>evidence and trace events (bounded)
    Note over A: write the ZIP: manifest, incident.json, events.jsonl<br/>(as stored), rules.json, report.html, SHA256SUMS
    A-->>O: 200 application/zip (attachment)
    Note over A: Logs "capsule exported" with the operator,<br/>the incident id, and counts, never content
    O-->>R: shares the file (outside DebugLens)
    Note over R: opens report.html in any browser;<br/>checks the files with sha256sum -c SHA256SUMS
```

## Correlation and hypotheses (implemented, Phase 6)

When a finding is created or gains evidence, the new evidence is queued for
correlation. A second background task groups findings into incidents and
proposes root-cause hypotheses; neither ingestion nor rule evaluation waits
for it.

```mermaid
sequenceDiagram
    autonumber
    participant E as Rule evaluator (in the API)
    participant DB as Database
    participant C as Correlator (in the API)
    participant A as API (query endpoints)
    participant O as Operator (dashboard)

    Note over C: hypothesis rules loaded with the rule files
    E->>DB: create or extend a finding and queue its new evidence<br/>(same transaction)
    loop every second, or at once while evidence is queued
        C->>DB: take up to 100 queued evidence events (one transaction,<br/>one correlator or evaluator at a time)
        Note over C: record each event's trace id and parent event;<br/>join the incident of related findings (same device within<br/>the window, or shared trace or parent), merging incidents<br/>it relates; recompute the hypotheses of changed incidents
        C->>DB: commit incidents and hypotheses, dequeue the evidence
    end
    Note over C: Logs "incident created" and "incidents merged"<br/>with incident ids, never event content
    O->>A: GET /api/v1/incidents, GET /api/v1/incidents/{incident_id}
    A-->>O: incidents, and an incident's findings, hypotheses,<br/>cited events, and trace context
```

## Detection rules (implemented, Phase 5)

Rule files on the API host turn stored events into findings. Evaluation runs
in the background, after storage, so ingestion never waits for it.

```mermaid
sequenceDiagram
    autonumber
    participant D as Device
    participant A as API (ingestion)
    participant DB as Database
    participant E as Rule evaluator (in the API)
    participant O as Operator (dashboard)

    Note over E: rule files loaded at startup<br/>(invalid files stop the API)
    D->>A: POST /api/v1/events
    A->>DB: store the new events and queue them<br/>(one transaction)
    A-->>D: 200 per-event results
    loop every second, or at once while events are queued
        E->>DB: take up to 100 queued events (one transaction,<br/>one evaluator at a time)
        Note over E: record each event's matches per enabled rule;<br/>join a finding of the same rule and device within<br/>the window, or create one once the threshold is reached
        E->>DB: commit matches and findings, dequeue the events
    end
    Note over E: Logs "finding created" with rule, device,<br/>and number of evidence events, never event content
    O->>A: GET /api/v1/findings, GET /api/v1/findings/{finding_id}
    A-->>O: findings, and a finding's evidence events
```


Each evaluation step also assesses telemetry readings with the enabled anomaly
detectors ([ADR-019](decisions/ADR-019-statistical-anomaly-detection.md)): a
reading of a watched metric is compared with the device's baseline (its latest
earlier readings of that metric), recorded with its assessment, and, when it
deviates beyond the detector's threshold, grouped into a finding of kind
`anomaly`, in the same transaction as the rule matches.
## Operators reading stored data (implemented, Phase 4)

```mermaid
sequenceDiagram
    autonumber
    participant O as Operator (API host)
    participant B as Browser (dashboard)
    participant A as API (debuglens-api)

    O->>A: debuglens-api operators add name<br/>(stores the hash of a new dlo_ token)
    O->>B: paste the token on the sign-in page
    B->>A: GET /api/v1/operators/me<br/>Authorization: Bearer token
    A-->>B: 200 {"name": ..., "role": ..., "permissions": [...]}
    Note over B: token kept in the tab's session storage only
    B->>A: GET /api/v1/devices, GET /api/v1/events?filters&cursor
    alt token rotated or revoked
        A-->>B: 401: the tab signs out
    else
        A-->>B: 200 devices, or a page of stored v1 events with next_cursor
    end
    Note over A: Logs the operator's name and the number of items,<br/>never the token, the filters, or event content
```

## Event ingestion (implemented, Phase 3)

An operator registers each device on the API host. The device's SDK buffers,
redacts, and batches events and delivers them to the ingestion endpoint, which
authenticates the device and stores every valid event once.

```mermaid
sequenceDiagram
    autonumber
    participant O as Operator (on the API host)
    participant D as Device (SDK EventSender)
    participant A as API (debuglens-api)
    participant S as SDK (debuglens, in-process)
    participant DB as Database (SQLite or PostgreSQL)

    O->>DB: debuglens-api devices add device-id<br/>(stores the SHA-256 hash of a new token)
    O-->>D: token, handed over out of band
    Note over D: submit(event): redact, then buffer (bounded; in memory,<br/>or in a file that survives restarts)
    D->>A: POST /api/v1/events<br/>Authorization: Bearer token, 1 to 100 events
    alt token missing, unknown, rotated, or revoked
        A-->>D: 401: events kept, an operator must act
    else device over its rate limit
        A-->>D: 429 with Retry-After: retried later
    else body over 1 MiB, not JSON, or not a batch
        A-->>D: 413, 415, or 422: batch dropped
    else
        A->>S: decode_batch(body)
        S-->>A: an Event or an EventValidationError per item
        A->>DB: store the device's valid events<br/>(one transaction, once per event_id)
        A-->>D: 200 with a result per event:<br/>stored, duplicate, rejected, or conflict
    end
    Note over A: Logs device_id and counts only
```

Network failures, `429`, and `5xx` answers keep the events in the SDK's
buffer; they are retried with exponential backoff and the same event ids, so
the API stores them once. With a `FileBuffer`, the waiting events are in a file
on the device: after a restart, they are sent first, and a batch that reached
the API just before a crash is stored once
([ADR-017](decisions/ADR-017-restart-safe-sdk-buffer.md)).

## Ingestion through MQTT (implemented, Phase 3b)

Devices that already talk to an MQTT broker publish v1 events there; the
bridge forwards them to the same ingestion endpoint with each device's token
([ADR-009](decisions/ADR-009-mqtt-bridge.md)).

```mermaid
sequenceDiagram
    autonumber
    participant D as Device
    participant B as MQTT broker
    participant M as MQTT bridge
    participant A as API (debuglens-api)

    M->>B: CONNECT (persistent session), SUBSCRIBE debuglens/v1/# (QoS 1)
    D->>B: PUBLISH debuglens/v1/device-id/events, one v1 event (QoS 1)
    B->>M: PUBLISH (QoS 1)
    Note over M: topic gives the device id: is a token configured?<br/>valid v1 event? source.device_id matches?
    alt cannot succeed (invalid, unknown device, mismatch)
        M-->>B: PUBACK (dropped, throttled warning)
    else
        M->>A: POST /api/v1/events with the device's token<br/>(batched per device)
        alt stored, duplicate, rejected, conflict, or 401
            A-->>M: 200 per-event results, or 401
            M-->>B: PUBACK, in arrival order
        else API unavailable, 429, or 5xx
            A-->>M: error
            Note over M,B: no PUBACK: retried with backoff; the broker<br/>holds further messages and redelivers after a reconnect
        end
    end
```

## Event validation (implemented, Phase 2)

Producers can check an event against the contract without storing it and
without a device token. The API uses the SDK's parser; nothing is stored, and
only the outcome is logged.

```mermaid
sequenceDiagram
    autonumber
    participant P as Producer (device code, tool, CI)
    participant A as API (debuglens-api)
    participant S as SDK (debuglens, in-process)

    P->>A: POST /api/v1/events/validate<br/>Content-Type: application/json
    alt body over 64 KiB, or not JSON
        A-->>P: 413 or 415 problem details
    else
        A->>S: Event.from_json(body)
        S-->>A: Event, or EventValidationError with every issue
        A-->>P: 200 {"valid": ..., "issues": [...]}
    end
    Note over A: Logs "event validated" with valid and issue_count only
```

## API health monitoring (implemented, Phase 1)

The dashboard polls the liveness probe of the API.

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser (dashboard)
    participant A as API (debuglens-api)

    Note over B: On load and every 10 s while the page is visible
    B->>A: GET /api/v1/health/live<br/>Accept: application/json, no credentials, no cache
    alt API healthy
        A-->>B: 200 {"status":"ok","service":"debuglens-api","version":"0.1.0"}
        Note over B: connected (payload validated at runtime)
    else HTTP error or unexpected payload
        A-->>B: 4xx/5xx, or a body that is not the health contract
        Note over B: error
    else unreachable, CORS denial, or no answer within 5 s
        Note over B: disconnected
    end
    Note over A: Logs one record: method, path, status, duration<br/>(no client address, no query string)
```

Two deployment topologies are supported:

| Topology                         | Dashboard origin          | API URL used by the browser        | CORS involved |
| -------------------------------- | ------------------------- | ---------------------------------- | ------------- |
| Development (`pnpm dev`)         | `http://localhost:5173`   | `http://127.0.0.1:8000/api/...`    | Yes: the dev origins are allowlisted in development |
| Production build (`pnpm preview`, reverse proxy) | the installation's origin | `/api/...` on the same origin | No            |

`vite preview` forwards `/api/*` to `http://127.0.0.1:8000`, reproducing the
same-origin production topology locally.

## Target: the evidence pipeline

Stages 1 to 5 exist (buffering, ingestion, and storage since Phase 3), with
the limits noted below, and so do stage 6 (detection rules, Phase 5), stage 7
(correlation, Phase 6), stage 8 (optional AI analysis on request, Phase 8),
and stage 9, which lists devices, events, rules, findings, incidents, and
analyses (Phases 4 to 8), and the audit log to admins (Phase 9).

```mermaid
flowchart LR
    subgraph device ["Device or gateway"]
        app["Application code"]
        capture["SDK: build event<br/>(event v1)"]
        redact["SDK: redact secrets<br/>and personal data"]
        buffer["SDK: local buffer<br/>(survives outages)"]
        app --> capture --> redact --> buffer
    end

    subgraph installation ["DebugLens Edge installation"]
        ingest["Ingestion endpoint<br/>auth, schema and size checks,<br/>dedupe by event_id"]
        store[("Event store<br/>(SQLite or PostgreSQL)")]
        rules["Rule engine<br/>(deterministic)"]
        findings[("Findings")]
        correlation["Correlation<br/>(time, device, trace)"]
        hypotheses[("Incident hypotheses<br/>with evidence references")]
        ai["AI analysis<br/>(optional, on request, advisory)"]
        api["Query API (/api/v1)"]

        ingest --> store --> rules --> findings --> correlation --> hypotheses
        hypotheses -. "redacted brief" .-> ai
        ai -. "ranking, never a change" .-> api
        store --> api
        findings --> api
        hypotheses --> api
    end

    dashboard["Dashboard"]

    buffer -- "HTTPS batches" --> ingest
    api --> dashboard
```

### Stages

1. **Capture (SDK).** The application records telemetry, log entries, or
   security observations through the SDK, which builds events conforming to the
   versioned contract ([event v1](../../schemas/event-v1.schema.json)).
2. **Minimize and redact (SDK).** Secrets and personal data are removed at the
   source, before anything leaves the process. Fields are bounded by the
   contract (for example 64 attributes, 8 KiB messages).
3. **Buffer (SDK).** Events are buffered locally so that network outages do not
   lose evidence. Delivery is at-least-once. The buffer is bounded and held in
   memory by default; an application that passes a `FileBuffer` keeps it in a
   file, so that it also survives restarts, crashes, and power cuts
   ([ADR-017](decisions/ADR-017-restart-safe-sdk-buffer.md)).
4. **Ingest (API).** The ingestion endpoint authenticates the device,
   validates each event against the schema and size limits, and deduplicates by
   `event_id`, making retries idempotent. Invalid events are rejected with a
   reason, never partially stored.
5. **Store.** Accepted events are stored with their original timestamps
   (`occurred_at`), the time of observation (`observed_at`) to expose clock
   skew, and the time they were received. The store is a SQLite database on
   the API host by default, or a PostgreSQL database
   ([ADR-011](decisions/ADR-011-postgresql-storage.md)).
6. **Detect.** Deterministic, locally evaluated rules turn events into
   findings. Rules are data (declarative TOML files on the API host), never
   executable code, and use no regular expressions. Each finding references the
   events that triggered it. Rules apply to events stored after they were
   loaded.
7. **Correlate.** Findings are grouped into incidents by device and time
   window, and across devices by trace context (W3C `trace_id`) and parent
   events (`parent_event_id`). Each incident gets deterministic root-cause
   hypotheses (declared relations between rules, trace order, time order) that
   reference the exact events and findings that support them.
8. **Enrich (optional).** If an AI provider is configured, an operator can
   have an incident summarized and its hypotheses ranked, after reviewing the
   exact request. The answer is labeled as AI-generated, its citations are
   checked against what was sent, it never changes the hypotheses, and it
   never triggers actions ([ADR-015](decisions/ADR-015-ai-incident-analysis.md)).
9. **Present.** The dashboard reads everything through the versioned query API,
   and shows each operator only the actions their role permits.

## Invariants

These hold for every stage, today and in the future:

- **One-way flow.** Evidence flows from devices to the platform. There is no
  channel for commands from the platform to devices, and no automatic
  remediation.
- **Local by default.** No data leaves the installation unless the operator
  explicitly enables an integration that sends it.
- **Data, not code.** Imported content (events, logs, rule files) is parsed as
  data and is never executed.
- **Evidence is referenced, not paraphrased.** Hypotheses point to source
  events; summaries never replace them.
- **Bounded input.** Every field from outside has a size limit, so a single
  device cannot exhaust the installation.

## Data lifecycle

| Concern      | Plan                                                                      |
| ------------ | ------------------------------------------------------------------------- |
| Retention    | Implemented: days per event kind, counted from receipt, off unless configured. Expired events are deleted at startup and hourly, not archived elsewhere. Each run that deleted something is recorded in the audit log. |
| Deletion     | Implemented: `debuglens-api devices delete <device-id> --yes` deletes a device, all its events, its findings, and the incidents those findings belong to; the other devices' findings in those incidents are correlated again. The deletion is recorded in the audit log, with what it deleted. Revoking a device stops new events but keeps stored ones. Deletion over HTTP is not planned yet. |
| Findings     | Implemented: kept until their device is deleted. Events deleted by retention leave a finding's evidence; the finding stays and shows how many evidence events remain. Findings have no retention of their own yet. |
| Incidents    | Implemented: kept until a device whose findings they hold is deleted. Retention removes evidence and trace context, not incidents or hypotheses; a hypothesis keeps a snapshot of its cause event. Incidents have no retention of their own yet. |
| Export       | Implemented: responders and admins export an incident as an Incident Capsule (a ZIP file with its findings, hypotheses, evidence and trace events as stored, rule definitions, an offline report, and checksums). Every export is recorded in the audit log and logged. Once shared, a capsule is outside the installation's retention and access control. |
| AI analyses  | Implemented: stored with the exact request (a redacted brief) and the raw answer; the 20 newest per incident are kept. Deleted with their incident, with any device whose events they hold, and by retention once one of their events is deleted. A request sent to a remote provider is outside the installation's retention from then on. |
| Audit log    | Implemented: append-only entries of administration, deletions, exports, AI analysis requests, and refusals, without tokens or event content. Kept until `DEBUGLENS_API_AUDIT_RETENTION_DAYS` (off by default) expires them; entries stay when what they name is deleted. |
| Access       | Implemented: through the API with an operator token only; the dashboard never reads storage directly. |
