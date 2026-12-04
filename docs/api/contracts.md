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
| MQTT topics     | Topic prefix `debuglens/v1`            | New topics beside `events`                               | Another layout or payload: new prefix `debuglens/v2` |
| Rule format     | `format_version` and schema file name  | New optional keys, fields, operators, and tables (such as `[[anomalies]]`) | Anything else: `format_version = 2` and `rules-v2.schema.json` |
| Incident Capsule | `format_version` in `capsule.json` and schema file name | New optional members and new files       | Anything else: `format_version` 2 and `capsule-v2.schema.json` |
| SDK Python API  | Package version (PEP 440)              | Additions                                                | Removals or signature changes (allowed in 0.x with a CHANGELOG entry) |

Clients must ignore response fields they do not know. Deprecated endpoints
remain available for at least one minor release and are marked as deprecated
in the OpenAPI document. Event consumers are upgraded before producers start
sending members of a newer minor version.

## HTTP API v1

- Base path: `/api/v1`. Content type: `application/json` (UTF-8), except
  for the [OpenTelemetry receiver](#post-apiv1otlpv1logs), which follows
  OTLP/HTTP (binary Protobuf or JSON).
- Errors: RFC 9457 problem details (see [Errors](#errors)); the OpenTelemetry
  receiver answers with OTLP's `google.rpc.Status` instead.
- The OpenAPI document is served at `/api/openapi.json` and Swagger UI at
  `/api/docs` when API docs are enabled (development default).
- **Authentication:** `POST /api/v1/events` and the OpenTelemetry receiver
  `POST /api/v1/otlp/v1/logs` require a device token, and the
  operator endpoints (`GET /api/v1/operators/me`, `GET /api/v1/devices`,
  `GET /api/v1/events`, `GET /api/v1/rules`, `GET /api/v1/findings`,
  `GET /api/v1/findings/{finding_id}`, `GET /api/v1/incidents`,
  `GET /api/v1/incidents/{incident_id}`,
  `GET /api/v1/incidents/{incident_id}/capsule`,
  `GET /api/v1/integrations`, the
  [AI analysis endpoints](#ai-analysis-of-incidents), and
  `GET /api/v1/audit-log`) require an operator token, and some of them a role
  that permits them (see [Operator endpoints](#operator-endpoints)). The health
  endpoints and
  `POST /api/v1/events/validate` need no token. The API binds to `127.0.0.1`
  by default and speaks plain HTTP: do not expose it beyond trusted networks
  without a TLS-terminating reverse proxy.

### `GET /api/v1/health/live`

Liveness probe: reports that the API process is running and able to serve
requests. It performs no dependency checks; see the readiness probe below.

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

### `GET /api/v1/health/ready`

Readiness probe: reports whether the API can serve requests that need the
database. Needs no token and reveals nothing but up or down.

**Response `200 OK`:** `{"status": "ready", "checks": {"database": "ok"}}`.
**`503 Service Unavailable`** (problem details) while the database cannot be
used. Both carry `Cache-Control: no-store`.

### `POST /api/v1/events`

Stores a batch of events sent by a registered device
([ADR-008](../architecture/decisions/ADR-008-authenticated-ingestion.md)).
Every event is validated with the SDK and stored at most once per `event_id`,
so retrying a batch is always safe.

**Authentication:** `Authorization: Bearer <device token>`. An operator issues
tokens on the API host with `debuglens-api devices add <device-id>` (see the
[API README](../../apps/api/README.md#managing-devices)). Every event's
`source.device_id` must be the device that the token was issued to.

**Request:** `Content-Type: application/json`, at most 1,048,576 bytes:

```json
{
  "events": [
    {
      "schema_version": "1.0",
      "event_id": "0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11",
      "kind": "telemetry",
      "name": "sensor.temperature",
      "occurred_at": "2026-11-24T10:15:30.120Z",
      "severity": "info",
      "source": { "device_id": "greenhouse-node-07" },
      "payload": { "metric": "temperature", "value": 21.7, "unit": "Cel" }
    }
  ]
}
```

`events` holds 1 to 100 events of the [event contract v1.0](#event-contract-v10),
each at most 65,536 bytes. The object has no other members.

**Response `200 OK`** whenever the body is a batch, even if some or all of its
events were not stored:

```json
{
  "stored": 1,
  "duplicate": 0,
  "rejected": 1,
  "conflict": 0,
  "results": [
    { "event_id": "0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11", "status": "stored", "issues": [] },
    {
      "event_id": null,
      "status": "rejected",
      "issues": [{ "path": "/events/1/source/device_id", "message": "is required" }]
    }
  ]
}
```

`results` holds one entry per submitted event, in request order. `event_id` is
`null` when the event could not be read. Issue paths are JSON Pointers into the
request body.

| `status`    | Meaning                                                                              |
| ----------- | ------------------------------------------------------------------------------------ |
| `stored`    | Stored by this request.                                                              |
| `duplicate` | Already stored with identical content by the same device (a retry). Nothing changed. |
| `rejected`  | Invalid, or `source.device_id` is not the authenticated device. Not stored; retrying cannot help. |
| `conflict`  | A different event with this `event_id` is already stored. Not stored; retrying cannot help. |

**Other responses** (problem details):

| Status | When                                                                                       | What the client should do  |
| ------ | ------------------------------------------------------------------------------------------ | -------------------------- |
| `401`  | Token missing, unknown, rotated, or revoked. `WWW-Authenticate: Bearer realm="debuglens"`, with `error="invalid_token"` when a token was sent. | Fix the configuration; keep the events. |
| `413`  | Body larger than 1,048,576 bytes (checked before it is read completely).                    | Send smaller batches.      |
| `415`  | Content type is not `application/json`.                                                    | Fix the client.            |
| `422`  | Body is not a batch: not JSON, not an object, no `events` array, 0 or more than 100 events, or other members. `errors` lists every issue. | Fix the client. |
| `429`  | The device exceeded its rate limit. `Retry-After` gives the seconds to wait.               | Retry after waiting.       |
| `503`  | The event store is unavailable.                                                            | Retry later, with backoff. |

Also `400` for an invalid `Content-Length` header and `405` for methods other
than `GET` (the operator listing below) and `POST`. The checks run in this
order: authentication, rate limit,
content type, size, batch shape, then each event. Nothing about the body is
examined before the device is authenticated.

The rate limit is `DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE` requests per
device and minute (default 120), with bursts of up to a sixth of that. Logs
record the device id and the four counts, never tokens or event content.

Example requests from a shell, sending one of the sample events (its device id
is `greenhouse-node-07`) with the token printed by
`uv run debuglens-api devices add greenhouse-node-07`:

```bash
printf '{"events":[%s]}' "$(cat examples/events/v1/telemetry-temperature.json)" |
  curl -s -X POST http://127.0.0.1:8000/api/v1/events \
    -H "Authorization: Bearer $DEBUGLENS_TOKEN" \
    -H "Content-Type: application/json" --data-binary @-
```

```powershell
$body = '{"events":[' + (Get-Content examples/events/v1/telemetry-temperature.json -Raw) + ']}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/events `
  -Headers @{ Authorization = "Bearer $env:DEBUGLENS_TOKEN" } -ContentType 'application/json' -Body $body
```

Sending the same request twice reports the event as `duplicate` the second
time. Producers written in Python use the SDK's `EventSender` instead (see
[`examples/sdk/send_events.py`](../../examples/sdk/send_events.py)).

### `POST /api/v1/events/validate`

Checks one event against the [event contract v1.0](#event-contract-v10) using
the SDK's reference implementation, without authentication. **Nothing is
stored**, and the event content is never logged (only whether it was valid and
how many issues it had).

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

### `POST /api/v1/otlp/v1/logs`

Stores OpenTelemetry log records sent over OTLP/HTTP by a registered device
([ADR-018](../architecture/decisions/ADR-018-opentelemetry-log-ingestion.md)).
Point an OTLP/HTTP log exporter at `http://<api-host>:8000/api/v1/otlp`
(`OTEL_EXPORTER_OTLP_ENDPOINT`; exporters append `/v1/logs`), or at the full
URL (`OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`). The receiver follows the
[OTLP/HTTP specification](https://opentelemetry.io/docs/specs/otlp/#otlphttp);
`DEBUGLENS_API_OTLP_ENABLED=false` switches it off (`404`).

**Authentication:** `Authorization: Bearer <device token>`, the token of
`debuglens-api devices add` (for exporters:
`OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer%20<token>`). Every record
becomes an event of that device. Records of a resource whose `device.id`
attribute names another device are rejected.

**Request:** an `ExportLogsServiceRequest`
(`opentelemetry/proto/collector/logs/v1/logs_service.proto`), at most
4,194,304 bytes before and after decompression, with at most 1,000 log records
and 300,000 attributes and values, nested at most 32 levels deep. OTLP/JSON
documents whose arrays and objects nest more than 144 levels deep are refused
before they are parsed; that leaves room for values nested 32 levels deep:

| `Content-Type`           | Encoding                                                                                   |
| ------------------------ | ------------------------------------------------------------------------------------------ |
| `application/x-protobuf` | Binary Protobuf, the default of OpenTelemetry's exporters (`application/protobuf` too).     |
| `application/json`       | OTLP/JSON: the Protobuf JSON mapping with hexadecimal trace and span ids; member names in lowerCamelCase or as in the `.proto` files; 64-bit numbers as strings or numbers; enumerations as numbers or names. |

`Content-Encoding: gzip` and `deflate` are accepted; so is no compression.
Unknown fields and members are ignored. Each record becomes one log event:

| OTLP                                                  | Event                                                  |
| ----------------------------------------------------- | ------------------------------------------------------ |
| `body`                                                | `payload.message`; other value types as compact JSON, `(no log body)` when empty |
| instrumentation scope name                            | `payload.logger`                                       |
| attributes `exception.type`, `exception.message`, `exception.stacktrace` | `payload.exception` (when `exception.type` is set) |
| `severityNumber` 1–8, 9, 10–12, 13–16, 17–20, 21–24   | `severity` `debug`, `info`, `notice`, `warning`, `error`, `critical`; when unspecified, `severityText` (`WARN`, `Error`, ...), else `info` |
| `timeUnixNano`; when 0, `observedTimeUnixNano`; when both are 0, the time of receipt | `occurred_at` (microseconds) |
| `observedTimeUnixNano`, when the record has its own time | `observed_at`                                       |
| `traceId`, `spanId` (all zeros: none)                 | `correlation.trace_id`, `correlation.span_id`          |
| `eventName`, else an `event.name` attribute, as a dotted name | `name`; `otel.log` when there is none or it cannot be one |
| resource `service.name` (not `unknown_service...`)    | `source.component`                                     |
| resource `telemetry.sdk.name`, `.language`, `.version` | `source.sdk`, for example `opentelemetry-python`      |
| the record's, then the scope's, then the resource's attributes | `attributes`, names lowercased and made dotted names; the first value of a name wins |

Arrays, key-value lists, and bytes become text (JSON and base64), longer
values are truncated to the contract's limits, and attributes beyond 64, or
whose names cannot become dotted names, are counted in
`otel.dropped_attributes_count` with those the sender dropped.
`otel.severity_number`, `otel.severity_text`, `otel.scope.name` (when it
differs from the logger), `otel.scope.version`, and `otel.event_name` (when it
differs from the name) keep the rest. The SDK's default redaction runs on
every event before it is stored. Event ids derive from the device, the
request's content, and each record's position, so a retried request is stored
once.

**Response `200 OK`** in the request's encoding: an empty
`ExportLogsServiceResponse` (`{}` in JSON) when every record was stored or was
already stored, or a partial success when some were rejected:

```json
{
  "partialSuccess": {
    "rejectedLogRecords": "1",
    "errorMessage": "1 log record was rejected: the resource's device.id attribute names another device than the token's (1)"
  }
}
```

A record is rejected when its resource names another device, when it does not
fit into an event (for example larger than 65,536 bytes after conversion), or
when a different event already has its id. Retrying cannot help.

**Other responses:** a `google.rpc.Status` (`code`, `message`) in the request's
encoding, or in JSON when the content type is not supported:

| Status | When                                                                     | Exporters      |
| ------ | ------------------------------------------------------------------------ | -------------- |
| `400`  | Not a valid request: not Protobuf or JSON, invalid UTF-8, ids of the wrong length, a value of the wrong type, broken compression. | Do not retry. |
| `401`  | Token missing, unknown, rotated, or revoked (`WWW-Authenticate` as for `POST /api/v1/events`). | Do not retry. |
| `413`  | Larger than 4,194,304 bytes, compressed or not; more than 1,000 records or 300,000 attributes and values. | Do not retry; send smaller batches. |
| `415`  | Content type or content encoding not supported.                          | Do not retry. |
| `429`  | The device exceeded its rate limit, shared with `POST /api/v1/events`; `Retry-After` gives the seconds to wait. | Retry. |
| `503`  | The event store is unavailable.                                          | Retry.        |

The checks run in this order: authentication, rate limit, content type and
encoding, size, decoding, then each record. Logs record the device, the
encoding, and the counts, never tokens or record content.

Example requests from a shell, sending
[`examples/otel/export-logs-request.json`](../../examples/otel/export-logs-request.json)
with the token printed by `uv run debuglens-api devices add greenhouse-node-07`:

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/otlp/v1/logs \
  -H "Authorization: Bearer $DEBUGLENS_TOKEN" \
  -H "Content-Type: application/json" \
  --data-binary @examples/otel/export-logs-request.json
```

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/otlp/v1/logs `
  -Headers @{ Authorization = "Bearer $env:DEBUGLENS_TOKEN" } -ContentType 'application/json' `
  -InFile examples/otel/export-logs-request.json
```

`curl` prints `{}` and PowerShell an empty object: the record is stored.
Applications that use an OpenTelemetry SDK configure its exporter instead (see
[`examples/otel/send_logs.py`](../../examples/otel/send_logs.py) and the
[OpenTelemetry guide](../opentelemetry.md)).

### Operator endpoints

Read-only access to stored data for operators
([ADR-010](../architecture/decisions/ADR-010-operator-access-and-retention.md)).
The one exception is requesting an
[AI analysis](#ai-analysis-of-incidents), which changes nothing on devices.

**Roles** ([ADR-016](../architecture/decisions/ADR-016-operator-roles-and-audit-log.md)):
every operator has one role, set on the API host with
`debuglens-api operators add <name> --role <role>` or
`debuglens-api operators set-role <name> <role>`.

| Role        | Permissions                                                                 | Endpoints beyond reading                                   |
| ----------- | --------------------------------------------------------------------------- | ---------------------------------------------------------- |
| `viewer`    | `read_data`                                                                 | none                                                       |
| `responder` | `read_data`, `export_capsules`, `request_ai_analyses`                       | the capsule export, the AI analysis request and its review |
| `admin`     | `read_data`, `export_capsules`, `request_ai_analyses`, `read_audit_log`     | also `GET /api/v1/audit-log`                               |

Every role may use every other operator endpoint. A signed-in operator whose
role lacks the permission gets `403` with `"reason": "insufficient_role"`, their
`role`, and the missing `permission`; the refusal is recorded in the
[audit log](#get-apiv1audit-log):

```json
{
  "type": "about:blank",
  "title": "Forbidden",
  "status": 403,
  "detail": "Your role, viewer, does not permit exporting Incident Capsules: that needs the responder or admin role. Administrators change roles on the API host with 'debuglens-api operators set-role'.",
  "reason": "insufficient_role",
  "role": "viewer",
  "permission": "export_capsules"
}
```

**Authentication:** `Authorization: Bearer <operator token>`. An operator token
is issued on the API host with `debuglens-api operators add <name>` (see the
[API README](../../apps/api/README.md#managing-operators)). Device tokens are not
accepted here, and operator tokens are not accepted for ingestion. A missing,
unknown, rotated, or revoked token gets `401` with
`WWW-Authenticate: Bearer realm="debuglens-operators"` (plus
`error="invalid_token"` when a token was sent). A `503` means the event store
is unavailable.

#### `GET /api/v1/operators/me`

`200 OK` with the operator the token belongs to, their role, and what it
permits:

```json
{ "name": "alice", "role": "responder", "permissions": ["read_data", "export_capsules", "request_ai_analyses"] }
```

The dashboard uses it to check a token at sign-in and to show only the actions
the role permits. Clients ignore permissions they do not know.

#### `GET /api/v1/devices`

`200 OK` with every registered device, ordered by id:

```json
{
  "devices": [
    {
      "device_id": "greenhouse-node-07",
      "status": "active",
      "registered_at": "2026-11-25T10:00:00Z",
      "token_issued_at": "2026-11-25T10:00:00Z",
      "revoked_at": null,
      "event_count": 3,
      "last_received_at": "2026-11-25T12:00:01.123456Z"
    }
  ]
}
```

`status` is `active` or `revoked`; `last_received_at` is `null` for a device
whose events were never stored.

#### `GET /api/v1/events`

`200 OK` with one page of stored events, newest `occurred_at` first (events
that occurred at the same time are ordered by event id):

```json
{
  "events": [
    {
      "received_at": "2026-11-25T12:00:01.123456Z",
      "event": { "schema_version": "1.0", "event_id": "0193f0c2-...", "kind": "telemetry", "...": "..." }
    }
  ],
  "next_cursor": "WzE3OTU2MDgwMDAxMjM0NTYsIjAxOTMuLi4iXQ"
}
```

Each `event` is the stored document of the event contract v1.0, exactly as it
was accepted. Pass `next_cursor` as `cursor` to get the next, older page; it is
`null` on the last page. Pages stay stable while new events arrive.

| Query parameter | Meaning                                                                  |
| --------------- | ------------------------------------------------------------------------ |
| `device_id`     | Only events of this device.                                              |
| `kind`          | Only `telemetry`, `log`, or `security` events.                           |
| `min_severity`  | Only events at least this severe (`debug` < `info` < `notice` < `warning` < `error` < `critical`). |
| `since`, `until` | Only events that occurred at or after `since` and before `until` (RFC 3339 with an offset). |
| `limit`         | Events per page, 1 to 100 (default 50).                                   |
| `cursor`        | `next_cursor` of the previous page.                                       |

Unknown parameters, timestamps without an offset, and cursors that this API
did not issue are answered with `422` and an `errors` list (for example
`{"path": "/query/cursor", ...}`). Cursors longer than 256 characters are
never this API's and are refused without being decoded.

```bash
curl -s "http://127.0.0.1:8000/api/v1/events?kind=log&min_severity=warning" \
  -H "Authorization: Bearer $DEBUGLENS_OPERATOR_TOKEN"
```

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/events?kind=log&min_severity=warning' `
  -Headers @{ Authorization = "Bearer $env:DEBUGLENS_OPERATOR_TOKEN" }
```

#### `GET /api/v1/rules`

`200 OK` with the detection rules that the API loaded at startup
([rule format](#detection-rule-format-v1)), in file and position order, and
each rule's findings:

```json
{
  "rules_configured": true,
  "rules": [
    {
      "rule_id": "auth.repeated-failures",
      "title": "Repeated authentication failures",
      "description": "At least five failed authentication attempts ...",
      "severity": "warning",
      "enabled": true,
      "threshold": 5,
      "window_seconds": 300,
      "source": "authentication.toml",
      "conditions": [
        { "field": "kind", "operator": "equals", "value": "security" },
        { "field": "category", "operator": "equals", "value": "authentication" },
        { "field": "outcome", "operator": "equals", "value": "failure" }
      ],
      "finding_count": 1,
      "last_finding_at": "2026-11-25T12:02:01.204317Z"
    }
  ],
  "hypothesis_rules": [
    {
      "rule_id": "health.heat-causes-errors",
      "title": "Overheating may cause application errors",
      "description": "Electronics that run too hot ...",
      "cause_rule_id": "health.overheating",
      "effect_rule_id": "health.error-burst",
      "max_delay_seconds": 1800,
      "same_device": true,
      "source": "hypotheses.toml"
    }
  ],
  "anomaly_detectors": [
    {
      "rule_id": "health.temperature-anomaly",
      "title": "Unusual temperature",
      "description": "A temperature reading far from the device's own recent readings ...",
      "severity": "notice",
      "enabled": true,
      "metric": "temperature",
      "unit": "Cel",
      "name": null,
      "component": null,
      "method": "mad",
      "baseline_samples": 60,
      "min_samples": 20,
      "threshold": 3.5,
      "direction": "both",
      "min_deviation": 2.0,
      "alpha": null,
      "max_age_seconds": null,
      "window_seconds": 900,
      "source": "anomalies.toml",
      "readings": 1440,
      "finding_count": 1,
      "last_finding_at": "2026-11-25T12:40:00.318211Z"
    }
  ]
}
```

`rules_configured` is `false` when no rules directory is set
(`DEBUGLENS_API_RULES_DIR`); `rules`, `hypothesis_rules`, and
`anomaly_detectors` are then empty. `anomaly_detectors` lists the
[anomaly detectors](#anomaly-detectors) with `readings`, the readings recorded
for their baselines that are still stored; `alpha` is `null` for `mad`.
Attribute conditions name their field `attributes.<name>`; `one_of` and
`none_of` values are lists. `hypothesis_rules` lists the declared relations
between rules ([hypothesis rules](#hypothesis-rules)). Rules cannot be changed
over HTTP.

#### `GET /api/v1/findings`

`200 OK` with one page of findings, newest first:

```json
{
  "findings": [
    {
      "finding_id": "019cb3a4-5b6c-7d8e-9f00-112233445566",
      "kind": "rule",
      "rule_id": "auth.repeated-failures",
      "title": "Repeated authentication failures",
      "severity": "warning",
      "device_id": "gateway-01",
      "first_seen_at": "2026-11-25T12:00:00Z",
      "last_seen_at": "2026-11-25T12:01:30Z",
      "event_count": 5,
      "created_at": "2026-11-25T12:01:31.004512Z",
      "updated_at": "2026-11-25T12:01:31.004512Z"
    }
  ],
  "next_cursor": null
}
```

A finding groups one rule's matching events on one device. `kind` says what
produced it: `rule`, a detection rule, or `anomaly`, an
[anomaly detector](#anomaly-detectors) (its `rule_id` is the detector's id).
Anomaly findings are statistical deviations from the device's own baseline,
never more severe than `warning`, and never security detections on their
own. `title` and `severity` are the rule's when the finding was created. `first_seen_at` and
`last_seen_at` are the `occurred_at` of the earliest and latest evidence
events; `event_count` counts the evidence events that are still stored (events
deleted by retention or with their device leave the finding). `updated_at`
changes when evidence is added. Findings cannot be changed or deleted over
HTTP.

| Query parameter | Meaning                                                            |
| --------------- | ------------------------------------------------------------------ |
| `rule_id`       | Only findings of this rule.                                        |
| `device_id`     | Only findings of this device.                                      |
| `min_severity`  | Only findings at least this severe.                                |
| `limit`         | Findings per page, 1 to 100 (default 50).                          |
| `cursor`        | `next_cursor` of the previous page.                                |

Unknown parameters and cursors that this API did not issue are answered with
`422`, as for events.

#### `GET /api/v1/findings/{finding_id}`

`200 OK` with the finding, as listed, plus `evidence`: up to 100 of its
evidence events that are still stored, oldest `occurred_at` first, each as in
`GET /api/v1/events` (`received_at` and `event`) and with `anomaly`. For
findings of kind `anomaly`, `anomaly` holds how the reading compared with its
device's baseline when it was assessed; it is `null` otherwise:

```json
{
  "method": "mad",
  "value": 29.5,
  "unit": "Cel",
  "center": 21.0,
  "scale": 0.2224,
  "deviation": 8.5,
  "score": 38.22,
  "threshold": 3.5,
  "samples": 20,
  "direction": "both",
  "min_deviation": 2.0,
  "explanation": "The reading 29.5 Cel is 38.22 robust deviations above the median of the last 20 readings (21 Cel; one robust deviation is 0.2224 Cel). Readings more than 3.5 robust deviations above or below it are anomalous when they also differ by more than 2 Cel."
}
```

`center` is the baseline's median (`mad`) or weighted mean (`ewma`), `scale`
its spread (an estimate of its standard deviation; `0` when every baseline
reading was equal, and `score` is then `null`), and `score` the deviation in
units of the scale: never a probability. An unknown or malformed finding id
gets `404`.

#### `GET /api/v1/incidents`

`200 OK` with one page of incidents, newest first
([ADR-013](../architecture/decisions/ADR-013-correlation-and-hypotheses.md)):

```json
{
  "incidents": [
    {
      "incident_id": "019cb3a4-6d7e-7f80-9a1b-2c3d4e5f6a7b",
      "severity": "error",
      "first_seen_at": "2026-11-26T12:01:00Z",
      "last_seen_at": "2026-11-26T12:03:30Z",
      "finding_count": 2,
      "device_ids": ["gateway-01"],
      "device_count": 1,
      "titles": ["Device overheating", "Burst of application errors"],
      "hypothesis_count": 2,
      "created_at": "2026-11-26T12:03:32.418211Z",
      "updated_at": "2026-11-26T12:03:32.418211Z"
    }
  ],
  "next_cursor": null
}
```

An incident groups related findings: findings of one device whose activity is
at most the correlation window apart (`DEBUGLENS_API_CORRELATION_WINDOW_SECONDS`,
default 1800), and findings of any devices whose evidence shares a W3C
`trace_id` or a parent event (`correlation.parent_event_id`). `severity` is the
highest of its findings; `first_seen_at` and `last_seen_at` span their
evidence. `device_ids` lists at most 10 devices (`device_count` counts all), and
`titles` at most 5 distinct finding titles, earliest first. Incidents cannot be
changed or deleted over HTTP.

| Query parameter | Meaning                                                            |
| --------------- | ------------------------------------------------------------------ |
| `device_id`     | Only incidents with a finding of this device.                      |
| `min_severity`  | Only incidents at least this severe.                               |
| `limit`         | Incidents per page, 1 to 100 (default 50).                         |
| `cursor`        | `next_cursor` of the previous page.                                |

Unknown parameters and cursors that this API did not issue are answered with
`422`, as for events.

#### `GET /api/v1/incidents/{incident_id}`

`200 OK` with the incident, as listed, plus:

| Member         | Content                                                                         |
| -------------- | ------------------------------------------------------------------------------- |
| `findings`     | Up to 200 of its findings, earliest `first_seen_at` first, each as in `GET /api/v1/findings`. |
| `hypotheses`   | Its root-cause hypotheses, strongest first (see below).                          |
| `cited_events` | Up to 100 events that the hypotheses cite and that are still stored, oldest `occurred_at` first, each as in `GET /api/v1/events`. |
| `trace_ids`    | Up to 20 W3C trace ids that its evidence belongs to.                            |
| `trace_events` | Up to 100 stored events of those traces, from one correlation window before the incident to one after it, oldest first, each as in `GET /api/v1/events` plus `finding_ids`: the incident's findings that the event is evidence of. |

A hypothesis:

```json
{
  "rank": 1,
  "basis": "declared",
  "relation": {
    "rule_id": "health.heat-causes-errors",
    "title": "Overheating may cause application errors",
    "description": "Electronics that run too hot ..."
  },
  "trace_id": null,
  "cause_finding_id": "019cb3a4-5b6c-7d8e-9f00-112233445566",
  "cause_event": {
    "event_id": "0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11",
    "device_id": "gateway-01",
    "kind": "telemetry",
    "name": "sensor.temperature",
    "severity": "warning",
    "occurred_at": "2026-11-26T12:01:00Z"
  },
  "effect_finding_ids": ["019cb3a4-5b6c-7d8e-9f00-112233445577"],
  "evidence_event_ids": ["0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11", "0193f0c2-..."]
}
```

| `basis`    | Meaning                                                                          |
| ---------- | -------------------------------------------------------------------------------- |
| `declared` | A [hypothesis rule](#hypothesis-rules) applies: a finding of its cause rule started no later than a finding of its effect rule, and the effect started at most `max_delay_seconds` after the cause was last seen. `relation` names the rule as it was when the hypothesis was proposed. |
| `trace`    | In trace `trace_id`, the earliest event of severity `warning` or higher (from one correlation window before the incident on) came before the findings' evidence in that trace. `cause_finding_id` is set when that event is evidence of one of the incident's findings. |
| `time`     | The incident's earliest finding started before the others. Left out when a stronger hypothesis names the same cause for the same findings. |

`cause_event` is a snapshot recorded with the hypothesis, so it stays readable
when the event itself expires; `evidence_event_ids` may name events that are
no longer stored (they are then missing from `cited_events`). Hypotheses carry
no numeric confidence, and nothing acts on them. An incident that was merged
into another one is answered with that one (its `incident_id` differs from the
requested id); an unknown or malformed incident id gets `404`.

#### `GET /api/v1/incidents/{incident_id}/capsule`

`200 OK` with the incident's [Incident Capsule](#incident-capsule-format-v1):
`Content-Type: application/zip`,
`Content-Disposition: attachment; filename="debuglens-capsule-<incident-id>.zip"`,
and `Cache-Control: no-store`
([ADR-014](../architecture/decisions/ADR-014-incident-capsule.md)). The capsule
holds event content as stored: share it only with people who may see it. An
incident that was merged into another one exports as that one; an unknown or
malformed incident id gets `404`. Needs the `export_capsules` permission
(responders and admins). Every export is recorded in the audit log as
`capsule.export` before the capsule is sent (if the entry cannot be written,
the export fails with `503`), and logged as `capsule exported` with the
operator's name, the incident id, and counts.

```bash
curl -sOJ "http://127.0.0.1:8000/api/v1/incidents/$INCIDENT_ID/capsule" \
  -H "Authorization: Bearer $DEBUGLENS_OPERATOR_TOKEN"
```

```powershell
Invoke-WebRequest -Uri "http://127.0.0.1:8000/api/v1/incidents/$env:INCIDENT_ID/capsule" `
  -Headers @{ Authorization = "Bearer $env:DEBUGLENS_OPERATOR_TOKEN" } `
  -OutFile "debuglens-capsule-$env:INCIDENT_ID.zip"
```

#### `GET /api/v1/integrations`

`200 OK` with the state of each way that data reaches this installation. Every
state rests on a check made for this request or on traffic that this API
process accepted since it started, never on configuration alone:

```json
{
  "checked_at": "2026-11-28T12:00:00Z",
  "api_started_at": "2026-11-28T09:00:00Z",
  "window_seconds": 900,
  "integrations": [
    {
      "integration": "sdk",
      "name": "DebugLens SDK",
      "state": "connected",
      "summary": "Batches from the DebugLens SDK arrived within the last 15 minutes.",
      "next_step": null,
      "last_activity_at": "2026-11-28T11:58:00Z",
      "requests": 2,
      "events": 5,
      "devices": 1
    }
  ]
}
```

| `state`          | Meaning                                                                  |
| ---------------- | ------------------------------------------------------------------------ |
| `connected`      | Working now: a check succeeded, or traffic arrived within the window.    |
| `disconnected`   | Not working now: a check failed, or traffic arrived earlier but not since. |
| `configured`     | Set up, but nothing has shown yet that it works.                         |
| `not_configured` | Not set up, as far as the API can tell.                                  |
| `disabled`       | Switched off in the API's settings.                                      |
| `unsupported`    | Not available in this version.                                           |

| `integration`                  | What it covers                                                              | How its state is decided |
| ------------------------------ | --------------------------------------------------------------------------- | ------------------------ |
| `database`                     | The SQLite or PostgreSQL database.                                          | `connected` if it answers a check made for this request, else `disconnected` (without the error, which goes to the API's log). |
| `http_ingestion`               | `POST /api/v1/events`, from any client.                                     | From its traffic; with none, `configured` if an active device is registered, else `not_configured`. |
| `sdk`                          | Batches that the DebugLens SDK sends itself.                                | As `http_ingestion`, counting the batches whose `User-Agent` names `debuglens-python/` and no MQTT bridge. |
| `mqtt_bridge`                  | Batches forwarded by the MQTT bridge.                                       | From its traffic (`debuglens-mqtt-bridge/` in the `User-Agent`); with none, `not_configured`: the API sees a bridge only through what it forwards. |
| `opentelemetry_logs`           | `POST /api/v1/otlp/v1/logs`.                                                | `disabled` when `DEBUGLENS_API_OTLP_ENABLED=false`; else as `http_ingestion`, counting OTLP exports. |
| `opentelemetry_traces_metrics` | OpenTelemetry traces and metrics, and OTLP/gRPC.                            | Always `unsupported`. |
| `ai_analysis`                  | The configured AI provider ([AI analysis](#ai-analysis-of-incidents)).      | `disabled` without a provider; `configured` before any analysis with it finished; `connected` if the provider answered the latest finished analysis, else `disconnected` with the reason. The provider is never contacted to fill this report. |

`summary` says why an integration is in its state, and `next_step` what to do
next, each in one sentence: for example, how to start an optional channel, what
to check when traffic stopped, or that `unsupported` is final. `next_step` is
`null` for `connected` and present for every other state; both are advice for
people, may change wording between versions, and never change the state.

Traffic makes a channel `connected` when an accepted request arrived within
the last `window_seconds` (15 minutes), and `disconnected` when one arrived
since the API started but none within the window. `requests` counts accepted
requests, `events` the stored and duplicate events in them, and `devices` the
devices that sent them (at most 10,000 are told apart); they are `null` for
integrations that are not ingestion channels. The counts live in the API
process's memory only: a restart starts them again, and several API processes
count separately. The `User-Agent` header is read only to tell the SDK, the
bridge, and other clients apart; it is never logged, stored, or returned.
Every signed-in operator may read the report, and each read is logged as
`integrations listed` with the operator's name. Later versions may add
integrations, so clients show each by its `name`; the states above are fixed
for `/api/v1`.

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/integrations' `
  -Headers @{ Authorization = "Bearer $env:DEBUGLENS_OPERATOR_TOKEN" } |
  Select-Object -ExpandProperty integrations | Format-Table integration, state, summary
```

### AI analysis of incidents

Optional and off unless `DEBUGLENS_API_AI_PROVIDER` is set
([ADR-015](../architecture/decisions/ADR-015-ai-incident-analysis.md)). An
operator first reviews exactly what a provider would receive, then requests the
analysis by quoting the request's SHA-256 digest. A background worker sends the
request exactly as approved, and checks the answer: a summary and a ranking of
the incident's hypotheses, every statement citing findings and events. The
analysis is AI-generated advice; nothing acts on it. Reviewing and requesting
need the `request_ai_analyses` permission (responders and admins); every role
may read the provider and the analyses.

#### `GET /api/v1/ai/provider`

`200 OK` with whether AI analysis is on, and where its requests go:

```json
{
  "enabled": true,
  "provider": "ollama",
  "location": "local",
  "model": "llama3.2",
  "url": "http://127.0.0.1:11434/api/chat"
}
```

`provider` is `ollama` or `anthropic`; `location` is `local` (a model server the
operator runs) or `remote` (a third-party service: the brief leaves the
installation). While AI analysis is off, `enabled` is `false` and the other
members are `null`.

#### `GET /api/v1/incidents/{incident_id}/analysis-request`

`200 OK` with the request an analysis of the incident would send now, without
sending it: `provider`, `location`, `model`, `url`, the `headers` DebugLens
sets (no credentials), the exact `body`, the `brief` inside it as a JSON
object, `sha256` (the SHA-256 digest of the body as compact UTF-8 JSON),
`bytes`, `incident_updated_at`, and `counts` of what the brief holds and leaves
out (`findings`, `hypotheses`, `events`, `omitted_findings`, `omitted_events`).
Each review is logged as `AI analysis request reviewed`, without content.

The brief holds the incident, up to 40 findings, its hypotheses, and up to 60
events reduced to their essentials, after the SDK's default redactor, at most
64 KiB. Labels (`F1`, `H1`, `E1`, `T1`) stand in for findings, hypotheses,
events, and traces, whose ids are never sent (device and rule ids are kept).
An unknown incident gets `404`; `409` with `"reason": "ai_off"` while AI
analysis is off.

#### `POST /api/v1/incidents/{incident_id}/analyses`

Requests an analysis. Body (`application/json`, at most 1 KiB):

```json
{ "request_sha256": "<the sha256 of the reviewed request>" }
```

`202 Accepted` with the analysis, `status: "pending"`. The request is built
again and must match the reviewed one. The analysis runs in the background. It
is queued together with its audit entry, `ai_analysis.request`, which names the
analysis, the provider, its location, the model, the URL, the request's digest,
and its size.

| Status | Problem `reason`        | Meaning                                                                 |
| ------ | ----------------------- | ----------------------------------------------------------------------- |
| `404`  | -                       | No incident with this id.                                               |
| `409`  | `ai_off`                | AI analysis is off.                                                     |
| `409`  | `request_changed`       | The incident changed since the review, or its events were deleted: review again. |
| `409`  | `analysis_in_progress`  | An analysis of the incident has not ended yet.                          |
| `413`, `415`, `422` | -          | The body is too large, not JSON, or not the approval.                   |
| `429`  | -                       | 20 analyses are waiting already; `Retry-After` says when to retry.      |

```bash
curl -s -X POST "http://127.0.0.1:8000/api/v1/incidents/$INCIDENT_ID/analyses" \
  -H "Authorization: Bearer $DEBUGLENS_OPERATOR_TOKEN" \
  -H "Content-Type: application/json" \
  --data "{\"request_sha256\": \"$DIGEST\"}"
```

#### `GET /api/v1/incidents/{incident_id}/analyses`

`200 OK` with `{"analyses": [...]}`, the incident's analyses, newest first (the
20 newest are kept). Also available while AI analysis is off. An incident that
was merged into another one is answered with that one's analyses. Each analysis:

| Member | Description |
| ------ | ----------- |
| `analysis_id`, `incident_id` | Ids. |
| `ai_generated` | Always `true`: the content was written by an AI model. |
| `status` | `pending`, `running`, `completed`, or `failed`. |
| `provider`, `location`, `model` | Where the request went and which model was asked. |
| `answered_by` | The model that answered, as the provider reported it (Anthropic may answer with a fallback model when the asked one declines). |
| `requested_by`, `requested_at`, `started_at`, `completed_at` | Who requested it, and when it ran. |
| `incident_updated_at` | When the incident had last changed at the request; a later `updated_at` of the incident means the analysis describes an earlier state. |
| `request_sha256`, `request_bytes` | The approved request. |
| `summary` | `[{"text", "finding_ids", "event_ids"}]`: the statements that passed the checks. |
| `ranking` | `[{"rank", "hypothesis", "reason", "finding_ids", "event_ids"}]`: the hypotheses as they were at the request (in the shape of the incident's `hypotheses`), most likely cause first. |
| `rejected` | `[{"part", "reason"}]`: parts of the answer left out, for example because they cite evidence that was not sent. |
| `cited_findings`, `cited_events` | What the citations refer to, as the brief stated it (events with `stored: false` were already deleted). |
| `error` | Why a failed analysis failed. |

#### `GET /api/v1/analyses/{analysis_id}`

`200 OK` with one analysis, plus `request` (`url` and the exact `body` that was
sent), `labels` (what each label of the brief stands for: `kind`, and `id` or
the hypothesis `rank`), and `output` (the provider's answer before the checks,
or `null`). Every read is logged as `AI analysis read`. Unknown ids get `404`.

### `GET /api/v1/audit-log`

The audit log ([ADR-016](../architecture/decisions/ADR-016-operator-roles-and-audit-log.md)),
for operators with the `read_audit_log` permission (admins). `200 OK` with one
page of entries, newest first:

```json
{
  "entries": [
    {
      "sequence": 42,
      "occurred_at": "2026-11-28T12:00:00.123456Z",
      "actor": { "kind": "operator", "name": "alice" },
      "action": "capsule.export",
      "outcome": "succeeded",
      "target": { "kind": "incident", "id": "0194a1b2-..." },
      "details": { "bytes": 18234, "complete": true, "events": 12, "findings": 2 }
    }
  ],
  "next_cursor": null
}
```

| Member | Description |
| ------ | ----------- |
| `sequence` | Grows with every entry and is never reused. Gaps can occur (retention, and rolled-back transactions on PostgreSQL). |
| `actor` | `kind` is `operator` (signed in with a token), `host` (a `debuglens-api` command on the API host; `name` is the operating system account), or `system` (`retention`). |
| `action` | `device.register`, `device.rotate_token`, `device.revoke`, `device.delete`, `operator.register`, `operator.rotate_token`, `operator.revoke`, `operator.set_role`, `capsule.export`, `ai_analysis.review`, `ai_analysis.request`, `audit_log.read`, `retention.delete_events`, or `retention.delete_audit_entries`. Clients show actions they do not know by their code. |
| `outcome` | `succeeded`, or `denied` for a request refused for the operator's role (`ai_analysis.review` and `audit_log.read` are recorded only then). |
| `target` | `{"kind", "id"}`: a `device`, `operator`, or `incident` with its id, `events` or `audit_log` with `id: null`; `null` when there is none. |
| `details` | Strings, numbers, and booleans: counts (`events`, `findings`, `incidents`, `entries`, events per kind), roles (`role`, `previous_role`, `permission`), and for AI requests the `analysis_id`, `provider`, `location`, `model`, `url`, `request_sha256`, and `bytes`. Never tokens or event content. |

| Query parameter | Meaning |
| --------------- | ------- |
| `action` | Only entries of this action. |
| `actor` | Only entries of this actor name (exact). |
| `target` | Only entries about this device id, operator name, or incident id (exact). |
| `outcome` | `succeeded` or `denied`. |
| `limit` | Entries per page, 1 to 100 (default 50). |
| `cursor` | `next_cursor` of the previous page. |

Unknown parameters and cursors that this API did not issue get `422`. Entries
cannot be changed or deleted over HTTP (other methods get `405`); only
retention deletes them (`DEBUGLENS_API_AUDIT_RETENTION_DAYS`), and records
that. Every read is logged as `audit log read`. `debuglens-api audit list --json`
prints the same entries as JSON lines on the API host.

```bash
curl -s "http://127.0.0.1:8000/api/v1/audit-log?outcome=denied" \
  -H "Authorization: Bearer $DEBUGLENS_OPERATOR_TOKEN"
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
| `errors` | `422` only: `[{"path": "/events", "message": "..."}]`, every way in which the request does not match the contract (for example a body that is not an event batch). |
| `reason` | Some refusals only: a code for programs, such as `insufficient_role` (`403`) or `request_changed` (`409`). |

Problem documents never echo request input and never include stack traces;
unexpected failures are answered with a generic `500`.

### CORS

Browsers on other origins may only call the API if their origin is allowlisted
in `DEBUGLENS_API_CORS_ALLOWED_ORIGINS`:

- Default in `development`: `http://localhost:5173` and `http://127.0.0.1:5173`
  (the Vite dev server). Default in `production`: no origin.
- Wildcards (`*`) are rejected at startup, as are values that are not plain
  `scheme://host[:port]` origins.
- Allowed methods: `GET` everywhere, and `POST` only on
  `/api/v1/incidents/{incident_id}/analyses` (requesting an AI analysis).
  Allowed request headers: `Authorization` (the dashboard sends operator tokens
  as bearer headers), and `Content-Type` on that one path. Credentials
  (cookies): not allowed. Preflight results are cached for 10 minutes.
  (Sending events is for devices and tools: browsers on other origins cannot
  `POST` events.)

## MQTT topics (MQTT bridge)

Devices that publish to an MQTT broker reach the API through the MQTT bridge
([ADR-009](../architecture/decisions/ADR-009-mqtt-bridge.md),
[bridge README](../../apps/mqtt-bridge/README.md)).

| Aspect        | Contract                                                                             |
| ------------- | ------------------------------------------------------------------------------------ |
| Topic         | `debuglens/v1/<device-id>/events`. The prefix is configurable (`DEBUGLENS_BRIDGE_MQTT_TOPIC_PREFIX`); the device id may contain `/`. |
| Payload       | Exactly one event of the [event contract v1.0](#event-contract-v10), UTF-8 JSON, at most 65,536 bytes. Its `source.device_id` must be the device id in the topic. |
| QoS           | Publish with QoS 1 so that the broker keeps events for the bridge. The bridge subscribes with QoS 1 and acknowledges a message only once the API has answered for it. |
| Identity      | The bridge sends each event with the token of the device named in the topic, from its token file. The broker must allow each device to publish only to its own topic. |
| Other topics  | Topics below the prefix that do not end in `/events` are ignored.                    |

What happens to a message:

| Message                                                      | Result                                                  |
| ------------------------------------------------------------ | ------------------------------------------------------- |
| Valid event of a device with a token                         | Forwarded; stored once per `event_id` (a repeat is a duplicate) |
| Not a valid v1 event, larger than 64 KiB, or not UTF-8       | Dropped                                                 |
| Device id in the topic invalid, or no token configured for it | Dropped                                                |
| `source.device_id` differs from the topic                    | Dropped                                                 |
| Event rejected or conflicting at the API, or token refused (`401`) | Dropped                                           |
| API unreachable, `429`, or `5xx`                             | Not acknowledged: retried, and redelivered by the broker after a reconnect |

Dropped messages are acknowledged so that they do not block others; the
bridge logs a throttled warning with the reason and the device id, never the
payload.

## Detection rule format v1

Detection rules are TOML files in the directory named by
`DEBUGLENS_API_RULES_DIR` on the API host
([ADR-012](../architecture/decisions/ADR-012-detection-rules.md)). The API
loads every `*.toml` file there at startup and refuses to start if one is
invalid; `debuglens-api rules check` validates files beforehand.
[`schemas/rules-v1.schema.json`](../../schemas/rules-v1.schema.json) describes
the format (TOML in its JSON form), and
[`examples/rules/`](../../examples/rules/) holds examples. Rules are data: they
are parsed, never executed, and no condition uses regular expressions. A file
holds `format_version = 1` and one or more `[[rules]]` tables,
[`[[hypotheses]]`](#hypothesis-rules) tables, or
[`[[anomalies]]`](#anomaly-detectors) tables.

```toml
format_version = 1

[[rules]]
id = "auth.repeated-failures"
title = "Repeated authentication failures"
severity = "warning"
threshold = 5
window_seconds = 300

[rules.match]
kind = "security"
category = "authentication"
outcome = "failure"
action = { one_of = ["login", "sudo"] }

[[rules.match.attributes]]
name = "auth.method"
equals = "password"
```

### Rule keys

| Key              | Required | Meaning                                                                    |
| ---------------- | -------- | -------------------------------------------------------------------------- |
| `id`             | yes      | Unique across all files: 1 to 64 lowercase letters, digits, `.`, `_`, `-`. |
| `title`          | yes      | Up to 200 characters; findings carry it.                                   |
| `description`    | no       | Up to 2000 characters.                                                     |
| `severity`       | yes      | Severity of the findings, `debug` to `critical`.                           |
| `enabled`        | no       | `false` lists the rule without evaluating it. Default `true`.              |
| `threshold`      | no       | Matching events from one device needed within the window, 1 to 10,000. Default 1. |
| `window_seconds` | no       | 1 to 86,400. Default 300.                                                  |
| `match`          | yes      | The conditions; an event matches when all of them hold.                    |

### Conditions

Each key of `match` names an event field. Its value is either a value, which
the field must equal, or a table of operators that must all hold, such as
`value = { above = 80, below = 120 }`.

| Field                                         | Value                                    | Operators                                                  |
| --------------------------------------------- | ---------------------------------------- | ---------------------------------------------------------- |
| `kind`                                        | `telemetry`, `log`, `security`           | `equals`, `one_of`, `none_of`                              |
| `severity`                                    | `debug` < `info` < `notice` < `warning` < `error` < `critical` | `equals`, `one_of`, `none_of`, `at_least`, `at_most` |
| `name`, `device_id`, `component`              | text                                     | `equals`, `one_of`, `none_of`, `contains`, `starts_with`   |
| `metric`, `unit` (telemetry)                  | text                                     | as for text                                                |
| `value` (telemetry)                           | number                                   | `equals`, `one_of`, `none_of`, `above`, `at_least`, `below`, `at_most` |
| `message`, `logger`, `exception_type` (log)   | text                                     | as for text                                                |
| `category` (security)                         | `authentication`, `authorization`, `configuration`, `integrity`, `malware`, `network`, `other` | `equals`, `one_of`, `none_of` |
| `action`, `actor`, `target` (security)        | text                                     | as for text                                                |
| `outcome` (security)                          | `success`, `failure`, `unknown`          | `equals`, `one_of`, `none_of`                              |
| `attributes`                                  | a list of `{ name = "...", <operator> = ... }` | every operator                                       |

- A condition on a value that the event does not have (a log message of a
  telemetry event, a missing attribute) never holds, whatever the operator.
- Text comparisons are case-sensitive. Text, numbers, and booleans never equal
  each other; order operators need numbers, and text operators need text.
- Attribute conditions are a list, so attribute names with dots need no
  quoting: `[[rules.match.attributes]]` with `name = "wifi.rssi"`.

### How findings are formed

The API evaluates every newly stored event against the enabled rules in the
background, usually within a few seconds; ingestion never waits for it. A
finding groups one rule's matching events on one device:

- A matching event within `window_seconds` of an existing finding of the same
  rule and device joins that finding.
- Otherwise, once `threshold` matching events of the device lie within one
  window, they become a new finding.

Windows use the events' `occurred_at`, so events delivered late count where
they belong. Rules apply to events stored after they were loaded: adding or
changing a rule does not evaluate stored events again.

### Hypothesis rules

A `[[hypotheses]]` table declares that findings of one rule can cause findings
of another ([ADR-013](../architecture/decisions/ADR-013-correlation-and-hypotheses.md)).
When an incident holds both, the relation becomes a root-cause hypothesis of
the incident (basis `declared`):

```toml
[[hypotheses]]
id = "health.heat-causes-errors"
title = "Overheating may cause application errors"
cause = "health.overheating"
effect = "health.error-burst"
max_delay_seconds = 1800
```

| Key                 | Required | Meaning                                                                 |
| ------------------- | -------- | ----------------------------------------------------------------------- |
| `id`                | yes      | Unique across all rules and hypothesis rules, in the same form as rule ids. |
| `title`             | yes      | Up to 200 characters; hypotheses carry it.                              |
| `description`       | no       | Up to 2000 characters.                                                  |
| `cause`             | yes      | Id of the rule whose findings may cause the effect.                     |
| `effect`            | yes      | Id of the rule whose findings may be caused; another rule than `cause`. |
| `max_delay_seconds` | no       | Longest time from the cause finding's last evidence event to the effect finding's first, 1 to 86,400. Default 1800. |
| `same_device`       | no       | `false` also relates findings of different devices in one incident. Default `true`. |

The relation applies to a pair of findings in one incident when the cause
finding started no later than the effect finding, and the effect finding
started at most `max_delay_seconds` after the cause finding was last seen. Each
effect finding is attributed to its closest preceding cause finding.

### Anomaly detectors

An `[[anomalies]]` table declares a statistical anomaly detector
([ADR-019](../architecture/decisions/ADR-019-statistical-anomaly-detection.md)).
It keeps a baseline per device, the device's latest readings of one telemetry
metric, and turns a reading that deviates from it by more than the threshold
into a finding of kind `anomaly`:

```toml
[[anomalies]]
id = "health.temperature-anomaly"
title = "Unusual temperature"
severity = "notice"
method = "mad"
baseline_samples = 60
min_samples = 20
threshold = 3.5
min_deviation = 2.0

[anomalies.match]
metric = "temperature"
unit = "Cel"
```

| Key                | Required | Meaning                                                                 |
| ------------------ | -------- | ----------------------------------------------------------------------- |
| `id`               | yes      | Unique across all rules, hypothesis rules, and detectors.               |
| `title`            | yes      | Up to 200 characters; findings carry it.                                |
| `description`      | no       | Up to 2000 characters.                                                  |
| `severity`         | no       | `info`, `notice` (default), or `warning`: a deviation alone is never an error. |
| `enabled`          | no       | `false` lists the detector without evaluating it. Default `true`.      |
| `method`           | no       | `mad` (default): the baseline's median and 1.4826 times its median absolute deviation (1.2533 times the mean absolute deviation when the MAD is 0). `ewma`: its exponentially weighted moving average and standard deviation. |
| `baseline_samples` | no       | The device's latest readings that form the baseline, 5 to 1000. Default 60. |
| `min_samples`      | no       | Baseline readings needed before any verdict (the cold start), 3 to `baseline_samples`. Default 20, or `baseline_samples` if smaller. |
| `threshold`        | no       | Score above which a reading is anomalous: its deviation from the center in units of the scale, above 0 and at most 1000. Default 3.5. |
| `direction`        | no       | `above`, `below`, or `both` (default): which deviations count.          |
| `min_deviation`    | no       | Smallest absolute deviation that can be anomalous, in the metric's unit. Default 0. |
| `alpha`            | no       | Smoothing factor of `ewma` only, between 0 and 1: the weight of each newer reading. Default 0.1. |
| `max_age_seconds`  | no       | Baseline readings older than this, before the new reading, are left out, 60 to 2,592,000. Default: none. |
| `window_seconds`   | no       | Anomalous readings of one device closer than this form one finding, 1 to 86,400. Default 900. |
| `match.metric`     | yes      | The telemetry metric (`payload.metric`) to watch.                       |
| `match.unit`, `match.name`, `match.component` | no | Only readings in this unit, of this event name, or from this source component. |

A reading is anomalous when its score exceeds `threshold` on a watched side and
its deviation exceeds `min_deviation`; when every baseline reading is equal, any
deviation beyond `min_deviation` is. Readings are compared with the readings
that occurred before them (by `occurred_at`), and anomalous readings stay in
the baseline, so a lasting change becomes the new normal. Each anomalous
reading makes or joins a finding (a threshold of one), and its assessment is
stored with it (see `GET /api/v1/findings/{finding_id}`).

### Constraints beyond the JSON Schema

- Rule ids are unique across all files of the directory, rules, hypothesis
  rules, and anomaly detectors together.
- A hypothesis rule's `cause` and `effect` name two different rules or anomaly
  detectors of the rule files.
- An anomaly detector's `min_samples` is at most its `baseline_samples`, and
  `alpha` is given only with `method = "ewma"`; the directory holds at most
  200 anomaly detectors.
- A rule has at most 32 conditions (fields and attributes together). The
  directory holds at most 500 rules and 500 hypothesis rules, in at most 200
  files of at most 256 KiB.
- Numbers are finite (TOML allows `inf` and `nan`).

## Incident Capsule format v1

An Incident Capsule is a ZIP file that holds one incident for sharing and
offline review ([ADR-014](../architecture/decisions/ADR-014-incident-capsule.md)).
[`schemas/capsule-v1.schema.json`](../../schemas/capsule-v1.schema.json)
describes its JSON documents. `debuglens-capsule-<incident-id>.zip` holds one
folder, `debuglens-capsule-<incident-id>/`, with:

| File           | Content                                                                    |
| -------------- | -------------------------------------------------------------------------- |
| `capsule.json` | The manifest (the schema's root): `format` (`debuglens-incident-capsule`), `format_version` (1), `incident_id`, `exported_at`, `exported_by` (the operator), `producer`, `complete`, `contents` (counts), `omitted` (what the limits left out), `limits`, `files` (path, SHA-256, size, and media type of every other file), and `notice`. |
| `incident.json` | `incident`, `findings`, `hypotheses`, and `trace_ids`, in the shapes of `GET /api/v1/incidents/{incident_id}` (schema `$defs/incident`). Anomaly findings also hold `assessments`: the assessment of each of their evidence readings in the capsule, with its `event_id` (schema `$defs/assessment`). |
| `events.jsonl` | One JSON object per line, oldest `occurred_at` first: `received_at`, `event` (the stored document of the event contract v1.0, byte for byte as stored), and `finding_ids` (the capsule's findings it is evidence of; empty for trace context). Schema `$defs/eventLine`. |
| `rules.json`   | `rules`, `hypothesis_rules`, and `anomaly_detectors`: the definitions that the findings and declared hypotheses refer to, as loaded when the capsule was exported, in the shapes of `GET /api/v1/rules` without their finding and reading counts; and `missing_rule_ids`, those no longer loaded. Schema `$defs/rules`. |
| `report.html`  | A readable report: summary, hypotheses in words with their cited events, findings (anomaly findings labeled, with each anomalous reading explained), a timeline of up to 1,000 events, and the rule definitions. No scripts, no external resources, all content escaped, and a Content Security Policy that allows only its inline styles. Times are in UTC. |
| `SHA256SUMS`   | `<sha256>  <file>` for every other file, as written by `sha256sum`. `debuglens-api capsule verify <file>.zip` checks the capsule without extracting it (below); `sha256sum -c SHA256SUMS` in the extracted folder checks the files too. |

- `debuglens-api capsule verify <file>.zip` checks a capsule that was handed
  over, without trusting it: it reads the ZIP without extracting it, opens and
  runs none of its files, and needs no database, settings, or network. It
  refuses archives that are not shaped like a capsule (entries other than the
  six files in one `debuglens-capsule-<incident-id>/` folder, encryption, or
  sizes beyond what an export holds), checks every file against `SHA256SUMS`
  and the manifest's `files`, and checks `format`, `format_version`, and
  `incident_id`. It prints the manifest's summary without control characters
  and exits with 0 when the capsule is intact and 1 when it is not. Capsules
  are not signed: matching checksums show that the files did not change after
  the export, or changed together with their checksums, not who exported them.
- A capsule holds every stored evidence event of the incident's findings and
  the stored events of the incident's traces from one correlation window
  before it to one after it, each event once. It holds at most 1,000 findings
  (the earliest), 10,000 events, and 50 MiB of event documents; evidence comes
  first, finding by finding, and trace context fills what is left.
- `complete` is `false` when the limits left something out; `omitted` counts
  the findings and evidence events left out and says whether trace events may
  be missing.
- `contents.events` = `contents.evidence_events` + `contents.trace_events`.
- The checksums show whether a file was changed or damaged after the export.
  They are not signatures: they do not prove who exported a capsule.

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
7. Arrays and objects nest at most **64 levels** deep (a valid event needs
   three below its root, a batch two more). Deeper documents are refused before
   they are parsed, with the same message on every Python version: "is not
   valid JSON, or is nested too deeply".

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
| `MAX_BATCH_EVENTS`, `MAX_BATCH_BYTES`, `encode_batch`, `decode_batch` | 0.1.0 | The batch format of `POST /api/v1/events` (100 events, 1,048,576 bytes). |
| `HttpTransport` | 0.1.0 | Sends one batch; HTTPS required except to loopback; never follows redirects; an optional `user_agent` product (such as `my-gateway/1.2`) names the sending application before the SDK in the `User-Agent` header. |
| `EventSender`, `FlushReport` | 0.1.0 | Bounded buffer, batching, retries with backoff honoring `Retry-After`, default redaction, optional background thread. |
| `Transport` | 0.1.0 | Protocol for other transports (for example in tests). |
| `MemoryBuffer`, `FileBuffer`, `FileBufferError` | 0.1.0 | Where an `EventSender` keeps waiting events: in memory (the default), or in a SQLite file that survives restarts (ADR-017). |
| `DeliveryResult`, `DeliveryStatus`, `DeliveryError`, `DeliveryErrorKind` | 0.1.0 | Per-event delivery outcomes and batch failures (`unavailable`, `misconfigured`, `rejected`). |
