# Roadmap

This roadmap describes the intended order of work. It is a plan, not a
commitment: scope and order may change as the project learns. Each phase ends
only when its acceptance criteria are met and documented.

**Legend:** Done · In progress · Planned

## Phase 1: Architecture and repository foundation (Done)

- Monorepo with uv and pnpm workspaces, lockfiles, CI, Dependabot, pre-commit.
- Architecture documentation and ADR-001 to ADR-006.
- Standalone SDK package (`debuglens`) with enforced independence.
- API service skeleton with configuration, structured logging, CORS, and a
  liveness endpoint.
- Dashboard shell with navigation, live API connection state, and honest empty
  states.
- Draft event contract v1 with validated examples.

## Phase 2: Core library and event model (Done)

- Event contract v1.0 finalized, including the normative rules JSON Schema
  cannot express (ADR-007).
- Event model in the SDK with standard-library dataclasses: validation on
  construction, hardened JSON parsing, serialization, UUIDv7 ids, and
  deterministic redaction.
- Contract tests that keep the SDK implementation and the JSON Schema in sync.
- The API depends on the SDK and validates events with it
  (`POST /api/v1/events/validate`, nothing stored); RFC 9457 problem details
  for all errors.
- Documentation and examples for creating events with the SDK.

## Phase 3: Ingestion (Done)

- `POST /api/v1/events`: versioned HTTP batch ingestion reusing the SDK
  parser, with size limits, idempotency by `event_id`, and a result per event
  (stored, duplicate, rejected, conflict); problem details for requests that
  are not a batch (ADR-008).
- Per-device bearer tokens managed with `debuglens-api devices`
  (`add`, `list`, `rotate`, `revoke`), stored only as hashes; events must name
  the authenticated device.
- Per-device rate limiting (`429` with `Retry-After`).
- Local storage of devices and events in SQLite behind storage ports, with
  schema migrations.
- SDK delivery: `HttpTransport` and `EventSender` with a bounded in-memory
  buffer, batching, retries with backoff that reuse event ids, and the default
  redactor applied on submit.

## Phase 3b: MQTT bridge (Done)

- `debuglens-mqtt-bridge`, a separate service that subscribes to an MQTT broker
  and forwards v1 events published to `debuglens/v1/<device-id>/events` to
  `POST /api/v1/events`, with each device's token from a token file (ADR-009).
- At-least-once delivery: QoS 1 in a persistent session, acknowledgements in
  arrival order only after the API answered, redelivery after reconnects.
- TLS by default for remote brokers, broker credentials, throttled logging of
  dropped messages.

## Phase 4: Operator access and retention (Done)

- Operator tokens managed with `debuglens-api operators` (`add`, `list`,
  `rotate`, `revoke`), stored only as hashes and never interchangeable with
  device tokens (ADR-010).
- Read-only query API for operators: `GET /api/v1/operators/me`,
  `GET /api/v1/devices`, and `GET /api/v1/events` with filters and cursor
  pagination.
- Readiness probe covering the database: `GET /api/v1/health/ready`.
- Retention per event kind (off unless configured), counted from receipt, and
  `debuglens-api devices delete` for one device's data.
- Dashboard sign-in with an operator token, and the first real data in the
  Devices and Events pages.

## Phase 4b: PostgreSQL (Done)

- PostgreSQL storage adapter behind the existing storage ports, selected with
  `DEBUGLENS_API_POSTGRESQL_URL`; SQLite stays the default (ADR-011).
- Optional extra `debuglens-api[postgresql]` (psycopg 3 and psycopg-pool),
  automatic schema migrations under an advisory lock, and a connection pool.
- TLS with certificate verification for servers on other machines; the
  password is kept out of the URL and never logged.
- Storage tests on both backends, and CI against PostgreSQL 15 and 19.

## Phase 5: Detection rules (Done)

- Declarative, versioned rule format (TOML, rule format version 1 with a JSON
  Schema) evaluated locally: rules are data, never executable code, and use no
  regular expressions (ADR-012).
