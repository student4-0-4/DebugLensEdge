# System design

This document describes the responsibilities of each component, the module
boundaries between them, how those boundaries are enforced, and how planned
capabilities will plug in. Statements about planned behavior are marked as
such; everything else describes code that exists and is tested.

## Components and responsibilities

### Python SDK: `packages/python-sdk` (import `debuglens`)

**Responsibility.** The SDK is the standalone core of the platform. It will own
the event model, event construction and validation, redaction at the source,
local buffering, and exporters. Applications on devices and gateways embed it.

**Today.** The reference implementation of the event contract v1.0
([ADR-007](decisions/ADR-007-event-contract-v1-implementation.md)):

| Module            | Purpose                                                                          |
| ----------------- | -------------------------------------------------------------------------------- |
| `_events.py`      | `Event`, envelope parts, payloads, enumerations; validation on construction; `to_dict`/`to_json`; defensive `from_dict`/`from_json`. |
| `_validation.py`  | Field checks shared by construction and parsing; issue collection with JSON Pointer paths. |
| `_redaction.py`   | `Redactor`: deterministic removal of secrets and e-mail addresses.               |
| `_limits.py`      | Contract limits and patterns, compared with the schema by contract tests.        |
| `_ids.py`, `_time.py` | UUIDv7 event ids; RFC 3339 timestamps.                                       |
| `_errors.py`      | `EventValidationError`, `ValidationIssue`.                                       |
| `_batch.py`       | `encode_batch`/`decode_batch`: the batch format of `POST /api/v1/events`, shared by producers and the API. |
| `_transport.py`   | `HttpTransport` (standard-library `urllib`): sends one batch, classifies failures as `DeliveryError`s. |
| `_sender.py`      | `EventSender`: redaction on submit, batching, retries with backoff and jitter, optional background thread. |
| `_buffer.py`      | Where events wait: `MemoryBuffer` (the default, bounded) and `FileBuffer` (a SQLite file that survives restarts; imports `sqlite3` only when created, ADR-017). |

Everything public is re-exported from `debuglens` (`debuglens.__all__`).
Nothing is sent unless the application creates a transport; importing the SDK
never opens a connection. The SDK logs through the `debuglens` logger, which
has a `NullHandler`, so applications decide what is shown.

**Constraints (enforced).**

| Constraint                                   | Enforcement                                                                                |
| -------------------------------------------- | ------------------------------------------------------------------------------------------ |
| Zero runtime dependencies                    | `dependencies = []`; `scripts/verify_sdk_wheel.py` installs the wheel with `pip --no-index` |
| Never imports FastAPI, Pydantic, SQLAlchemy, database drivers, or the API | Ruff `banned-api` rules in `packages/python-sdk/pyproject.toml`                            |
| Importing performs no network access         | `packages/python-sdk/tests/test_isolation.py` blocks sockets during import                 |
| Python 3.11+                                 | `requires-python`, MyPy `python_version = "3.11"`, CI matrix 3.11 to 3.14                   |
| Typed public API                             | `py.typed` marker, MyPy strict                                                             |

**Planned.** A buffer that survives restarts of the producing process.

### API service: `apps/api` (import `debuglens_api`)

**Responsibility.** The HTTP boundary of an installation: it will receive
evidence, run analysis, and serve results to the dashboard.

**Today.**

