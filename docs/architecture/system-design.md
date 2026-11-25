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

Everything public is re-exported from `debuglens` (`debuglens.__all__`). There
is deliberately no transport yet: events are built, validated, serialized, and
redacted locally.

**Constraints (enforced).**

| Constraint                                   | Enforcement                                                                                |
| -------------------------------------------- | ------------------------------------------------------------------------------------------ |
| Zero runtime dependencies                    | `dependencies = []`; `scripts/verify_sdk_wheel.py` installs the wheel with `pip --no-index` |
| Never imports FastAPI, Pydantic, SQLAlchemy, database drivers, or the API | Ruff `banned-api` rules in `packages/python-sdk/pyproject.toml`                            |
| Importing performs no network access         | `packages/python-sdk/tests/test_isolation.py` blocks sockets during import                 |
| Python 3.11+                                 | `requires-python`, MyPy `python_version = "3.11"`, CI matrix 3.11 to 3.14                   |
| Typed public API                             | `py.typed` marker, MyPy strict                                                             |

**Planned (Phase 3).** Transport to the ingestion endpoint with a bounded local
buffer, retries that reuse event ids, and a redactor applied by default.

### API service: `apps/api` (import `debuglens_api`)

**Responsibility.** The HTTP boundary of an installation: it will receive
evidence, run analysis, and serve results to the dashboard.

**Today.**

| Module                     | Purpose                                                                                     |
| -------------------------- | ------------------------------------------------------------------------------------------- |
| `app.py`                   | `create_app(settings)` factory: routers, CORS, request logging, problem details, telemetry opt-out. |
| `config.py`                | `Settings` (pydantic-settings): `DEBUGLENS_API_*` variables, validation, CORS rules.        |
| `logging_config.py`        | Structured logging (JSON or console) to stdout; routes uvicorn logs; disables access log.   |
| `middleware.py`            | `RequestLoggingMiddleware`: one record per request without addresses or query strings.      |
| `problems.py`              | RFC 9457 problem details for every error; never echoes input or internals.                  |
| `api/v1/router.py`         | Aggregates version 1 routers under `/api/v1`.                                               |
| `api/v1/health.py`         | `GET /api/v1/health/live` and its response model.                                           |
| `api/v1/events.py`         | `POST /api/v1/events/validate`: checks one event with the SDK's model; stores nothing.      |
| `cli.py`, `__main__.py`    | `debuglens-api` command: validates configuration, then runs uvicorn with the app factory.   |

**Planned internal layering.** As capabilities arrive, the service will be
organized in layers with dependencies pointing inward:

```mermaid
flowchart TB
    http["HTTP layer<br/>routers, request/response models"]
    services["Application services<br/>use cases: ingest, query, analyze"]
    domain["Domain<br/>event model from the SDK, findings, hypotheses"]
    ports["Ports<br/>repository, rule source, AI provider interfaces"]
    adapters["Adapters<br/>PostgreSQL, MQTT bridge, AI providers"]

    http --> services --> domain
    services --> ports
    adapters -. implements .-> ports
```

The HTTP layer never talks to storage directly, and adapters (databases,
brokers, AI providers) are replaceable implementations of ports. No database is
part of Phases 1 and 2.

### Web dashboard: `apps/dashboard`

**Responsibility.** The operator's view of an installation. It only talks to
the API over HTTP and never to storage or devices.

**Today.** Application shell (sidebar, top bar, skip link), six routes
(Overview, Devices, Events, Incidents, Rules, Settings) plus not-found and
error pages, and a live API connection monitor. Pages for capabilities that do
not exist yet show explicit empty states; the dashboard never displays
fabricated data.

| Directory                | Contents                                                                         |
| ------------------------ | -------------------------------------------------------------------------------- |
| `src/app/`               | Root component, route table, navigation metadata.                                |
| `src/features/api-health/` | Framework-agnostic health client and monitor, React provider, status views.   |
| `src/components/layout/` | Shell, sidebar (fixed column or modal drawer), top bar, brand.                   |
| `src/components/ui/`     | Reusable primitives: panel, status badge, empty, loading, and error states, button. |
| `src/pages/`             | One component per route.                                                         |
| `src/lib/`               | Configuration, formatting, small utilities.                                      |
| `src/styles/index.css`   | Tailwind CSS entry point and design tokens.                                      |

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
    sdk["packages/python-sdk"]
    schemas["schemas/ (contracts)"]

    dashboard -- "HTTP only" --> api
    api -- "imports the event model" --> sdk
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
4. **Contracts change deliberately.** Changes to `schemas/`, to API response
   shapes, or to `debuglens.__all__` are reviewed as contract changes
   ([contracts](../api/contracts.md)); contract tests keep the schema and the
   SDK in sync.

