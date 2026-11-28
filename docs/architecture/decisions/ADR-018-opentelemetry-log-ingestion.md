# ADR-018: OpenTelemetry log ingestion over OTLP/HTTP

- **Status:** Accepted (implemented in Phase 11)
- **Date:** 2026-11-28

## Context

Devices send events with the DebugLens SDK, directly or through the MQTT
bridge ([ADR-008](ADR-008-authenticated-ingestion.md),
[ADR-009](ADR-009-mqtt-bridge.md)). Many applications, gateways, and embedded
Linux systems already log through OpenTelemetry, whose SDKs and Collector send
log records with OTLP, its standard protocol. Requiring them to adopt a second
logging library before DebugLens can see their logs is a large barrier.

DebugLens sends no telemetry of its own ([security baseline](../../security/baseline.md)),
and the API validates every event with the SDK
([ADR-007](ADR-007-event-contract-v1-implementation.md)). Event ids make
delivery idempotent ([ADR-006](ADR-006-data-flow.md)).

## Decision

### 1. An OTLP/HTTP logs receiver in the API

`POST /api/v1/otlp/v1/logs` accepts OTLP `ExportLogsServiceRequest`s, so that
an OTLP/HTTP log exporter pointed at `http://<api>/api/v1/otlp` works
unchanged (exporters append `/v1/logs`).

- **Encodings:** binary Protobuf (`application/x-protobuf`, the exporters'
  default) and OTLP/JSON (`application/json`), optionally compressed with
  `gzip` or `deflate`. The answer uses the request's encoding.
- **Authentication:** the device token, as `Authorization: Bearer <token>`
  (`OTEL_EXPORTER_OTLP_HEADERS`). The token decides the device: every record
  becomes an event of that device. A resource whose `device.id` attribute
  names another device has its records rejected.
- **Same limits and pipeline:** the device's rate limit is shared with
  `POST /api/v1/events`. Records are stored through the same storage port,
  so the rules, correlation, retention, queries, capsules, and the dashboard
  treat them like any other log event.
- **Answers follow OTLP/HTTP:** `200` with an empty `ExportLogsServiceResponse`,
  or with `partial_success` counting the rejected records; errors carry a
  `google.rpc.Status` with HTTP `400`, `401`, `413`, `415`, `429` (with
  `Retry-After`), or `503`. Exporters retry `429` and `503` only.
- `DEBUGLENS_API_OTLP_ENABLED=false` switches the receiver off (`404`).

gRPC (OTLP/gRPC, port 4317) and the traces and metrics signals are not
supported.

### 2. Decoding without third-party code

The API reads both encodings with the standard library
(`debuglens_api.otlp`): a small Protobuf wire-format reader for the messages
of `logs_service.proto`, and a reader of the Protobuf JSON mapping with
OTLP's exceptions (hexadecimal trace and span ids, numeric enumerations).

- No Protobuf runtime and no generated code: the parser is a few hundred lines
  that can be reviewed, and nothing in a request is executed.
- Unknown fields are skipped, as Protobuf requires; known fields with an
  unexpected wire type are skipped too.
- A request is refused as a whole (`400`) when it is not valid Protobuf or
  JSON, a text field is not valid UTF-8, or an id has the wrong length, as
  OpenTelemetry's receivers do.
- Bounds: 4 MiB per request before and after decompression (decompression
  stops at the limit), 1,000 log records, 300,000 attributes and values in
  total, and values nested at most 32 levels deep; larger requests get `413`.
- Tests compare the readers against OpenTelemetry's official bindings
  (`opentelemetry-proto`), and run the official Python exporter against a
  real server. Those packages are development dependencies only; Ruff bans
  `opentelemetry` and `google.protobuf` imports in the API's source.

### 3. Mapping: one log event per record

| OTLP                                   | DebugLens event                                       |
| -------------------------------------- | ----------------------------------------------------- |
| `body`                                 | `payload.message` (other value types as compact JSON) |
| instrumentation scope name             | `payload.logger`                                      |
| `exception.type`, `.message`, `.stacktrace` attributes | `payload.exception`                   |
| `severity_number` (else `severity_text`) | `severity`                                          |
| `time_unix_nano` (else the observed time, else the time of receipt) | `occurred_at`            |
| `observed_time_unix_nano`              | `observed_at`                                         |
| `trace_id`, `span_id`                  | `correlation`                                         |
| `event_name` (else an `event.name` attribute) | `name`, if it can be a dotted name; else `otel.log` |
| resource `service.name`                | `source.component`                                    |
| resource `telemetry.sdk.*`             | `source.sdk`                                          |
| record, scope, then resource attributes | `attributes`                                         |

- Severity numbers map by range: 1–8 debug, 9 info, 10–12 notice (syslog's
  notice is OTLP's INFO2), 13–16 warning, 17–20 error, 21–24 critical.
- Attribute names are lowercased and turned into dotted names; names that
  cannot be one, and attributes beyond the contract's 64, are counted in
  `otel.dropped_attributes_count` together with those the sender dropped.
  `otel.severity_number`, `otel.severity_text`, `otel.scope.name`,
  `otel.scope.version`, and `otel.event_name` keep details the event's own
  fields cannot hold.
- Values longer than the contract allows are truncated, as the SDK does;
  times are kept to the microsecond.
- **Event ids:** a UUIDv8 made of SHA-256 over the device, the decompressed
  request body, and the record's position in it. An exporter's retry sends
  the same bytes, so its records are stored once; identical records at
  different positions remain distinct events.
- **Redaction:** OTLP senders do not run DebugLens' redaction, so the API
  applies the SDK's default redactor to every event before storing it:
  secrets and e-mail addresses never reach the database.
- A record that cannot become a valid event (for example one larger than
  64 KiB after conversion) is rejected and counted in `partial_success`.

## Consequences

**Positive**

- Applications and gateways that use OpenTelemetry send their logs to
  DebugLens with configuration alone, and the logs feed the rules,
  correlation, and capsules unchanged.
- No new runtime dependency; the receiver shares authentication, rate
  limiting, storage, and idempotency with the native ingestion.

**Negative**

- A hand-written Protobuf reader must follow future OTLP changes; skipping
  unknown fields keeps newer senders working, and the tests against the
  official bindings show where the format moved.
- One token per device: a Collector that forwards the logs of many devices
  stores them all as events of its own device (each resource's attributes
  stay visible), and rejects the records of resources whose `device.id`
  names another device. Give each device its own exporter and token instead.
- A retried request whose records carry no timestamp at all is reported as a
  conflict instead of a duplicate, because those records take the time of
  receipt; OpenTelemetry SDKs always set the observed time.
- OTLP/gRPC, traces, and metrics are out of scope.

## Alternatives considered

- **The official `opentelemetry-proto` and `protobuf` packages at runtime.**
  Rejected: a large dependency, and a native extension, for three messages;
  they remain development dependencies that the tests compare against.
- **Running an OpenTelemetry Collector in front of the API.** Rejected as a
  requirement: an extra service for every installation. A Collector can still
  forward to this receiver.
- **Accepting OTLP on a separate port (4318).** Rejected: a second listener to
  secure and document; the API's base URL works with every exporter.
- **Mapping log records to the device named in `device.id`.** Rejected: a
  device would write events for another one; the token decides.