- Conditions on event fields and attributes, thresholds of matching events per
  device within a time window, and `debuglens-api rules check`.
- Background evaluation of newly stored events; findings that reference the
  events that triggered them, on SQLite and PostgreSQL.
- Read-only `GET /api/v1/rules` and `GET /api/v1/findings`, and the Rules and
  Findings pages in the dashboard. Example rules in `examples/rules/`.

## Phase 6: Correlation and incident hypotheses (Done)

- Incidents that group related findings: by device and time window
  (`DEBUGLENS_API_CORRELATION_WINDOW_SECONDS`), and across devices by W3C trace
  context and parent events, correlated in the background (ADR-013).
- Deterministic root-cause hypotheses that cite their evidence: declared
  relations between rules (`[[hypotheses]]` in the rule files), the first
  warning or worse in a trace, and the order in time.
- A trace index on stored events, so incidents show the events of their traces,
  including events that no rule matched.
- Read-only `GET /api/v1/incidents` and `GET /api/v1/incidents/{incident_id}`,
  and the Incidents pages in the dashboard.

## Phase 7: Incident Capsule (Done)

- A self-contained, exportable bundle of the evidence, findings, and hypotheses
  for one incident, for sharing and offline review (ADR-014): a ZIP file with a
  manifest, the incident, its events as stored (evidence and trace context, up
  to 10,000 events), the rule definitions, a static offline report, and SHA-256
  checksums. Capsule format version 1 with a JSON Schema.
- `GET /api/v1/incidents/{incident_id}/capsule` for operators, every export
  logged, and an "Export capsule" button on the dashboard's incident page.

## Phase 8: Optional AI analysis (Done)

- An AI provider port with a local provider (a model on an Ollama server, through
  the standard library) and a remote one (Claude through Anthropic's SDK, in
  the optional extra `debuglens-api[anthropic]`); off unless
  `DEBUGLENS_API_AI_PROVIDER` is set (ADR-015).
- A minimized, redacted brief of an incident, with labels in place of ids,
  bounded to 64 KiB. Operators review exactly what would be sent and approve it
  by its SHA-256 digest.
- Analyses run in the background and are stored with the exact request: a
  summary and a ranking of the deterministic hypotheses, every statement citing
  evidence that the API checks. They are labeled as AI-generated and advisory,
  and deleted with the evidence they hold.
- The AI analysis endpoints, and an "AI analysis" panel on the dashboard's
  incident page.

## Phase 9: Operator roles and audit log (Done)

- Three fixed operator roles (ADR-016): viewers read stored data, responders
  also export Incident Capsules and request AI analyses, and admins also read
  the audit log. New operators are viewers; operators registered before are
  admins. Roles are set on the API host (`debuglens-api operators add --role`,
  `operators set-role`), and the API refuses what a role does not permit with
  `403`.
- An append-only audit log of device and operator administration, deletions
  (devices and retention runs), capsule exports, AI analysis requests, and
  requests refused for a role, written in the same transaction as each change.
  Optional retention (`DEBUGLENS_API_AUDIT_RETENTION_DAYS`).
- `GET /api/v1/audit-log` for admins, `debuglens-api audit list` (a table or
  JSON lines), and an "Audit log" page in the dashboard, whose controls follow
  the operator's role.

## Phase 10: Restart-safe SDK buffer (Done)

- `FileBuffer` (ADR-017): the SDK's `EventSender` keeps undelivered events in a
  SQLite file through the standard library, so that they survive restarts,
  crashes, and (by default) power cuts, and sends them first after a restart.
  Opt-in with a path; the in-memory buffer stays the default.
- Bounded by event count and document bytes, dropping the oldest waiting
  events, never a batch in flight; events stored after redaction; one process
  per file; foreign or newer files refused and left unchanged.
- `examples/sdk/send_events.py` keeps its events in `DEBUGLENS_BUFFER_FILE`
  when it is set.

