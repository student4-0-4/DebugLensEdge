# API and event contracts

This document defines the contracts between DebugLens Edge components: the
HTTP API, the event format, and the public SDK surface. Contracts are versioned
and change deliberately; a change to anything below is reviewed as a contract
change.

## Versioning rules

| Contract        | Version marker                         | Compatible changes (same version)                        | Breaking changes                                   |
| --------------- | -------------------------------------- | -------------------------------------------------------- | -------------------------------------------------- |
| HTTP API        | URL prefix `/api/v1`                   | New endpoints; new optional request fields; new response fields | Removing or renaming fields or endpoints; changing types or semantics: new `/api/v2` |
| Event format    | `schema_version` and schema file name  | New optional members (minor version, e.g. `1.1`)         | Anything else: new `event-v2.schema.json`          |
| SDK Python API  | Package version (PEP 440)              | Additions                                                | Removals or signature changes (allowed in 0.x with a CHANGELOG entry) |

Clients must ignore response fields they do not know. Deprecated endpoints
remain available for at least one minor release and are marked as deprecated
in the OpenAPI document. Event consumers are upgraded before producers start
sending members of a newer minor version.

## HTTP API v1

- Base path: `/api/v1`. Content type: `application/json` (UTF-8).
- Errors: RFC 9457 problem details (see [Errors](#errors)).
- The OpenAPI document is served at `/api/openapi.json` and Swagger UI at
  `/api/docs` when API docs are enabled (development default).
- **No authentication exists yet.** The API binds to `127.0.0.1` by default and
  must not be exposed beyond trusted networks.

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

**Other responses:** `405 Method Not Allowed` (problem details, `Allow: GET`)
for every other method, including `HEAD`. CORS preflight `OPTIONS` requests
from an allowlisted origin are answered by the CORS layer.

**Client expectations.** The dashboard validates the payload at runtime and
treats anything else as an error state; see the connection states in the
[system design](../architecture/system-design.md#web-dashboard-appsdashboard).

### `POST /api/v1/events/validate`

Checks one event against the [event contract v1.0](#event-contract-v10) using
the SDK's reference implementation. **Nothing is stored**, and the event
content is never logged (only whether it was valid and how many issues it had).

**Request:** one event as JSON, `Content-Type: application/json` (parameters
such as `charset=utf-8` are allowed), at most 65,536 bytes.

**Response `200 OK`** for any well-formed request, valid or not:

```json
{
  "valid": true,
  "schema_version": "1.0",
  "event_id": "0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11",
  "kind": "telemetry",
  "issues": []
}
```

```json
{
  "valid": false,
  "schema_version": "1.0",
  "event_id": null,
  "kind": null,
  "issues": [
    { "path": "/name", "message": "must be a dotted lowercase name such as 'sensor.temperature' (segments start with a letter; letters, digits, and underscores only)" },
    { "path": "/source/device_id", "message": "is required" }
  ]
}
```

| Field            | Type            | Description                                                       |
| ---------------- | --------------- | ----------------------------------------------------------------- |
| `valid`          | boolean         | Whether the event conforms to the contract.                       |
| `schema_version` | string          | Contract version used for validation: `"1.0"`.                    |
| `event_id`       | string or null  | The event's id, when valid.                                       |
| `kind`           | string or null  | `telemetry`, `log`, or `security`, when valid.                    |
| `issues`         | array           | Every problem found: `path` is a JSON Pointer (RFC 6901), `""` for the whole document; `message` names the rule and never repeats the value. |

Malformed JSON, non-object documents, and duplicate member names are reported
as issues at path `""`.

**Other responses** (problem details): `413` when the body exceeds 65,536
bytes (checked before the body is read completely), `415` when the content
type is not `application/json`, `400` for an invalid `Content-Length` header,
`405` for other methods (`Allow: POST`).

Example request from a shell:

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/events/validate \
  -H "Content-Type: application/json" \
  --data-binary @examples/events/v1/telemetry-temperature.json
```

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/events/validate `
  -ContentType 'application/json' -InFile examples/events/v1/telemetry-temperature.json
```

### Errors

Every error response is an RFC 9457 problem details document with the media
type `application/problem+json`:

```json
{
  "type": "about:blank",
  "title": "Not Found",
  "status": 404
}
```

| Member   | Description                                                                 |
| -------- | --------------------------------------------------------------------------- |
| `type`   | `about:blank`: the HTTP status describes the problem.                       |
| `title`  | The HTTP status phrase.                                                     |
| `status` | The HTTP status code.                                                       |
| `detail` | Optional explanation specific to this request.                              |
| `errors` | `422` only: `[{"path": "/query/limit", "message": "..."}]` for invalid parameters. |

Problem documents never echo request input and never include stack traces;
unexpected failures are answered with a generic `500`.

### CORS

Browsers on other origins may only call the API if their origin is allowlisted
in `DEBUGLENS_API_CORS_ALLOWED_ORIGINS`:

- Default in `development`: `http://localhost:5173` and `http://127.0.0.1:5173`
  (the Vite dev server). Default in `production`: no origin.
- Wildcards (`*`) are rejected at startup, as are values that are not plain
  `scheme://host[:port]` origins.
- Allowed methods: `GET`. Credentials: not allowed. Preflight results are
  cached for 10 minutes. (The validation endpoint is meant for producers and
  tools, not for cross-origin browser use.)

## Event contract v1.0

- **Schema:** [`schemas/event-v1.schema.json`](../../schemas/event-v1.schema.json)
  (JSON Schema draft 2020-12, `$id` `urn:debuglens:schema:event:v1`).
- **Status: stable** since Phase 2. Reference implementation: the Python SDK
  ([`packages/python-sdk`](../../packages/python-sdk/README.md)).
- **Examples:** [`examples/events/v1/`](../../examples/events/v1/).
- **Tests:** [`tests/test_event_schema_v1.py`](../../tests/test_event_schema_v1.py)
  (schema) and [`tests/test_sdk_schema_contract.py`](../../tests/test_sdk_schema_contract.py)
  (schema and SDK agree).
- **Rationale:** [ADR-003](../architecture/decisions/ADR-003-event-model.md),
  [ADR-007](../architecture/decisions/ADR-007-event-contract-v1-implementation.md).

### Envelope

| Field            | Required | Type / format                         | Notes                                                        |
| ---------------- | -------- | ------------------------------------- | ------------------------------------------------------------ |
| `schema_version` | yes      | `"1.0"`                               | Contract version.                                            |
| `event_id`       | yes      | lowercase canonical UUID              | Generated at the source; UUIDv7 recommended; deduplication key, reused on retries. |
| `kind`           | yes      | `telemetry` \| `log` \| `security`    | Selects the payload schema.                                  |
| `name`           | yes      | dotted lowercase name, max 128       | Event type, e.g. `sensor.temperature`, `auth.login_failed`.   |
| `occurred_at`    | yes      | RFC 3339 timestamp with offset        | When it happened at the source.                              |
| `observed_at`    | no       | RFC 3339 timestamp with offset        | When the SDK or a collector observed it.                     |
| `severity`       | yes      | `debug` \| `info` \| `notice` \| `warning` \| `error` \| `critical` | RFC 5424 style levels.      |
| `source`         | yes      | object                                | `device_id` (required), `component`, `sdk` {`name`, `version`}. |
| `attributes`     | no       | flat map, max 64 entries              | Keys: dotted names; values: string (max 1024), number, or boolean. |
| `correlation`    | no       | object, at least one member           | `trace_id` (32 hex), `span_id` (16 hex), `parent_event_id` (UUID). All-zero trace and span ids are invalid. |
| `payload`        | yes      | object                                | Shape depends on `kind` (below).                             |

Unknown members are rejected at every level.

### Payloads

| Kind        | Required fields                     | Optional fields                         |
| ----------- | ----------------------------------- | --------------------------------------- |
| `telemetry` | `metric` (dotted name), `value` (finite number) | `unit` (UCUM code recommended, e.g. `Cel`) |
| `log`       | `message` (1 to 8192 characters)    | `logger`, `exception` {`type`, `message`, `stacktrace`} |
| `security`  | `category`, `action`, `outcome`     | `actor` (pseudonymous), `target`        |

`security.category` is one of `authentication`, `authorization`, `network`,
`integrity`, `configuration`, `malware`, `other`; `outcome` is one of
`success`, `failure`, `unknown`.

### Rules beyond the JSON Schema

These rules are normative too; JSON Schema cannot express them:

1. One event serialized as UTF-8 JSON is at most **65,536 bytes**.
2. Timestamps are valid calendar dates and times (no February 30, no leap
   seconds). Fractions beyond microseconds may be truncated by consumers.
3. Numbers are finite (`NaN` and `Infinity` are not JSON); booleans are not
   numbers.
4. Object member names are unique.
5. Strings are valid Unicode (no unpaired surrogates) and never contain
   U+0000.
6. `null` is never a valid value: optional members are omitted.

### Privacy and safety rules

- Secrets (passwords, tokens, keys) must never appear in events. The SDK's
  `Redactor` replaces common secrets and e-mail addresses with `[REDACTED]`
  (identifiers with `redacted`); producers should redact before events leave
  the process.
- `source.device_id` is an operator-assigned identifier, not a person's name.
- `security.actor` is pseudonymous. Raw usernames, e-mail addresses, and IP
  addresses do not belong in events.
- Events describe what happened. They are never instructions, and no field is
  ever executed or used to trigger actions.

## SDK public API

Everything listed in `debuglens.__all__`; a test fails if it changes without
being updated deliberately. Modules whose names start with an underscore are
private.

| Name | Since | Description |
| ---- | ----- | ----------- |
| `__version__`, `version` | 0.1.0 | Installed SDK version (PEP 440). |
| `SCHEMA_VERSION`, `MAX_EVENT_BYTES` | 0.1.0 | Implemented contract version (`"1.0"`) and size limit (65,536). |
| `Event` | 0.1.0 | Immutable, validated event; `to_dict`, `to_json`, `from_dict`, `from_json`, `kind`. |
| `Source`, `SdkInfo`, `Correlation` | 0.1.0 | Envelope parts. |
| `TelemetryPayload`, `LogPayload`, `ExceptionInfo`, `SecurityPayload`, `Payload` | 0.1.0 | Payloads; `ExceptionInfo.from_exception` describes caught exceptions. |
| `EventKind`, `Severity`, `SecurityCategory`, `SecurityOutcome` | 0.1.0 | Enumerations (`StrEnum`). |
| `AttributeValue` | 0.1.0 | Type of attribute values. |
| `EventValidationError`, `ValidationIssue` | 0.1.0 | Validation failures with JSON Pointer paths. |
| `new_event_id` | 0.1.0 | New UUIDv7. |
| `Redactor`, `RedactionRule`, `REDACTED`, `DEFAULT_REDACTION_RULES`, `DEFAULT_SENSITIVE_KEYS`, `IPV4_ADDRESS_RULE` | 0.1.0 | Deterministic redaction. |
