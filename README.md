# DebugLens Edge

**Open-source, local-first IoT diagnostics and security intelligence.**

DebugLens Edge (working title) helps developers and operators understand what
is going wrong on IoT devices and why, by correlating telemetry, application
logs, and security-relevant events into **evidence-backed incident
hypotheses**. It runs entirely on infrastructure you control. AI assistance is
optional and never required.

> **Project status: Phase 11, release readiness (in progress).**
> DebugLens Edge collects events from registered devices, over HTTP or through
> an MQTT broker, and log records from applications that use OpenTelemetry
> (OTLP/HTTP), stores them in SQLite or PostgreSQL on infrastructure you
> control, turns them into findings with detection rules that you write and with
> statistical anomaly detectors that learn each device's normal readings, groups
> related findings into incidents with deterministic root-cause hypotheses that
> cite their evidence, shows devices, events, rules, findings, and incidents to
> signed-in operators, and exports an incident as an Incident Capsule: a ZIP
> file with its evidence and a report for offline review. It provides a stable
> event contract (v1.0), a Python SDK that builds, validates, redacts, and
> delivers events, an API that authenticates devices and operators, stores each
> event once, evaluates rule files and correlates findings locally, and deletes
> expired events when configured, an MQTT bridge, and a dashboard. Optionally,
> and only when an operator asks after reviewing what is sent, a local Ollama
> model or Claude summarizes an incident and ranks its hypotheses, citing the
> evidence; AI analysis is off unless configured. Operators have roles: viewers
> read, responders also export capsules and request AI analyses, and admins also
> read the audit log, which records administration, deletions, what left the
> installation, and requests refused for a role. On request, the SDK keeps
> undelivered events in a file, so that they survive restarts of the device's
> process.
> See [Current status](#current-status) and the [roadmap](ROADMAP.md).
>
> **New here?** The [user guide](docs/user-guide.md) goes from installation to a
> first incident in about ten minutes, with PowerShell commands that were run
> before the release; see also the [Windows guide](docs/windows.md) and
> [troubleshooting](docs/troubleshooting.md).

## The problem

When an IoT device misbehaves, the evidence is scattered: sensor readings in
one place, application logs in another, authentication failures and network
anomalies somewhere else, often on devices with intermittent connectivity.
Diagnosing an incident means correlating these sources by hand, under time
pressure, and the conclusions are rarely traceable to evidence.

Existing tools tend to require a cloud service (sending sensitive operational
data to a third party), cover only one kind of signal, or present conclusions
without the evidence behind them.

## The approach

- **Evidence-based diagnostics.** Telemetry, logs, and security events share one
  versioned event model so they can be correlated. Every hypothesis cites the
  events it is derived from.
- **SDK first.** A standalone, dependency-free Python SDK is the core of the
  platform and useful on its own.
- **Local-first and private.** Everything runs on your gateway, server, or
  workstation. Nothing leaves the installation unless you configure it to.
- **Optional AI.** Deterministic rules and correlation work without AI. An
  AI provider (a local Ollama model, or Claude) can summarize an incident and
  rank its hypotheses, citing evidence. It is off by default, sees only a
  redacted brief that an operator reviews first, and only advises.
- **Defensive only.** DebugLens Edge observes. It does not scan networks, send
  commands to devices, or change systems automatically.

## Architecture

```mermaid
flowchart LR
    app["IoT application + DebugLens SDK"] -- "event batches<br/>(device token)" --> api["DebugLens API<br/>(FastAPI)"]
    device["MQTT device"] -- "v1 events" --> broker["MQTT broker"]
    broker --> bridge["MQTT bridge"]
    bridge -- "event batches<br/>(device tokens)" --> api
    otel["Application with OpenTelemetry"] -- "OTLP/HTTP logs<br/>(device token)" --> api
    api --> store[("Event store<br/>SQLite or PostgreSQL")]
    rules["Detection rules<br/>(TOML rule files)"] --> api
    api --> findings[("Findings")]
    findings --> incidents[("Incidents and<br/>hypotheses")]
    incidents --> capsule["Incident Capsule<br/>(ZIP export)"]
    incidents -. "on request,<br/>redacted brief" .-> ai["Optional AI analysis<br/>(Ollama or Claude)"]
    dashboard["Web dashboard<br/>(React)"] -- "HTTP /api/v1" --> api
```

| Component       | Path                   | Description                                                              |
| --------------- | ---------------------- | ------------------------------------------------------------------------ |
| Python SDK      | `packages/python-sdk/` | Standalone package `debuglens`: event model, validation, JSON, redaction, buffered delivery with retries, optionally across restarts. Zero runtime dependencies, typed. |
| API service     | `apps/api/`            | FastAPI service `debuglens-api`: health and readiness, authenticated event ingestion into SQLite or PostgreSQL, OpenTelemetry log ingestion over OTLP/HTTP, detection rules that turn stored events into findings, correlation of findings into incidents with root-cause hypotheses, Incident Capsule export, a read-only query API for operators, retention, device, operator, and rule-check commands, problem details, configuration, logging. |
| MQTT bridge     | `apps/mqtt-bridge/`    | Service `debuglens-mqtt-bridge`: forwards v1 events from an MQTT broker to the API with each device's token, at least once. |
| Simulator       | `apps/simulator/`      | Tool `debuglens-simulator`: seeded simulated devices that send telemetry, logs, and security events with the SDK, and a story that produces one realistic incident. |
| Dashboard       | `apps/dashboard/`      | React + TypeScript dashboard: live API connection state, operator sign-in, devices, stored events, rules, findings with their evidence, and incidents with hypotheses, trace context, and capsule export. |
| Contracts       | `schemas/`, `docs/api/` | Versioned HTTP API, event contract v1.0, rule format v1, and Incident Capsule format v1. |

Read more in the [architecture overview](docs/architecture/overview.md), the
[system design](docs/architecture/system-design.md), the
[data flow](docs/architecture/data-flow.md), and the
[architecture decision records](docs/architecture/decisions/).

## Technology stack

| Area       | Technologies                                                                          |
| ---------- | ------------------------------------------------------------------------------------- |
| SDK        | Python 3.11+, standard library only, Hatchling                                        |
| API        | Python 3.11+, FastAPI, Pydantic v2, pydantic-settings, uvicorn, SQLite; optionally PostgreSQL (psycopg 3) |
| MQTT bridge | Python 3.11+, paho-mqtt, pydantic-settings                                           |
| Dashboard  | React 19, TypeScript 6 (strict), Vite 8, React Router 8, Tailwind CSS 4, lucide-react |
| Quality    | Ruff, MyPy (strict), Pytest; ESLint 10, Prettier, Vitest, Testing Library             |
| Tooling    | uv (Python workspace), pnpm (frontend workspace), GitHub Actions, Dependabot, pre-commit |

## Current status

| Capability                                   | Status                          |
| -------------------------------------------- | ------------------------------- |
| Event contract v1.0 (JSON Schema, normative rules, examples) | Implemented (stable) |
| SDK event model: build, validate, serialize, parse, redact events | Implemented |
| API liveness endpoint `GET /api/v1/health/live` | Implemented                  |
| API event validation `POST /api/v1/events/validate` (stores nothing) | Implemented |
| Event ingestion `POST /api/v1/events`: batches, once per event id, per-event results | Implemented |
| Device registration and per-device tokens (`debuglens-api devices`), per-device rate limits | Implemented |
| Local event storage (SQLite)                 | Implemented                     |
| SDK delivery: `HttpTransport`, `EventSender` (buffer, retries, redaction) | Implemented |
| SDK file buffer: undelivered events kept in a SQLite file across restarts and crashes (`FileBuffer`, opt-in) | Implemented |
| Device simulator `debuglens-simulator` (seeded scenarios, many devices, graceful stop, an incident story); see [apps/simulator](apps/simulator/README.md) | Implemented |
| OpenTelemetry log ingestion `POST /api/v1/otlp/v1/logs` (OTLP/HTTP, Protobuf or JSON, device tokens); see the [OpenTelemetry guide](docs/opentelemetry.md) | Implemented (logs only; no gRPC, traces, or metrics) |
| RFC 9457 problem details, configuration, CORS allowlist, structured logging | Implemented |
| Dashboard shell, navigation, live API connection state | Implemented             |
| MQTT bridge `debuglens-mqtt-bridge` (v1 events, per-device tokens, at-least-once) | Implemented |
| Operator tokens (`debuglens-api operators`) and the read-only query API (`/api/v1/devices`, `/api/v1/events`) | Implemented |
| Devices and stored events in the dashboard, after operator sign-in | Implemented |
| Readiness probe `GET /api/v1/health/ready` (database) | Implemented            |
| Retention per event kind (off unless configured), `debuglens-api devices delete` | Implemented |
| PostgreSQL storage instead of SQLite (`DEBUGLENS_API_POSTGRESQL_URL`, optional extra `debuglens-api[postgresql]`) | Implemented |
| Detection rules: TOML rule files, findings with evidence, `debuglens-api rules check` | Implemented |
| Statistical anomaly detection: per-device baselines of a telemetry metric (rolling median and MAD, or EWMA), anomaly findings with their numbers and an explanation, never more severe than warning | Implemented |
| Correlation: incidents by device, time, and trace context, with deterministic root-cause hypotheses (declared relations, trace order, time order) | Implemented |
| Incident Capsule: one incident as a ZIP file (JSON documents, events as stored, offline report, SHA-256 checksums), exported from the dashboard or the API | Implemented |
| Optional AI analysis: a summary and a ranking of an incident's hypotheses by a local Ollama model or Claude, citing evidence, after an operator reviews the redacted request (`DEBUGLENS_API_AI_PROVIDER`, off by default) | Implemented |
| Integration status: the state of the database, HTTP ingestion, the SDK, the MQTT bridge, OpenTelemetry, and AI analysis, from a check and the traffic the API accepted since it started, never from configuration alone (`GET /api/v1/integrations`, the dashboard's Integrations page) | Implemented |
| Operator roles (viewer, responder, admin) and an append-only audit log of administration, deletions, capsule exports, AI analysis requests, and refusals (`debuglens-api audit list`, `GET /api/v1/audit-log`, the dashboard's Audit log page) | Implemented. **Every role reads all stored data, and the API has no built-in TLS: do not expose it beyond trusted networks without a TLS-terminating reverse proxy.** |

The Devices, Events, Findings, Incidents, Rules, and Integrations pages show stored data to
signed-in operators only, and say what an empty list does and does not mean (no
incidents is not an all-clear). The Audit log page is for admins. The dashboard
never displays sample or fabricated data.

## Installation

Prerequisites: Git, [uv](https://docs.astral.sh/uv/) 0.13+, Python 3.11+ (uv
can install it), Node.js 24 LTS (22.22.2+ also works), and pnpm 12.23
(`corepack enable` or `npm install --global pnpm@12.23.0`).

```bash
git clone https://github.com/student4-0-4/DebugLensEdge.git debuglens-edge
cd debuglens-edge
uv sync --all-packages
pnpm install
```

The SDK is not on PyPI yet. To use it in another project, build and install
the wheel:

```bash
uv build --package debuglens --out-dir dist/sdk
python -m pip install dist/sdk/debuglens-0.1.0-py3-none-any.whl
python -c "import debuglens; print(debuglens.__version__)"
```

Building an event with the SDK:

```python
from debuglens import Event, Redactor, Source, TelemetryPayload

event = Event(
    name="sensor.temperature",
    source=Source(device_id="greenhouse-node-07"),
    payload=TelemetryPayload(metric="temperature", value=21.7, unit="Cel"),
)
print(Redactor().redact(event).to_json())
```

To send events, register the device on the API host
(`uv run debuglens-api devices add greenhouse-node-07` prints its token once)
and deliver them with the SDK:

```python
from debuglens import EventSender, HttpTransport

sender = EventSender(HttpTransport("http://127.0.0.1:8000", token))
sender.submit(event)  # redacted, buffered, sent in batches with retries
sender.close()  # final delivery attempt
```

See the [SDK guide](packages/python-sdk/README.md),
[`examples/sdk/create_events.py`](examples/sdk/create_events.py), and
[`examples/sdk/send_events.py`](examples/sdk/send_events.py).

### With Docker Compose

`docker-compose.yml` runs the API on PostgreSQL with the dashboard in front
(and optionally an MQTT broker with the bridge), on this machine's loopback
interface:

```bash
cp .env.docker.example .env     # then set POSTGRES_PASSWORD in .env
docker compose up --build --detach
docker compose exec api debuglens-api operators add alice --role admin
```

The [Docker guide](docs/docker.md) covers settings, the MQTT profile, TLS,
backups, and upgrades. Building the images and running the Compose file have
not been verified with Docker for this release yet (see the guide).

## Development

Run the API and the dashboard in two terminals:

```bash
uv run debuglens-api     # http://127.0.0.1:8000
pnpm dev                 # http://localhost:5173
```

Devices that publish to an MQTT broker reach the API through the bridge
(`uv run debuglens-mqtt-bridge`, see the [bridge README](apps/mqtt-bridge/README.md)).
To see stored devices and events in the dashboard, create an operator token
with `uv run debuglens-api operators add <name>` and paste it on the dashboard's
sign-in page. New operators are viewers; add `--role responder` to let them
export capsules and request AI analyses, or `--role admin` to also let them read
the audit log (`debuglens-api operators set-role` changes it later). The API keeps its data in a SQLite file under `data/`; to use a
PostgreSQL database instead, set `DEBUGLENS_API_POSTGRESQL_URL` (see the
[API README](apps/api/README.md)). To get findings and incidents, copy rule
files from [`examples/rules/`](examples/rules/) into a directory, check them
with `uv run debuglens-api rules check <directory>`, and point
`DEBUGLENS_API_RULES_DIR` at it; [`examples/README.md`](examples/README.md)
shows how to try them with the example scripts.

Run the quality checks (one command per line, so they work in PowerShell and
POSIX shells alike):

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run --directory packages/python-sdk mypy
uv run --directory apps/api mypy
uv run pytest
pnpm check               # Prettier, ESLint, TypeScript, Vitest, production build
pnpm test:e2e            # Playwright: the dashboard against the real API (installed Edge)
```

The PostgreSQL storage tests need a PostgreSQL server and are skipped without
one. The [development guide](docs/development.md) explains how to run them, and
covers every command, the configuration variables (all optional, documented in
[`.env.example`](.env.example)), and troubleshooting.

## Roadmap

1. **Foundation** (done): architecture, repository, SDK package, API and
   dashboard skeletons, CI.
2. **Core library and event model** (done): event contract v1.0, SDK event
   model with validation and redaction, API event validation.
3. **Ingestion** (done): authenticated batch ingestion, per-device tokens and
   rate limits, SQLite storage, SDK delivery; **3b. MQTT bridge** (done).
4. **Operator access and retention** (done): operator tokens, query API,
   readiness, retention, devices and events in the dashboard; **4b.
   PostgreSQL** (done): optional PostgreSQL storage.
5. **Detection rules** (done), 6. **Correlation and incident hypotheses**
   (done), 7. **Incident Capsule** (done), 8. **Optional AI analysis** (done),
   9. **Operator roles and audit log** (done), 10. **Restart-safe SDK buffer**
   (done).
11. **Release readiness** (in progress): OpenTelemetry log ingestion (done),
    statistical anomaly detection (done), container images and Docker Compose
    (written; not yet verified with Docker), a device simulator (done).

Details and non-goals are in [ROADMAP.md](ROADMAP.md).

## Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) and
the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues privately as
described in [SECURITY.md](SECURITY.md), never in public issues. For help, see
[SUPPORT.md](SUPPORT.md). Coding agents should start with
[AGENTS.md](AGENTS.md).

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
