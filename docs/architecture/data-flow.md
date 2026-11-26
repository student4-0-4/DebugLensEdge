# Data flow

This document describes how data moves through DebugLens Edge: first the flows
that exist today, then the full evidence pipeline, of which the first stages
exist. The decisions behind the flow are recorded in
[ADR-006](decisions/ADR-006-data-flow.md) and, for ingestion,
[ADR-008](decisions/ADR-008-authenticated-ingestion.md); reading and deleting
stored data in [ADR-010](decisions/ADR-010-operator-access-and-retention.md);
detection rules and findings in
[ADR-012](decisions/ADR-012-detection-rules.md).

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
    A-->>B: 200 {"name": ...}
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
    Note over D: submit(event): redact, then buffer (bounded, in memory)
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
the API stores them once.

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
the limits noted below, and so do stage 6 (detection rules, Phase 5) and the
part of stage 9 that lists devices, events, rules, and findings (Phases 4 and
5); stages 7 and 8 are planned.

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
        ai["AI enrichment<br/>(optional, advisory)"]
        api["Query API (/api/v1)"]

        ingest --> store --> rules --> findings --> correlation --> hypotheses
        hypotheses -.-> ai -.-> hypotheses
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
   lose evidence. Delivery is at-least-once. Today the buffer is bounded and
   held in memory: it survives outages, not restarts of the producing process.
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
7. **Correlate.** Findings and events are grouped by device, time window, and
   trace context (W3C `trace_id` and `span_id`) into incident hypotheses. Each
   hypothesis references the exact events and findings that support it.
8. **Enrich (optional).** If an operator enables an AI adapter, it may
   summarize or rank hypotheses. Its output is labeled as AI-generated, must
   cite evidence, and never triggers actions.
9. **Present.** The dashboard reads everything through the versioned query API.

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
| Retention    | Implemented: days per event kind, counted from receipt, off unless configured. Expired events are deleted at startup and hourly, not archived elsewhere. |
| Deletion     | Implemented: `debuglens-api devices delete <device-id> --yes` deletes a device, all its events, and its findings. Revoking a device stops new events but keeps stored ones. Deletion over HTTP is planned with operator roles and an audit log. |
| Findings     | Implemented: kept until their device is deleted. Events deleted by retention leave a finding's evidence; the finding stays and shows how many evidence events remain. Findings have no retention of their own yet. |
| Export       | Operators can export evidence for an incident (planned "Incident Capsule"). |
| Access       | Implemented: through the API with an operator token only; the dashboard never reads storage directly. |
