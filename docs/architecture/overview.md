# Architecture overview

DebugLens Edge is an open-source, local-first IoT diagnostics and security
intelligence platform. Its distinguishing goal is **evidence-based
diagnostics**: correlating telemetry, application logs, and security-relevant
events so that every incident hypothesis it produces cites the evidence behind
it.

This document is the entry point to the architecture documentation. It
describes the target architecture and states precisely which parts exist
today.

> **Current phase: Phase 10, restart-safe SDK buffer (complete).** Only
> the components marked _Implemented_ below exist. Everything else is a
> documented plan and may change. See the [roadmap](../../ROADMAP.md).

## Status at a glance

| Component                     | Location               | Status                                                                     |
| ----------------------------- | ---------------------- | -------------------------------------------------------------------------- |
| Python SDK (`debuglens`)      | `packages/python-sdk/` | Implemented: event model, validation, JSON parsing and serialization, redaction, batching, HTTP delivery with buffering and retries, and an opt-in file buffer that keeps undelivered events across restarts (ADR-017). |
| API service (`debuglens-api`) | `apps/api/`            | Implemented: liveness and readiness, event validation, authenticated batch ingestion with per-device rate limits, an OpenTelemetry log receiver over OTLP/HTTP (ADR-018), read-only query API for operators with three roles, an append-only audit log, optional AI analysis on request, retention, device and operator management commands, problem details, configuration, logging, CORS. |
| Event storage                 | `apps/api/` (`storage/`) | Implemented behind storage ports: a SQLite database on the API host by default (schema version 7, ADR-008, ADR-010, ADR-012, ADR-013, ADR-015, ADR-016, ADR-019), or a PostgreSQL database with the optional `postgresql` extra (schema version 6, ADR-011). |
| Web dashboard                 | `apps/dashboard/`      | Implemented: shell, navigation, live API connection state, operator sign-in, devices, stored events, rules, findings with their evidence, incidents with hypotheses, trace context, capsule export, optional AI analysis, the integration status, and the audit log, with controls that follow the operator's role, empty states. |
| Event contract v1.0           | `schemas/`             | Implemented: stable JSON Schema, kept in sync with the SDK by contract tests. |
| MQTT bridge (`debuglens-mqtt-bridge`) | `apps/mqtt-bridge/` | Implemented: forwards v1 events from an MQTT broker to the API with per-device tokens, at least once (ADR-009). |
| Simulator (`debuglens-simulator`) | `apps/simulator/` | Implemented: seeded simulated devices (heartbeats, temperature, CPU and memory, outages, errors, logins, firmware updates, abnormal readings) that send events with the SDK, and a deterministic incident story. A tool for demonstrations and tests; its events are marked `simulated`. |
| Detection rules and findings  | `apps/api/` (`rules/`), `schemas/`, `examples/rules/` | Implemented: TOML rule files (rule format v1 with a JSON Schema), evaluated in the background against newly stored events; findings that reference their evidence; `debuglens-api rules check` (ADR-012). |
| Anomaly detection             | `apps/api/` (`anomalies/`), `examples/rules/` | Implemented: `[[anomalies]]` tables in rule files; per-device baselines of a telemetry metric (rolling median and MAD, or EWMA) assessed in each step of rule evaluation; anomaly findings with numeric evidence, never more severe than warning (ADR-019). |
| Correlation and hypotheses    | `apps/api/` (`correlation/`) | Implemented: findings grouped into incidents by device and time, and across devices by W3C trace context and parent events; deterministic root-cause hypotheses (declared relations, trace order, time order) that cite their evidence (ADR-013). |
| Incident Capsule              | `apps/api/` (`capsule/`), `schemas/` | Implemented: one incident as a ZIP file for sharing and offline review: JSON documents (capsule format v1 with a JSON Schema), events as stored, a static offline report, and SHA-256 checksums, exported over the API and from the dashboard (ADR-014). |
| Operator roles and audit log  | `apps/api/` (`access.py`, `audit.py`) | Implemented: viewer, responder, and admin roles checked by the API; an append-only audit log of administration, deletions, capsule exports, AI analysis requests, and refusals, written with each change; `debuglens-api audit list` and `GET /api/v1/audit-log` (ADR-016). |
| Integration status            | `apps/api/` (`activity.py`, `api/v1/integrations.py`), `apps/dashboard/` | Implemented: the state of the database, HTTP ingestion, the SDK, the MQTT bridge, OpenTelemetry, and AI analysis, from a database check and the traffic that the API accepted since it started, never from configuration alone; `GET /api/v1/integrations` and the dashboard's Integrations page. |
| Optional AI analysis          | `apps/api/` (`ai/`)    | Implemented, off by default: an AI provider port with a local Ollama adapter (standard library) and a remote Claude adapter (Anthropic's SDK, optional `anthropic` extra); a redacted brief that operators review and approve by digest; background analyses that summarize an incident and rank its hypotheses, with checked citations (ADR-005, ADR-015). |

## Architectural principles

1. **The SDK is the core.** The standalone Python SDK owns the event model and
   is useful on its own. It has no runtime dependencies and never depends on the
   backend ([ADR-002](decisions/ADR-002-core-sdk.md)).
2. **Evidence over assertions.** Findings and incident hypotheses must reference
   the events they are derived from. Nothing is presented as a conclusion
   without its evidence.
3. **Local-first and private by default.** Everything runs on infrastructure the
   operator controls. Nothing leaves the installation unless the operator
   explicitly configures it ([ADR-004](decisions/ADR-004-local-first.md)).
4. **AI is optional and isolated.** Deterministic rules and correlation work
   without AI. AI providers, if enabled, sit behind an adapter port, see only a
   redacted brief that an operator reviews, and only advise
   ([ADR-005](decisions/ADR-005-optional-ai.md),
   [ADR-015](decisions/ADR-015-ai-incident-analysis.md)).
5. **Defensive only.** The platform observes. It does not scan networks, send
   commands to devices, or remediate automatically
   ([security baseline](../security/baseline.md)).
6. **Versioned contracts.** Events and HTTP APIs are versioned explicitly and
   evolve additively ([ADR-003](decisions/ADR-003-event-model.md),
   [contracts](../api/contracts.md)).
7. **Small, tested modules.** Boundaries are enforced by tooling (lint rules,
   isolation tests, independent packaging), not only by convention.

## Component map

The diagram shows the system. Dashed lines are optional or happen only when an
operator decides so.

```mermaid
flowchart LR
    subgraph edge ["Devices and applications"]
        app["IoT application"]
        sdk["DebugLens Python SDK<br/>(debuglens)"]
        app --> sdk
        mqttDevice["MQTT device"]
        otelApp["Application or Collector<br/>with OpenTelemetry"]
    end

    broker["MQTT broker<br/>(operator's)"]

    subgraph platform ["DebugLens Edge installation (operator-controlled)"]
        bridge["MQTT bridge<br/>(debuglens-mqtt-bridge)"]
        api["API service<br/>(FastAPI, debuglens-api)"]
        ingest["Ingestion<br/>(device tokens, rate limits)"]
        store[("Event store<br/>SQLite or PostgreSQL")]
        rules["Rule engine and anomaly detectors<br/>(TOML rule files)"]
        findings[("Findings")]
        correlate["Correlation: incidents<br/>and hypotheses"]
        capsule["Incident Capsule<br/>(ZIP export)"]
        ai["AI analysis<br/>(optional, on request)"]
        ollama["Ollama server<br/>(operator's, local model)"]
        audit[("Audit log<br/>(append-only)")]
        ingest --> store --> rules --> findings --> correlate
        correlate --> capsule
        correlate -. "redacted brief" .-> ai
        ai -.-> ollama
        api --- ingest
        api --- findings
        api --- correlate
        api --- capsule
        api -- "administration, exports,<br/>AI requests, refusals" --> audit
    end

    dashboard["Web dashboard<br/>(React, TypeScript)"]
    recipient["Reviewer<br/>(offline, outside the installation)"]
    claude["Anthropic API<br/>(remote, opt-in)"]

    sdk -- "event batches<br/>POST /api/v1/events" --> ingest
    mqttDevice -- "v1 events" --> broker --> bridge
    bridge -- "event batches<br/>POST /api/v1/events" --> ingest
    otelApp -- "OTLP/HTTP log records<br/>POST /api/v1/otlp/v1/logs" --> ingest
    dashboard -- "HTTP JSON /api/v1" --> api
    capsule -. "shared by an operator" .-> recipient
    ai -. "only if configured" .-> claude

    classDef optional stroke-dasharray: 5 5
    class ai,ollama,claude optional
```

## Repository layout

```text
apps/
  api/              FastAPI service (Python package debuglens_api)
  mqtt-bridge/      MQTT bridge service (Python package debuglens_mqtt_bridge)
  simulator/        simulated IoT devices (Python package debuglens_simulator)
  dashboard/        React + TypeScript dashboard (Vite, Tailwind CSS)
packages/
  python-sdk/       Standalone SDK (Python package debuglens)
schemas/            Language-neutral contracts (JSON Schema): events and rule files
examples/           Runnable examples, sample events, and example rule files
docs/
  architecture/     This overview, system design, data flow, ADRs
  api/              HTTP, event, and rule format contracts
  security/         Security baseline
scripts/            Cross-platform development scripts
tests/              Repository-level tests (contracts, hygiene)
.github/            CI workflows, Dependabot, issue and PR templates
```

Python projects form a [uv workspace](../../pyproject.toml); frontend packages
form a [pnpm workspace](../../pnpm-workspace.yaml). Each project builds and
tests independently ([ADR-001](decisions/ADR-001-monorepo.md)).

## Further reading

- [System design](system-design.md): responsibilities, module boundaries,
  dependency rules, security boundaries, extensibility.
- [Data flow](data-flow.md): today's flows and the evidence pipeline.
- [Architecture decision records](decisions/): the reasoning behind the
  structure, including the event contract v1.0
  ([ADR-007](decisions/ADR-007-event-contract-v1-implementation.md)),
  authenticated ingestion
  ([ADR-008](decisions/ADR-008-authenticated-ingestion.md)), and the MQTT
  bridge ([ADR-009](decisions/ADR-009-mqtt-bridge.md)), and operator access and retention
  ([ADR-010](decisions/ADR-010-operator-access-and-retention.md)).
- [API and event contracts](../api/contracts.md).
- [Security baseline](../security/baseline.md).
- [Development guide](../development.md).
