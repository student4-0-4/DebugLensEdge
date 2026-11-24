# API and event contracts

This document defines the contracts between DebugLens Edge components: the
HTTP API, the event format, and the public SDK surface. Contracts are versioned
and change deliberately; a change to anything below is reviewed as a contract
change.

## Versioning rules

| Contract        | Version marker                         | Compatible changes (same version)                        | Breaking changes                                   |
| --------------- | -------------------------------------- | -------------------------------------------------------- | -------------------------------------------------- |
| HTTP API        | URL prefix `/api/v1`                   | New endpoints; new optional request fields; new response fields | Removing or renaming fields or endpoints; changing types or semantics: new `/api/v2` |
| Event format    | `schema_version` and schema file name  | New optional fields; new enum values announced in advance | Anything else: new `event-v2.schema.json`          |
| SDK Python API  | Package version (PEP 440)              | Additions                                                | Removals or signature changes (allowed in 0.x with a CHANGELOG entry) |

Clients must ignore response fields they do not know. Deprecated endpoints
remain available for at least one minor release and are marked as deprecated
in the OpenAPI document.

## HTTP API v1

- Base path: `/api/v1`. Content type: `application/json` (UTF-8).
- The OpenAPI document is served at `/api/openapi.json` and Swagger UI at
  `/api/docs` when API docs are enabled (development default).
- **No authentication exists in Phase 1.** The API binds to `127.0.0.1` by
  default and must not be exposed beyond trusted networks.

### `GET /api/v1/health/live`

Liveness probe: reports that the API process is running and able to serve
requests. It performs no dependency checks, because the service has no
dependencies yet. A readiness probe (`/api/v1/health/ready`) will be added
together with the first dependency (for example a database).

**Response `200 OK`**

```json
{
  "status": "ok",
  "service": "debuglens-api",
  "version": "0.1.0"
}
```

| Field     | Type   | Description                                                |
| --------- | ------ | ---------------------------------------------------------- |
| `status`  | string | Always `"ok"`.                                             |
| `service` | string | Always `"debuglens-api"`. Lets clients detect a wrong service behind the configured URL. |
| `version` | string | Version of the API service (PEP 440), e.g. `"0.1.0"`.      |

**Headers:** `Cache-Control: no-store` (a health result must never come from a
cache). No `Server` header is sent.

**Other responses:** `405 Method Not Allowed` with `Allow: GET` for every other
method, including `HEAD`. (CORS preflight `OPTIONS` requests from an allowlisted
origin are answered by the CORS layer; see below.)

**Client expectations.** The dashboard validates the payload at runtime and
treats anything else as an error state; see the connection states in the
[system design](../architecture/system-design.md#web-dashboard-appsdashboard).

### Errors

Phase 1 uses FastAPI's default error body, for example
`{"detail": "Not Found"}`. Before the first endpoint that accepts input is
added, a uniform error format based on RFC 9457 (Problem Details for HTTP
APIs, `application/problem+json`) will be introduced and documented here.

### CORS

Browsers on other origins may only call the API if their origin is allowlisted
in `DEBUGLENS_API_CORS_ALLOWED_ORIGINS`:

- Default in `development`: `http://localhost:5173` and `http://127.0.0.1:5173`
  (the Vite dev server). Default in `production`: no origin.
- Wildcards (`*`) are rejected at startup, as are values that are not plain
  `scheme://host[:port]` origins.
- Allowed methods: `GET`. Credentials: not allowed. Preflight results are
  cached for 10 minutes.

## Event contract v1 (draft)

- **Schema:** [`schemas/event-v1.schema.json`](../../schemas/event-v1.schema.json)
  (JSON Schema draft 2020-12, `$id` `urn:debuglens:schema:event:v1`).
- **Status: draft.** Documented in Phase 1, finalized in Phase 2. Until then it
  may change without a version bump. Nothing produces or ingests events yet.
- **Examples:** [`examples/events/v1/`](../../examples/events/v1/), validated by
  [`tests/test_event_schema_v1.py`](../../tests/test_event_schema_v1.py).
- **Rationale:** [ADR-003](../architecture/decisions/ADR-003-event-model.md).

### Envelope

| Field            | Required | Type / format                         | Notes                                                        |
| ---------------- | -------- | ------------------------------------- | ------------------------------------------------------------ |
| `schema_version` | yes      | `"1.0"`                               | Contract version.                                            |
| `event_id`       | yes      | lowercase canonical UUID              | Generated at the source; UUIDv7 recommended; deduplication key. |
| `kind`           | yes      | `telemetry` \| `log` \| `security`    | Selects the payload schema.                                  |
| `name`           | yes      | dotted lowercase name, max 128       | Event type, e.g. `sensor.temperature`, `auth.login_failed`.   |
| `occurred_at`    | yes      | RFC 3339 timestamp with offset        | When it happened at the source.                              |
| `observed_at`    | no       | RFC 3339 timestamp with offset        | When the SDK or a collector observed it.                     |
| `severity`       | yes      | `debug` \| `info` \| `notice` \| `warning` \| `error` \| `critical` | RFC 5424 style levels.      |
| `source`         | yes      | object                                | `device_id` (required), `component`, `sdk` {`name`, `version`}. |
| `attributes`     | no       | flat map, max 64 entries              | Keys: dotted names; values: string (max 1024), number, boolean, or null. |
| `correlation`    | no       | object                                | `trace_id` (32 hex), `span_id` (16 hex), `parent_event_id` (UUID). |
| `payload`        | yes      | object                                | Shape depends on `kind` (below).                             |

Unknown top-level fields are rejected.

### Payloads

| Kind        | Required fields                     | Optional fields                         |
| ----------- | ----------------------------------- | --------------------------------------- |
| `telemetry` | `metric` (dotted name), `value` (number) | `unit` (UCUM code recommended, e.g. `Cel`) |
| `log`       | `message` (1 to 8192 characters)    | `logger`, `exception` {`type`, `message`, `stacktrace`} |
| `security`  | `category`, `action`, `outcome`     | `actor` (pseudonymous), `target`        |

`security.category` is one of `authentication`, `authorization`, `network`,
`integrity`, `configuration`, `malware`, `other`; `outcome` is one of
`success`, `failure`, `unknown`.

### Privacy and safety rules

- Secrets (passwords, tokens, keys) must never appear in events; the SDK will
  redact them at the source.
- `source.device_id` is an operator-assigned identifier, not a person's name.
- `security.actor` is pseudonymous. Raw usernames, e-mail addresses, and IP
  addresses do not belong in events.
- Events describe what happened. They are never instructions, and no field is
  ever executed or used to trigger actions.
- Ingestion (planned) will limit the serialized size of a single event to
  64 KiB in addition to the per-field limits in the schema.

## SDK public API

| Name                   | Type  | Since | Description                                   |
| ---------------------- | ----- | ----- | --------------------------------------------- |
| `debuglens.__version__` | `str` | 0.1.0 | Installed SDK version (PEP 440).             |
| `debuglens.version`    | `str` | 0.1.0 | Alias of `__version__`.                       |

`debuglens.__all__` lists the complete public API; a test fails if it changes
without being updated deliberately. Everything else (for example
`debuglens._version`) is private.