## Phase 11: Release readiness (In progress)

- OpenTelemetry log ingestion over OTLP/HTTP (ADR-018), done:
  `POST /api/v1/otlp/v1/logs` accepts binary Protobuf and JSON, optionally
  compressed, from devices with a device token, and stores each record as a log
  event of that device, so that applications already using OpenTelemetry need
  no DebugLens SDK. Decoded with the standard library, bounded, redacted, and
  idempotent; `examples/otel/send_logs.py` uses the official SDK.
- Statistical anomaly detection (ADR-019), done: `[[anomalies]]` tables in rule
  files watch one telemetry metric with a baseline per device (rolling median
  and MAD, or EWMA), with a cold start, thresholds, and directions; anomalous
  readings become findings of kind `anomaly` with their numbers and an
  explanation, never more severe than warning.
- Container images and Docker Compose, done: images for the API, the
  dashboard (nginx, forwarding `/api/`), and the MQTT bridge, as unprivileged
  users with read-only file systems; `docker-compose.yml` with PostgreSQL,
  volumes, health checks, loopback-only ports, and an optional `mqtt` profile;
  `docs/docker.md`. The `CI (containers)` workflow builds the images and starts
  the stack with PostgreSQL on every push; the `mqtt` profile is built but not
  started there.
- A device simulator, done: `debuglens-simulator` (`apps/simulator`) runs
  seeded simulated devices with heartbeats, temperature, CPU and memory,
  network outages with late delivery, application errors, logins and guessing
  attacks, firmware updates, and abnormal readings, sent with the SDK; `story`
  sends one incident that the example rules turn into three findings and three
  hypotheses; `register` registers the devices on the API host.
- Integration status, done: `GET /api/v1/integrations` and the dashboard's
  Integrations page report the database, HTTP ingestion, the SDK, the MQTT
  bridge, OpenTelemetry, and AI analysis as connected, disconnected,
  configured, not configured, disabled, or unsupported, from checks and
  observed traffic, never from configuration alone.
- End-to-end tests, done: Playwright drives the dashboard against the real API
  (a fresh installation, the incident workflow to an exported capsule, roles,
  invalid and revoked tokens, session storage, an unreachable API, phones and
  desktops); locally on Microsoft Edge, in CI on Chromium.
- Security review and CI, done: dependency audits, a secrets scan against a
  reviewed baseline, CodeQL, and a workflow that builds the container images and
  starts the Compose stack; `debuglens-api capsule verify` checks handed-over
  capsules; `docs/security/release-review.md` records the review. All five
  workflows run on GitHub on every push, and they passed for `main` (last
  checked on 2026-12-04).
- Documentation for users, done: a user guide whose PowerShell commands were
  run before the release, a Windows guide, troubleshooting, and the release
  process with SBOMs.
- Linux onboarding after the first run on Fedora, done: `debuglens-api` checks
  its port before the server starts and warns about `DEBUGLENS_API_*` variables
  that are not settings; the dashboard explains an empty incident list, and the
  integration status says what to do next (`next_step`); bash next to the
  PowerShell commands, Mosquitto on Fedora in the troubleshooting guide, a
  deployment guide for a Linux server with systemd and a TLS proxy (not tested
  on Linux), and a README that explains the purpose and every installation
  option on Windows and Linux.
- Still open before 0.1.0 is released: the publication steps in
  `docs/releasing.md`.

## Cross-cutting work

- Limiting operators to devices, and administering devices and operators over
  HTTP.
- Packaging for deployment: gateway-friendly builds and TLS configuration
  (container images and Docker Compose are part of Phase 11).
- Release process: versioning, signed artifacts, SBOM, PyPI publication of the
  SDK.

## Non-goals

DebugLens Edge will not:

- scan networks or actively probe devices,
- send commands to devices or remediate automatically,
- require a cloud service or send telemetry about its users,
- require AI for any core capability.