| Module                     | Purpose                                                                                     |
| -------------------------- | ------------------------------------------------------------------------------------------- |
| `app.py`                   | `create_app(settings)` factory: routers, CORS, request logging, problem details, telemetry opt-out; loads the rule files, opens the store and the AI provider at startup, starts rule evaluation, correlation, retention, and the AI analysis worker, and creates the rate limiter. |
| `config.py`                | `Settings` (pydantic-settings): `DEBUGLENS_API_*` variables, validation, CORS rules; the names of prefixed variables that are not settings, for a warning. |
| `logging_config.py`        | Structured logging (JSON or console) to stdout; routes uvicorn logs; disables access log.   |
| `middleware.py`            | `RequestLoggingMiddleware`: one record per request without addresses or query strings; `ApiCorsMiddleware`: `GET` everywhere, `POST` only where AI analyses are requested. |
| `problems.py`              | RFC 9457 problem details for every error; never echoes input or internals.                  |
| `api/v1/router.py`         | Aggregates version 1 routers under `/api/v1`.                                               |
| `api/v1/health.py`         | `GET /api/v1/health/live` (liveness) and `GET /api/v1/health/ready` (checks the database).  |
| `api/v1/events.py`         | `POST /api/v1/events` (authenticated, rate-limited batch ingestion with per-event results), `GET /api/v1/events` (operators: filters, cursor pagination), and `POST /api/v1/events/validate` (stores nothing). |
| `api/v1/devices.py`, `api/v1/operators.py` | `GET /api/v1/devices` and `GET /api/v1/operators/me` (the operator's role and permissions) for operators. |
| `api/v1/audit_log.py`      | `GET /api/v1/audit-log` (filters, cursor pagination) for admins; read-only (ADR-016).      |
| `api/v1/rules.py`, `api/v1/findings.py` | `GET /api/v1/rules` (with the hypothesis rules), `GET /api/v1/findings` (filters, cursor pagination), and `GET /api/v1/findings/{finding_id}` (with evidence) for operators; read-only. |
| `api/v1/incidents.py`      | `GET /api/v1/incidents` (filters, cursor pagination), `GET /api/v1/incidents/{incident_id}` (findings, hypotheses, cited events, trace context; merged incidents answer as the one they joined), and `GET /api/v1/incidents/{incident_id}/capsule` (the Incident Capsule, streamed from a spooled temporary file) for operators; read-only (ADR-013, ADR-014). |
| `api/v1/analyses.py`       | `GET /api/v1/ai/provider`, `GET /api/v1/incidents/{incident_id}/analysis-request` (exactly what would be sent), `POST /api/v1/incidents/{incident_id}/analyses` (approved by the request's digest), and the analyses of an incident and one analysis, for operators (ADR-015). |
| `api/v1/integrations.py`   | `GET /api/v1/integrations` for operators: each integration's state from a database check, the ingestion counters, and the latest finished AI analysis; it contacts no provider or other system. |
| `api/v1/dependencies.py`   | Shared request dependencies: operator sign-in (`SignedInOperator`), `require_permission` (answers `403` and records the refusal), and storage access. |
| `devices.py`               | Device use cases: register, rotate, revoke, delete, authenticate; device ids follow the event contract; each change carries its audit entry. |
| `operators.py`             | Operator use cases: register with a role, rotate, revoke, set a role, authenticate (ADR-010, ADR-016); each change carries its audit entry. |
| `access.py`                | The roles and what each permits: the only place that maps roles to permissions (ADR-016).   |
| `audit.py`                 | Audit actors (operators, the host account of a command, retention) and how entries read as text and JSON. |
| `activity.py`              | `IngestionActivity`: in-memory counters of the ingestion requests this process accepted, per channel (the SDK, the MQTT bridge, other HTTP clients, OTLP), told apart by the `User-Agent`, which is neither logged nor stored. |
| `retention.py`             | Deletes expired events per kind, and expired audit entries, at startup and hourly, and records each run that deleted something (ADR-010, ADR-016). |
| `rules/model.py`           | Rules, conditions, the event fields that rules can test, and how they match an event (ADR-012); hypothesis rules that declare which rules' findings can cause others (ADR-013). |
| `rules/loader.py`          | Reads and validates rule files (TOML, rule format v1, `[[rules]]` and `[[hypotheses]]`) and reports every problem with its file and key. |
| `rules/engine.py`          | Evaluates queued events in batches through the storage ports, records matches, groups them into findings, queues new evidence for correlation, and runs as a background task. |
| `correlation/hypotheses.py` | Proposes an incident's root-cause hypotheses from its findings, traces, and the hypothesis rules: declared relations, trace order, time order (pure functions, ADR-013). |
| `correlation/engine.py`    | Correlates queued evidence in batches through the storage ports: records trace ids and parent events, groups related findings into incidents (merging incidents a finding relates), recomputes hypotheses, and runs as a background task. |
| `capsule/builder.py`       | Assembles an Incident Capsule's content from the store ports: the incident, its findings, hypotheses, evidence and trace events, and rule definitions, within the limits (ADR-014). |
| `capsule/verify.py`        | Checks a capsule that was handed over without trusting it (`debuglens-api capsule verify`): bounded reading without extraction, the capsule's shape, `SHA256SUMS`, and the manifest. |
| `capsule/writer.py`, `capsule/report.py` | Write the capsule's ZIP: the JSON documents (capsule format v1), the events byte for byte as stored, the static offline report (escaped, no scripts), and the SHA-256 checksums. |
| `ai/provider.py`           | The AI provider port (`AnalysisProvider`): builds a request body and sends it; where models run (`local`, `remote`). |
| `ai/ollama.py`, `ai/anthropic_provider.py` | The adapters: an Ollama server's chat API through the standard library, and Claude through Anthropic's SDK (the only module that imports it, optional `anthropic` extra). |
| `ai/factory.py`            | Opens the provider that the settings select, or none while AI analysis is off.              |
| `ai/brief.py`              | Assembles an incident's brief from the store ports: minimized, redacted with the SDK's default redactor, labeled, bounded (ADR-015). |
| `ai/answer.py`, `ai/request.py` | The instructions and the answer's JSON Schema, the checks of an answer and its citations, and the exact request with its SHA-256 digest. |
| `ai/worker.py`             | Sends approved requests one at a time as a background task, checks the answers, and records the outcomes; marks interrupted analyses as failed. |
| `security/tokens.py`       | Device tokens: generation, format check, SHA-256 hashing.                                   |
| `security/rate_limit.py`   | `TokenBucketLimiter`: per-device, in-process token buckets.                                 |
| `storage/base.py`          | Storage ports (`DeviceStore`, `OperatorStore`, `EventStore`, `FindingStore`, `IncidentStore`, `AnalysisStore`, `AuditStore`, `Store`, `RuleWork` for one evaluation step, and `CorrelationWork` for one correlation step), event, finding, incident, analysis, and audit records, roles, queries and pages, errors, and outcomes. Changing methods take the audit entry to write in the same transaction. |
| `storage/sqlite.py`        | `SqliteStore`: the SQLite adapter (the default), with schema migrations and idempotent event writes. |
| `storage/postgresql.py`    | `PostgresqlStore`: the PostgreSQL adapter (optional `postgresql` extra): the same behavior, a connection pool, migrations under an advisory lock, verified TLS for remote servers (ADR-011). |
| `storage/factory.py`       | Opens the store that the settings select, and describes where it keeps its data.            |
| `port_check.py`            | Checks, before uvicorn starts, that the server can bind its address and port, and explains a port in use, a reserved or privileged port, or a host that cannot be resolved. |
| `cli.py`, `__main__.py`    | `debuglens-api` command: runs uvicorn with the app factory (after checking the rule files and the port), manages devices (`devices add`, `list`, `rotate`, `revoke`, `delete`) and operators (`operators add --role`, `list`, `set-role`, `rotate`, `revoke`), shows the audit log (`audit list`, a table or JSON lines), and validates rule files (`rules check`). |

**Planned internal layering.** As capabilities arrive, the service will be
organized in layers with dependencies pointing inward:

```mermaid
flowchart TB
    http["HTTP layer<br/>routers, request/response models"]
    services["Application services<br/>use cases: ingest, query, analyze"]
    domain["Domain<br/>event model from the SDK, findings, hypotheses"]
    ports["Ports<br/>repository, rule source, AI provider interfaces"]
    adapters["Adapters<br/>SQLite and PostgreSQL, Ollama and Claude<br/>(implemented), MQTT bridge"]

    http --> services --> domain
    services --> ports
    adapters -. implements .-> ports
```

The HTTP layer never talks to storage directly, and adapters (databases,
brokers, AI providers) are replaceable implementations of ports. Phase 3 adds
the first port and adapter: routers and `devices.py` use the storage ports in
`storage/base.py`, which `SqliteStore` implements, and Phase 4b adds
`PostgresqlStore` behind the same ports; `storage/factory.py` opens the one
the settings select. Storage calls made while handling requests run in worker
threads, so a busy database does not stall the event loop. Phase 8 adds the AI
provider port in `ai/provider.py`, with an Ollama and a Claude adapter that
`ai/factory.py` opens when the settings select one; a provider call runs in a
daemon thread of its own, so that it neither blocks the event loop nor keeps
the process alive at shutdown. Phase 9 adds the `AuditStore` port: the storage
methods that change devices, operators, or analyses take the audit entry that
records the change and write both in one transaction.

### MQTT bridge: `apps/mqtt-bridge` (import `debuglens_mqtt_bridge`)

**Responsibility.** Brings events from devices that publish to an MQTT broker
into the installation, through the same ingestion endpoint as everyone else
([ADR-009](decisions/ADR-009-mqtt-bridge.md)). It is a separate process and a
plain HTTP client of the API.

**Today.**

| Module              | Purpose                                                                                   |
| ------------------- | ----------------------------------------------------------------------------------------- |
| `forwarder.py`      | `Forwarder`: classifies messages (topic, device, v1 event), batches per device, retries with backoff, and releases acknowledgements in arrival order. Independent of the MQTT client. |
| `mqtt.py`           | `MqttBridge`: paho-mqtt client (QoS 1, persistent session, manual acknowledgements, TLS, credentials) and the main loop. |
| `tokens.py`         | Reads and validates the TOML token file (device id to token).                            |
| `config.py`         | `BridgeSettings` (pydantic-settings): `DEBUGLENS_BRIDGE_*` variables and their validation. |
| `logging_config.py` | The API's log formats (JSON or console) for the bridge.                                   |
| `cli.py`, `__main__.py` | `debuglens-mqtt-bridge` command: validates the configuration and token file, then runs until SIGINT or SIGTERM. |

**Constraints (enforced).** The bridge never imports `debuglens_api`, FastAPI,
Starlette, uvicorn, `sqlite3`, or psycopg (Ruff `banned-api` rules in its
`pyproject.toml`): it reaches the API over HTTP only, with the SDK's
`HttpTransport`.

### Web dashboard: `apps/dashboard`

**Responsibility.** The operator's view of an installation. It only talks to
the API over HTTP and never to storage or devices.

**Today.** Application shell (sidebar, top bar with sign-in state, skip link),
eleven routes (Overview, Devices, Events, Findings, Incidents, an incident,
Rules, Integrations, Audit log, Settings, Sign in) plus not-found and error
pages, and a live API connection monitor.
Operators sign in with an operator token, which is checked with
`GET /api/v1/operators/me` and kept in the tab's session storage only
([ADR-010](decisions/ADR-010-operator-access-and-retention.md)). The Devices
page lists registered devices and the Events page stored events, with filters
and "Load more". The Rules page describes each loaded rule in words, and the
Findings page lists findings with filters, "Load more", and each finding's
evidence on request ([ADR-012](decisions/ADR-012-detection-rules.md)). The
Incidents page lists incidents with filters and "Load more"; an incident's page
exports it as an Incident Capsule
([ADR-014](decisions/ADR-014-incident-capsule.md)) and
shows its hypotheses in words with their cited evidence, its findings, and the
events of its traces ([ADR-013](decisions/ADR-013-correlation-and-hypotheses.md)).
The Integrations page shows the state of each integration from
`GET /api/v1/integrations`, with the reason in words and the traffic counted
since the API started; a state comes from a check or from observed traffic,
never from configuration alone.
These pages ask visitors who are not signed in to sign in, and a `401` signs
the operator out. Empty lists say what they do and do not mean (an empty
incident list is not an all-clear); the dashboard never displays fabricated
data, and it renders event content as text only.

| Directory                | Contents                                                                         |
| ------------------------ | -------------------------------------------------------------------------------- |
| `src/app/`               | Root component, route table, navigation metadata.                                |
| `src/features/api-health/` | Framework-agnostic health client and monitor, React provider, status views.   |
| `src/features/operator-session/` | Operator session store (tab session storage), query client with runtime validation, React provider, request hook, sign-in guard, top-bar status, stored-event and finding items. |
| `src/features/rules/`    | Describes rule conditions, thresholds, and hypothesis rules in words (framework-independent). |
| `src/features/incidents/` | Describes incidents and hypotheses in words (framework-independent), and exports Incident Capsules (for roles that may). |
| `src/features/audit-log/` | Describes audit entries in words (framework-independent).                       |
| `src/components/layout/` | Shell, sidebar (fixed column or modal drawer), top bar, brand.                   |
| `src/components/ui/`     | Reusable primitives: panel, status badge, empty, loading, and error states, button. |
| `src/pages/`             | One component per route.                                                         |
| `src/lib/`               | Configuration, formatting, small utilities.                                      |
| `src/styles/index.css`   | Tailwind CSS entry point and design tokens.                                      |
| `e2e/`                   | Playwright end-to-end tests against the real API, started with the dashboard by `playwright.config.ts`. |

**API connection states.** `ApiHealthMonitor` polls the liveness endpoint every
10 s (5 s timeout) while the page is visible and classifies each result:

| State          | Meaning                                                        | Color    |
| -------------- | -------------------------------------------------------------- | -------- |
| `connecting`   | No result yet (first check, or a manual re-check after a failure) | Blue     |
| `connected`    | Valid health payload received                                  | Green    |
| `disconnected` | API unreachable: network error, CORS denial, or timeout        | Red      |
| `error`        | API reached but answered unexpectedly (HTTP error, bad payload) | Amber    |

Background re-checks never flip a connected dashboard to `connecting`, so the
status does not flicker. The header indicator is the single live region that
announces changes to assistive technology.

**Design tokens.** `src/styles/index.css` disables Tailwind's default palette
and defines the only colors the UI may use: navy and graphite surfaces, blue and
cyan accents, and status colors (green healthy, amber warning, red critical).
Text colors meet WCAG AA contrast on every surface. Fonts are local system
fonts; the dashboard loads nothing from the Internet.

### Contracts: `schemas/` and `docs/api/`

Language-neutral contracts shared by all components: the HTTP API contract and
the versioned event schema. They are the only coupling between components that
does not go through code. See [contracts](../api/contracts.md).

## Module boundaries and dependency rules

```mermaid
flowchart LR
    dashboard["apps/dashboard"]
    api["apps/api"]
    bridge["apps/mqtt-bridge"]
    sdk["packages/python-sdk"]
    schemas["schemas/ (contracts)"]

    dashboard -- "HTTP only" --> api
    bridge -- "HTTP only" --> api
    api -- "imports the event model" --> sdk
    bridge -- "imports the event model<br/>and HttpTransport" --> sdk
    sdk -. "reference implementation of" .-> schemas
```

1. **The SDK depends on nothing** in this repository and on no third-party
   package. It must stay importable on a bare interpreter.
2. **The API depends on the SDK**, never the reverse. It declares
   `debuglens` as a dependency (a uv workspace source during development) and
   validates events with the SDK's model instead of reimplementing the
   contract.
3. **The dashboard depends on the API's HTTP contract only.** It shares no code
   with the Python projects.
4. **The MQTT bridge depends on the SDK and on the API's HTTP contract**, never
   on the API package or its storage.
5. **Contracts change deliberately.** Changes to `schemas/`, to API response
   shapes, or to `debuglens.__all__` are reviewed as contract changes
   ([contracts](../api/contracts.md)); contract tests keep the schema and the
   SDK in sync.

## Configuration

- **API:** environment variables with the `DEBUGLENS_API_` prefix, or a `.env`
  file in the working directory, validated by Pydantic at startup. Invalid
  configuration stops the process with a message naming each offending variable
  (values are not echoed). Every variable is documented in `.env.example`, and
  a repository test fails when a setting is undocumented.
- **MQTT bridge:** the same mechanism with the `DEBUGLENS_BRIDGE_` prefix, plus
  the TOML token file named by `DEBUGLENS_BRIDGE_TOKENS_FILE`. Invalid settings
  or token files stop the bridge with messages that never contain tokens or
  passwords.
- **Dashboard:** `VITE_DEBUGLENS_API_BASE_URL`, read at build time from the
  repository-root `.env` (Vite `envDir`). Defaults: `http://127.0.0.1:8000` for
  the dev server, same origin for production builds. Invalid values fall back to
  the default and are reported on the Settings page.

Environment-dependent defaults: in `development`, CORS allows the Vite dev
server origins and the interactive API docs are served; in `production`, both
are off unless configured explicitly.

## Logging and observability

- Logs go to standard output, one record per line: JSON by default, readable
  text with `DEBUGLENS_API_LOG_FORMAT=console`.
- Each HTTP request yields one `request completed` record with method, path,
  status code, and duration. Client addresses, query strings, headers, and
  bodies are never logged. uvicorn's access log, which records addresses and
  query strings, is disabled unconditionally (verified by an end-to-end test
  against a real server process).
- The MQTT bridge logs in the same formats (`DEBUGLENS_BRIDGE_LOG_FORMAT`):
  connection changes, one `events forwarded` record per batch with the device
  id and counts, and dropped messages, throttled to one record per reason and
  minute. Payloads, tokens, and passwords are never logged.
- FastAPI's built-in OpenTelemetry instrumentation is switched off explicitly,
  including environment-driven exporter auto-configuration. No telemetry SDK or
  exporter is installed (tested). Exporting observability data, if it is ever
  added, will be an explicit opt-in setting.

## Security boundaries

```mermaid
flowchart LR
    subgraph untrusted ["Untrusted input"]
        devices["Devices and their payloads"]
        browsers["Browsers on other origins"]
    end

    broker["MQTT broker<br/>(operator-run; its ACLs bind<br/>devices to their topics)"]

    subgraph installation ["Operator-controlled installation"]
        bridge["MQTT bridge<br/>holds device tokens"]
        api["API process<br/>validates every input"]
        storage[("Database<br/>(SQLite file, or PostgreSQL)")]
        dash["Dashboard bundle"]
    end

    subgraph external ["External services (opt-in only)"]
        aiProvider["Remote AI provider<br/>(Anthropic, opt-in)"]
    end

    devices -- "event batches: device token,<br/>rate limit, schema and size checks" --> api
    devices -- "v1 events over MQTT" --> broker
    broker -- "TLS (remote brokers)" --> bridge
    bridge -- "same checks as devices" --> api
    browsers -- "CORS allowlist,<br/>no credentials" --> api
    dash -- "same origin or<br/>allowlisted origin" --> api
    api -- "verified TLS to a<br/>remote PostgreSQL" --> storage
    api -. "redacted, minimized brief,<br/>approved per request" .-> aiProvider
    api -. "same brief" .-> ollama["Ollama server<br/>(operator-run, optional)"]
```

- Everything arriving from devices or browsers is untrusted and validated at the
  API boundary. Event payloads are data and are never executed. The endpoints
  that accept a body bound it (64 KiB for validation, 1 MiB for ingestion)
  before reading it completely and parse it with the SDK's hardened parser.
- Rule files are configuration written by operators on the API host. They are
  parsed as TOML data, bounded in size and number, and never executed; their
  conditions use no regular expressions, so hostile event text cannot make
  matching slow. Rules run after storage, in the background, and cannot slow
  down or fail ingestion ([ADR-012](decisions/ADR-012-detection-rules.md)).
- Correlation reads only stored data: trace ids and parent event ids are taken
  from stored documents and checked against their formats, the work per step
  is bounded (100 queued evidence events, at most 200 findings and 20 traces
  analyzed per incident), and incidents and hypotheses are read-only over HTTP
  and advisory ([ADR-013](decisions/ADR-013-correlation-and-hypotheses.md)).
- An Incident Capsule deliberately takes event content out of the
  installation's access control: only responders and admins can export one,
  every export is recorded in the audit log, its size is bounded, and its report is a static page
  (escaped content, no scripts, a Content Security Policy that allows only its
  inline styles) ([ADR-014](decisions/ADR-014-incident-capsule.md)).
- Ingestion is authenticated per device: tokens are stored only as hashes,
  every event must name the authenticated device, and each device has its own
  rate limit ([ADR-008](decisions/ADR-008-authenticated-ingestion.md)).
- Stored data is readable over HTTP only with an operator token. Operator and
  device tokens are separate and never accepted in place of each other
  ([ADR-010](decisions/ADR-010-operator-access-and-retention.md)). Every role
  reads every device's data; exporting capsules and requesting AI analyses need
  the responder or admin role, and reading the audit log the admin role
  ([ADR-016](decisions/ADR-016-operator-roles-and-audit-log.md)).
- The audit log is append-only: administration, deletions, exports, AI
  requests, and refusals are recorded with each change, never with tokens or
  event content, and only retention deletes entries.
- The API binds to the loopback interface by default and speaks plain HTTP.
  Device and operator tokens are bearer credentials, so the API must not be
  exposed beyond trusted networks except through a TLS-terminating reverse
  proxy.
- Browser access is restricted by an explicit CORS allowlist. Wildcards are
  rejected and credentials (cookies) are not allowed. Browsers may use `GET`
  with the `Authorization` header everywhere, and `POST` with `Content-Type`
  only to request an AI analysis
  (`/api/v1/incidents/{incident_id}/analyses`).
- A PostgreSQL server on another machine is reached over TLS that verifies its
  certificate unless an operator explicitly allows otherwise; the database
  password is never part of the URL and never logged
  ([ADR-011](decisions/ADR-011-postgresql-storage.md)).
- The MQTT bridge decides from the topic which device a message belongs to, so
  the broker's access control is part of the boundary: each device may publish
  only to its own topic ([ADR-009](decisions/ADR-009-mqtt-bridge.md)). The
  bridge's token file holds every served device's token.
- Remote AI providers form a separate trust zone that is unreachable unless an
  operator enables it ([ADR-005](decisions/ADR-005-optional-ai.md)). Even then,
  nothing is sent until an operator reviews the exact request and approves it
  by its digest; the brief is minimized and redacted, and the answer is
  checked, shown as text, and only advises
  ([ADR-015](decisions/ADR-015-ai-incident-analysis.md)). Event content is
  untrusted input to the model too: it may try to steer the answer, which is why
  citations are checked and nothing acts on an analysis.

The full list of controls is in the [security baseline](../security/baseline.md).

## Extensibility

Planned extension points, each behind an interface so that the core stays
small:

| Extension point     | Planned mechanism                                                                   |
| ------------------- | ----------------------------------------------------------------------------------- |
| Evidence sources    | Ingestion adapters producing v1 events: HTTP batches and the MQTT bridge are implemented; syslog and payload mappings may follow. |
| Event kinds         | New kinds are added to the versioned contract, then implemented in the SDK.         |
| Detection rules     | Implemented: TOML rule files in the versioned rule format v1, evaluated locally (ADR-012), including hypothesis rules that declare which findings can cause others (ADR-013). New keys, fields, and operators are additive; anything else is a new format version. Rules are data, never executable code. |
| Storage backends    | Storage ports (`DeviceStore`, `OperatorStore`, `EventStore`, `FindingStore`, `IncidentStore`); SQLite and PostgreSQL are implemented (ADR-011). |
| SDK transports      | The `Transport` protocol; `HttpTransport` is implemented.                           |
| AI providers        | Implemented: the `AnalysisProvider` port with an Ollama (local) and a Claude (remote) adapter, disabled by default (ADR-015). Further adapters, such as the chat-completions API of other local servers, implement the same port. |
| Dashboard features  | One directory per feature under `src/features/`, consuming versioned API endpoints. |

## Testing strategy

| Level                  | Tooling                                    | Examples                                                    |
| ---------------------- | ------------------------------------------ | ----------------------------------------------------------- |
| Unit (Python)          | Pytest                                     | Settings validation, formatters, CLI argument handling; rule matching (every field and operator, absent values, mixed types, severity order) and rule file validation (every error, every file, hypothesis rules and their references); hypotheses (each basis, delays, ranking, limits, stored form); capsules (assembly on both backends, limits, ZIP layout and checksums, events as stored, report wording and escaping); AI analysis (settings, the brief on both backends: labels, redaction, essentials, limits; the output schema and every answer check; the worker: outcomes, configuration changes, stale and cancelled analyses). |
| HTTP (API)             | FastAPI `TestClient`                       | Health and readiness contracts, CORS policy, OpenAPI exposure; ingestion authentication, rate limits, partial acceptance, idempotency; operator authentication, query filters, cursor pagination, retention at startup; rules, findings, and incidents endpoints, findings created by the background evaluator after ingestion, merged incidents; capsule export (headers, logging, unknown incidents, no capsule without its audit entry); AI analysis (review, approval by digest, refusals, the background worker against a stand-in Ollama, restarts with AI off or another model); CORS `POST` only where AI analyses are requested; roles (what each role may do, `403` and its recorded refusal, a changed role on the next request), and the audit log endpoint (shape, filters, paging, invalid queries). |
| Storage (API)          | Pytest with temporary SQLite databases and a PostgreSQL test database (a throwaway local cluster or a server; skipped without one) | The same behavior tests on both backends: duplicates and conflicts, rollback, concurrent writers, byte-order listings, queries and paging, retention; rule evaluation (grouping, thresholds, late events, atomic batches, cascading deletes); correlation (device and time, traces and parents across devices, merges and aliases, trace context, device deletion, expired evidence); AI analyses (limits and refusals, claims, stale analyses, merges, deletion with devices and by retention); roles and the audit log (every change recorded in its transaction, nothing recorded for failed changes, filters and paging, retention, sequence numbers never reused, updates refused by the database, operators from before roles becoming admins); SQLite migrations and files; PostgreSQL TLS rules, schema versions, concurrent migrations, time zones, replaced connections. |
| Process (API)          | Real `debuglens-api` subprocesses          | Logs contain no client addresses or query strings; devices registered with the CLI deliver events with the SDK exactly once, and logs contain no tokens or event content; the same on PostgreSQL; with example rules, failed logins become a finding, and the example overheating story becomes an incident with declared and trace hypotheses, whose exported capsule's checksums match its files; with a stand-in Ollama, the story's approved request is sent byte for byte and its checked analysis is served, with no answer content in the logs; `debuglens-api audit list --json` shows the CLI registrations and the capsule export, without tokens. |
| Unit (MQTT bridge)     | Pytest with fake transports and clocks     | Message classification, batching limits, retries and backoff, acknowledgement order, reconnects, throttled logs. |
| MQTT (bridge)          | Real paho client against a minimal MQTT 3.1.1 test broker | Persistent QoS 1 session, acknowledgements only after delivery, redelivery after lost connections, in-flight window, credentials, TLS verification. |
| Process (bridge)       | Real API and bridge subprocesses, test broker, paho publisher | Events published by a device are stored once; invalid and unknown-device messages are dropped; logs contain no tokens or event content. |
| Packaging              | `scripts/verify_sdk_wheel.py`              | Clean-venv install of the SDK wheel with `--no-index`.      |
| Contracts              | Pytest with `jsonschema`                   | Schema validity; SDK and schema agree on limits, enumerations, patterns, examples, SDK output, and invalid documents; the rules schema and the rule loader agree on keys, fields, operators, limits, patterns, example rule files, and valid and invalid documents, hypothesis rules included; the capsule schema and the capsule writer agree on the manifest, documents, files, and event lines. |
| Unit (SDK)             | Pytest                                     | Construction rules, hostile JSON, redaction, UUIDv7, timestamps; buffers: restarts, a crashed producer process, batches in flight at a crash, limits, unreadable documents, foreign and newer files left unchanged, one process per file, sync modes. |
| Repository hygiene     | Pytest                                     | `.env.example` completeness, license copies, no tracked secrets. |
| AI providers (API)     | Pytest against a local stand-in HTTP server (`ai_testing.py`) | The exact bodies sent to Ollama and to Anthropic's Messages API, their headers and credentials, error mapping, timeouts, refusals, redirects and environment proxies ignored, capped SDK loggers, and the Anthropic SDK imported only when selected. |
| Unit (TypeScript)      | Vitest                                     | Health client classification, monitor state machine, config; session store, query client and payload validation (AI payloads, roles, audit entries, and refusals included), event summaries; rule, hypothesis, AI analysis, and audit entry descriptions in words; file downloads. |
| Integration (frontend) | Vitest, Testing Library, user-event        | Routing, focus management, connection states, empty states; sign-in and sign-out, device table, event list with filters and "Load more", signing out on `401`; rules and hypothesis rules in words, findings with filters, "Load more", and evidence; incidents with filters and "Load more", hypotheses in words, trace context, merged incidents, capsule export; AI analysis off and on, review before sending, a remote provider's warning, refusals, completed and failed analyses with citations and escaping, following an analysis until it ends, the request that was sent; controls that follow the role, a refusal that makes the dashboard read the role again, sessions from before roles; the audit log for admins only, with filters, "Load older entries", and escaping. |

## Technology choices

| Concern                 | Choice                                   | Notes                                                        |
| ----------------------- | ---------------------------------------- | ------------------------------------------------------------ |
| Python packaging        | uv workspace, Hatchling build backend    | One lockfile (`uv.lock`); each project builds on its own.    |
| Python quality          | Ruff (lint and format), MyPy (strict), Pytest |                                                         |
| HTTP API                | FastAPI, Pydantic v2, pydantic-settings, uvicorn |                                                      |
| Storage                 | SQLite through the standard library's `sqlite3` (default); PostgreSQL through psycopg 3 and psycopg-pool (optional extra) | SQLite: WAL journal, `synchronous=FULL`. PostgreSQL: pool of up to 10 connections, verified TLS for remote servers (ADR-011). |
| MQTT                    | paho-mqtt 2 (Eclipse) in the bridge only | MQTT 3.1.1, manual acknowledgements; the SDK and the API have no MQTT dependency. |
| Frontend packaging      | pnpm workspace                           | Lockfile `pnpm-lock.yaml`; minimum release age enforced.     |
| Frontend                | React 19, TypeScript 6 (strict), Vite 8, React Router 8, Tailwind CSS 4 | TypeScript 6.0 because typescript-eslint does not support 7.x yet. |
| Frontend quality        | ESLint 10 (type-aware), Prettier, Vitest, Testing Library | Accessibility rules via `eslint-plugin-jsx-a11y-x`. |
| CI                      | GitHub Actions pinned to commit SHAs     | Separate Python and frontend workflows.                      |