## Configuration

- **API:** environment variables with the `DEBUGLENS_API_` prefix, or a `.env`
  file in the working directory, validated by Pydantic at startup. Invalid
  configuration stops the process with a message naming each offending variable
  (values are not echoed). Every variable is documented in `.env.example`, and
  a repository test fails when a setting is undocumented.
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

    subgraph installation ["Operator-controlled installation"]
        api["API process<br/>validates every input"]
        storage[("Storage (planned)")]
        dash["Dashboard bundle"]
    end

    subgraph external ["External services (opt-in only)"]
        aiProvider["Remote AI provider<br/>(optional, planned)"]
    end

    devices -- "events (planned):<br/>schema, size, auth checks" --> api
    browsers -- "CORS allowlist,<br/>no credentials" --> api
    dash -- "same origin or<br/>allowlisted origin" --> api
    api --> storage
    api -. "redacted, minimized,<br/>explicit opt-in" .-> aiProvider
```

- Everything arriving from devices or browsers is untrusted and validated at the
  API boundary. Event payloads are data and are never executed. The only
  endpoint that accepts a body (event validation) bounds it to 64 KiB before
  reading it completely and parses it with the SDK's hardened parser.
- The API binds to the loopback interface by default. **There is no
  authentication yet**, so the API must not be exposed beyond trusted networks.
- Browser access is restricted by an explicit CORS allowlist. Wildcards are
  rejected, credentials are not allowed, and only `GET` is permitted.
- Remote AI providers form a separate trust zone that is unreachable unless an
  operator enables it ([ADR-005](decisions/ADR-005-optional-ai.md)).

The full list of controls is in the [security baseline](../security/baseline.md).

## Extensibility

Planned extension points, each behind an interface so that the core stays
small:

| Extension point     | Planned mechanism                                                                   |
| ------------------- | ----------------------------------------------------------------------------------- |
| Evidence sources    | Ingestion adapters (HTTP batch first; MQTT bridge, syslog later) producing v1 events. |
| Event kinds         | New kinds are added to the versioned contract, then implemented in the SDK.         |
| Detection rules     | Declarative rule files evaluated locally. Rules are data, never executable code.    |
| Storage backends    | Repository ports; PostgreSQL is the planned first implementation.                   |
| AI providers        | Provider port with local and remote implementations, disabled by default.           |
| Dashboard features  | One directory per feature under `src/features/`, consuming versioned API endpoints. |

## Testing strategy

| Level                  | Tooling                                    | Examples                                                    |
| ---------------------- | ------------------------------------------ | ----------------------------------------------------------- |
| Unit (Python)          | Pytest                                     | Settings validation, formatters, CLI argument handling.     |
| HTTP (API)             | FastAPI `TestClient`                       | Health contract, CORS policy, OpenAPI exposure.             |
| Process (API)          | Real `debuglens-api` subprocess            | Logs contain no client addresses or query strings.          |
| Packaging              | `scripts/verify_sdk_wheel.py`              | Clean-venv install of the SDK wheel with `--no-index`.      |
| Contracts              | Pytest with `jsonschema`                   | Schema validity; SDK and schema agree on limits, enumerations, patterns, examples, SDK output, and invalid documents. |
| Unit (SDK)             | Pytest                                     | Construction rules, hostile JSON, redaction, UUIDv7, timestamps. |
| Repository hygiene     | Pytest                                     | `.env.example` completeness, license copies, no tracked secrets. |
| Unit (TypeScript)      | Vitest                                     | Health client classification, monitor state machine, config. |
| Integration (frontend) | Vitest, Testing Library, user-event        | Routing, focus management, connection states, empty states. |

## Technology choices

| Concern                 | Choice                                   | Notes                                                        |
| ----------------------- | ---------------------------------------- | ------------------------------------------------------------ |
| Python packaging        | uv workspace, Hatchling build backend    | One lockfile (`uv.lock`); each project builds on its own.    |
| Python quality          | Ruff (lint and format), MyPy (strict), Pytest |                                                         |
| HTTP API                | FastAPI, Pydantic v2, pydantic-settings, uvicorn |                                                      |
| Frontend packaging      | pnpm workspace                           | Lockfile `pnpm-lock.yaml`; minimum release age enforced.     |
| Frontend                | React 19, TypeScript 6 (strict), Vite 8, React Router 8, Tailwind CSS 4 | TypeScript 6.0 because typescript-eslint does not support 7.x yet. |
| Frontend quality        | ESLint 10 (type-aware), Prettier, Vitest, Testing Library | Accessibility rules via `eslint-plugin-jsx-a11y-x`. |
| CI                      | GitHub Actions pinned to commit SHAs     | Separate Python and frontend workflows.                      |
