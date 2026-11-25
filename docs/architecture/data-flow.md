# Data flow

This document describes how data moves through DebugLens Edge: first the flows
that exist today, then the planned evidence pipeline. The decisions behind the
planned flow are recorded in [ADR-006](decisions/ADR-006-data-flow.md).

## Event validation (implemented, Phase 2)

Producers can check an event against the contract before ingestion exists.
The API uses the SDK's parser; nothing is stored, and only the outcome is
logged.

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

## Target: the evidence pipeline (planned)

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
        store[("Event store")]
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
   lose evidence. Delivery is at-least-once.
4. **Ingest (API).** The ingestion endpoint authenticates the device,
   validates each event against the schema and size limits, and deduplicates by
   `event_id`, making retries idempotent. Invalid events are rejected with a
   reason, never partially stored.
5. **Store.** Accepted events are stored with their original timestamps
   (`occurred_at`) and the time of observation (`observed_at`) to expose clock
   skew.
6. **Detect.** Deterministic, locally evaluated rules turn events into
   findings. Rules are data (declarative files), never executable code from
   imported content.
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

## Data lifecycle (planned)

| Concern      | Plan                                                                      |
| ------------ | ------------------------------------------------------------------------- |
| Retention    | Configurable per event kind; expired events are deleted, not archived elsewhere. |
| Deletion     | Operators can delete a device's data entirely.                            |
| Export       | Operators can export evidence for an incident (planned "Incident Capsule"). |
| Access       | Through the authenticated API only; the dashboard never reads storage directly. |
