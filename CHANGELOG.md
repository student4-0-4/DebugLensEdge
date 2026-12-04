# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the packages follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html)
(with the usual 0.x caveat: minor versions may contain breaking changes, which
are always listed here). Nothing has been released yet.

## [Unreleased]

### Added

- Phase 1 repository foundation: monorepo with a uv workspace (Python) and a
  pnpm workspace (frontend), committed lockfiles, and shared tool
  configuration.
- Python SDK `debuglens` 0.1.0: installable, typed (`py.typed`) package with no
  runtime dependencies, exposing `debuglens.__version__` and `debuglens.version`.
  Import boundaries enforced by Ruff rules and an import-isolation test.
- API service `debuglens-api` 0.1.0 (FastAPI): `GET /api/v1/health/live`,
  environment-based settings (`DEBUGLENS_API_*`), CORS allowlist that rejects
  wildcards, structured JSON or console logging without client addresses or
  query strings, explicit opt-out of FastAPI's native telemetry, and the
  `debuglens-api` command.
- Dashboard 0.1.0 (React, TypeScript, Vite, Tailwind CSS): application shell
  with accessible navigation, Overview, Devices, Events, Incidents, Rules, and
  Settings pages, live API connection state (connecting, connected,
  disconnected, error), and explicit empty states for capabilities that do not
  exist yet.
- Draft event contract v1 (`schemas/event-v1.schema.json`) with example events
  and contract tests.
- Architecture documentation, ADR-001 to ADR-006, API and event contracts, and
  security baseline.
- Governance documents, issue and pull request templates, Dependabot
  configuration, pre-commit hooks, and GitHub Actions CI for Python and the
  frontend, with actions pinned to commit SHAs.
- `scripts/verify_sdk_wheel.py`: installs the SDK wheel into a clean virtual
  environment without network access and smoke-tests the import.
- Phase 2: event contract v1.0 (`schemas/event-v1.schema.json`), finalized from
  the draft, with normative rules beyond JSON Schema (64 KiB size limit,
  calendar-valid timestamps, finite numbers, unique member names, valid
  Unicode, no `null`) documented in ADR-007 and `docs/api/contracts.md`.
- SDK event model: `Event`, `Source`, `SdkInfo`, `Correlation`,
  `TelemetryPayload`, `LogPayload`, `ExceptionInfo`, `SecurityPayload`, and
  their enumerations, validated on construction; `EventValidationError` with
  JSON Pointer issues that never echo values; `to_dict`/`to_json`;
  `from_dict`/`from_json` hardened for untrusted input; UUIDv7 `new_event_id`;
  `ExceptionInfo.from_exception`; deterministic `Redactor` with default rules
  for secrets and e-mail addresses and an opt-in IPv4 rule.
- Contract tests (`tests/test_sdk_schema_contract.py`) keeping the SDK and the
  JSON Schema in sync.
- API: `POST /api/v1/events/validate` (validates one event with the SDK, stores
  nothing, 64 KiB limit) and RFC 9457 problem details for every error. The API
  now depends on the SDK.
- `examples/sdk/create_events.py`: building, validating, parsing, and redacting
  events.
- Phase 3: `POST /api/v1/events` ingests batches of 1 to 100 events (at most
  1 MiB, 64 KiB per event) from authenticated devices, stores each event once
  per `event_id`, and reports a result per event (`stored`, `duplicate`,
  `rejected`, `conflict`); bodies that are not a batch get a `422` problem with
  every issue (ADR-008).
- Device registration with per-device bearer tokens: `debuglens-api devices
  add|list|rotate|revoke`. Tokens are shown once and stored only as SHA-256
  hashes; every event must name the authenticated device in
  `source.device_id`.
- Per-device rate limiting of ingestion (`429` with `Retry-After`), configured
  with `DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE` (default 120).
- Local storage of devices and events in a SQLite database in
  `DEBUGLENS_API_DATA_DIR` (default `data/`), behind storage ports, with
  versioned schema migrations; the server opens it at startup.
- SDK delivery: `encode_batch`/`decode_batch` (`MAX_BATCH_EVENTS`,
  `MAX_BATCH_BYTES`), `HttpTransport` (HTTPS required except to loopback,
  redirects never followed), and `EventSender` (bounded buffer, batching,
  retries with exponential backoff and jitter honoring `Retry-After`, default
  redaction on submit, optional background thread), with `DeliveryResult`,
  `DeliveryStatus`, `DeliveryError`, `DeliveryErrorKind`, `FlushReport`, and the
  `Transport` protocol. The SDK attaches a `NullHandler` to its `debuglens`
  logger.
- `examples/sdk/send_events.py`: sending events to a running API.
- End-to-end test that registers devices with the CLI and delivers events with
  the SDK to a real server process.
- Phase 3b: MQTT bridge `debuglens-mqtt-bridge` 0.1.0 (`apps/mqtt-bridge`), a
  separate service that subscribes to `debuglens/v1/#` and forwards v1 events
  published to `debuglens/v1/<device-id>/events` to `POST /api/v1/events` with
  each device's token from a TOML token file (ADR-009). QoS 1 in a persistent
  session, acknowledgements in arrival order only after the API answered,
  per-device batching and backoff, TLS by default for remote brokers, broker
  credentials, and throttled warnings for dropped messages. Configured with
  `DEBUGLENS_BRIDGE_*` variables; depends on `paho-mqtt`.
- `examples/mqtt/publish_events.py`: publishing events as a device over MQTT.
- Tests for the bridge, including a minimal MQTT 3.1.1 test broker and an
  end-to-end test from a publishing device through the bridge to the API.
- Phase 4: operator tokens (`dlo_` prefix, stored as SHA-256 hashes) managed
  with `debuglens-api operators add|list|rotate|revoke`; device and operator
  tokens are never accepted in place of each other (ADR-010).
- Read-only query API for signed-in operators: `GET /api/v1/operators/me`,
  `GET /api/v1/devices` (status, event count, last receipt), and
  `GET /api/v1/events` (filters by device, kind, minimum severity, and time;
  newest first; opaque cursor pagination; at most 100 per page).
- Readiness probe `GET /api/v1/health/ready` that checks the database.
- Retention per event kind, off unless configured
  (`DEBUGLENS_API_RETENTION_DAYS_TELEMETRY`, `..._LOG`, `..._SECURITY`),
  counted from receipt and applied at startup and hourly in small
  transactions.
- `debuglens-api devices delete <device-id> --yes` deletes a device and its
  events; `devices list` shows when each device's latest event arrived.
- Database schema version 2 (operators table, indexes for queries and
  retention), migrated automatically.
- Dashboard: sign-in page for operator tokens (kept in the tab's session
  storage only), sign-out in the top bar, a device table, and an event list
  with filters, "Load more", and the stored JSON of each event.
- Phase 4b: PostgreSQL storage (ADR-011). Setting `DEBUGLENS_API_POSTGRESQL_URL`
  stores devices, operators, and events in PostgreSQL instead of SQLite, for
  the server and the `devices` and `operators` commands; SQLite stays the
  default. Needs the optional extra `debuglens-api[postgresql]` (psycopg 3 and
  psycopg-pool). The password comes from `DEBUGLENS_API_POSTGRESQL_PASSWORD` or
  a PostgreSQL password file, never from the URL; servers on other machines
  need TLS with certificate verification unless
  `DEBUGLENS_API_POSTGRESQL_ALLOW_INSECURE=true`. The schema is created and
  migrated automatically, and requests use a connection pool.
- The storage tests run against both backends. PostgreSQL tests start a
  throwaway cluster from a local installation (`DEBUGLENS_TEST_POSTGRESQL_BIN`)
  or use an existing server (`DEBUGLENS_TEST_POSTGRESQL_URL`); CI runs them
  against PostgreSQL 15 and 19.
- Phase 5: detection rules (ADR-012). Rule files (TOML, rule format version 1,
  `schemas/rules-v1.schema.json`) in `DEBUGLENS_API_RULES_DIR` hold conditions
  on event fields and attributes (`equals`, `one_of`, `none_of`, `contains`,
  `starts_with`, `above`, `at_least`, `below`, `at_most`; no regular
  expressions) and an optional threshold of matching events per device within
  a time window. The API loads them at startup and refuses invalid files;
  `debuglens-api rules check [DIRECTORY]` validates them beforehand.
- Background evaluation of newly stored events in batches, one transaction
  each, one evaluator at a time; findings group one rule's matches on one
  device and reference their evidence events. Schema version 3 (SQLite) and 2
  (PostgreSQL) add the evaluation queue, rule matches, and findings.
- Read-only `GET /api/v1/rules`, `GET /api/v1/findings` (filters by rule,
  device, and minimum severity; cursor pagination), and
  `GET /api/v1/findings/{finding_id}` (with up to 100 evidence events) for
  operators.
- Dashboard: a Rules page that describes each loaded rule in words, and a
  Findings page with filters, "Load more", and each finding's evidence.
- Example rules in `examples/rules/` (none active by default), validated by a
  pre-commit hook, and contract tests that keep the rules schema and the loader
  in agreement; `examples/sdk/send_login_failures.py` sends failed logins to
  try them.
- Phase 6: correlation and incident hypotheses (ADR-013). Findings are grouped
  into incidents in the background: findings of one device whose activity is
  at most `DEBUGLENS_API_CORRELATION_WINDOW_SECONDS` (default 1800) apart, and
  findings of any devices whose evidence shares a W3C trace id or a parent
  event. Incidents that a finding relates merge into the oldest one, whose id
  the merged ids keep leading to. Findings recorded before the upgrade are
  correlated too.
- Deterministic root-cause hypotheses for every incident, strongest first, each
  citing the events it rests on: declared relations between rules, the first
  event of severity warning or higher in a trace of the evidence, and the order
  in time. No numeric confidence; nothing acts on them.
- Hypothesis rules: `[[hypotheses]]` tables in the rule files (rule format
  version 1, a new optional key) declare that findings of one rule can cause
  findings of another (`cause`, `effect`, `max_delay_seconds`, `same_device`).
  `debuglens-api rules check` lists them, and `GET /api/v1/rules` returns them
  as `hypothesis_rules`.
- A trace index on stored events: incidents show the stored events of their
  traces, including events that no rule matched. Schema version 4 (SQLite) and
  3 (PostgreSQL) add it, with incidents, hypotheses, incident aliases, the
  correlation queue, and the findings' trace and parent references.
- Read-only `GET /api/v1/incidents` (filters by device and minimum severity;
  cursor pagination) and `GET /api/v1/incidents/{incident_id}` (findings,
  hypotheses, cited events, and trace context) for operators.
- Dashboard: an Incidents page with filters and "Load more", and a page per
  incident with its hypotheses in words, their cited evidence, its findings,
  and its trace context; the Rules page describes the hypothesis rules.
- Example hypothesis rules in `examples/rules/hypotheses.toml`, and
  `examples/sdk/send_overheating_incident.py`, which sends a short overheating
  story in one trace to try them.
- Phase 7: Incident Capsule (ADR-014). `GET /api/v1/incidents/{incident_id}/capsule`
  exports an incident as a ZIP file for sharing and offline review:
  `capsule.json` (manifest: export time and operator, counts, limits, and the
  SHA-256 digest of every file), `incident.json` (incident, findings,
  hypotheses), `events.jsonl` (evidence and trace context, byte for byte as
  stored), `rules.json` (the rule and hypothesis rule definitions involved), a
  static `report.html` without scripts or external resources, and
  `SHA256SUMS`. Capsule format version 1 with `schemas/capsule-v1.schema.json`
  and contract tests.
- Capsules hold at most 1,000 findings, 10,000 events, and 50 MiB of event
  documents, and say when the limits left something out. Every export is
  logged with the operator's name, the incident id, and counts.
- Dashboard: an "Export capsule" panel on the incident page, with a notice
  that a capsule contains event content as stored.
- Phase 8: optional AI analysis of incidents (ADR-015), off unless
  `DEBUGLENS_API_AI_PROVIDER` is set. Providers: `ollama`, a model on an Ollama
  server that the operator runs (standard library only), and `anthropic`,
  Claude through Anthropic's official SDK in the new optional extra
  `debuglens-api[anthropic]` (default model `claude-opus-5-5`, structured
  output, adaptive thinking, Anthropic's server-side refusal fallback). New
  settings `DEBUGLENS_API_AI_MODEL`, `..._AI_OLLAMA_URL`, `..._AI_ANTHROPIC_URL`,
  `..._AI_ANTHROPIC_API_KEY`, `..._AI_TIMEOUT_SECONDS`, and
  `..._AI_ALLOW_INSECURE`.
- A provider receives a brief of the incident: up to 40 findings, its
  hypotheses, and up to 60 events reduced to their essentials, after the SDK's
  default redactor, at most 64 KiB, with labels in place of the ids of events,
  findings, incidents, and traces. The answer is a summary and a ranking of
  the deterministic hypotheses; every statement must cite labels that were
  sent, and what fails the checks is left out and counted.
- API: `GET /api/v1/ai/provider`,
  `GET /api/v1/incidents/{incident_id}/analysis-request` (exactly what would be
  sent, with its SHA-256 digest), `POST /api/v1/incidents/{incident_id}/analyses`
  (requests an analysis by quoting that digest), and
  `GET /api/v1/incidents/{incident_id}/analyses` and
  `GET /api/v1/analyses/{analysis_id}`. Analyses run one at a time in the
  background and are stored with the exact request and the raw answer: SQLite
  schema version 5, PostgreSQL schema version 4.
- Dashboard: an "AI analysis" panel on the incident page, after the
  hypotheses: who would receive the brief, a review of the exact request before
  anything is sent, and the analyses, labeled as AI-generated advice, with
  their citations, what the checks left out, and the request that was sent.
- Phase 9: operator roles and an audit log (ADR-016). Roles `viewer` (reads
  stored data), `responder` (also exports Incident Capsules and reviews and
  requests AI analyses), and `admin` (also reads the audit log), set with
  `debuglens-api operators add <name> --role <role>` and the new
  `debuglens-api operators set-role <name> <role>`. The API answers what a role
  does not permit with `403` and `"reason": "insufficient_role"`.
- An append-only audit log, written in the same transaction as each change:
  device and operator registration, token rotation, revocation, deletion, and
  role changes (with the host account that ran the command), retention runs
  that deleted something, capsule exports, AI analysis requests, and requests
  refused for a role. Entries never hold tokens or event content; a database
  trigger refuses updates. SQLite schema version 6, PostgreSQL schema version 5.
  New setting `DEBUGLENS_API_AUDIT_RETENTION_DAYS` (off by default).
- `GET /api/v1/audit-log` (admins): newest first, filtered by action, actor,
  target, and outcome, with cursor paging; `debuglens-api audit list` prints
  the same as a table or as JSON lines (`--json`).
- Dashboard: an "Audit log" page for admins; the capsule export and the AI
  analysis request appear only for roles that permit them, and the top bar
  shows the role.
- Phase 10: a restart-safe SDK buffer (ADR-017). `FileBuffer(path)` keeps the
  events of an `EventSender` (`EventSender(transport, buffer=FileBuffer(path))`)
  in a SQLite file through the standard library: they survive restarts and
  crashes, and with the default `sync="full"` power cuts, and are sent first,
  with their original event ids, after a restart. Limits by event count and
  document bytes (`max_events`, `max_bytes`) drop the oldest waiting events,
  never a batch in flight. The file is created readable by its owner only on
  POSIX, used by one process at a time, and refused (and left unchanged) when
  it belongs to something else, a newer SDK wrote it, or it is damaged
  (`FileBufferError`); errors name their cause (a full disk, a read-only or
  damaged file, a file in use). `MemoryBuffer` is the default buffer, as
  before.
- `examples/sdk/send_events.py` keeps its events in the file that
  `DEBUGLENS_BUFFER_FILE` names, so that undelivered events are sent the next
  time it runs.
- Phase 11: OpenTelemetry log ingestion (ADR-018). `POST /api/v1/otlp/v1/logs`
  accepts OTLP/HTTP log export requests in binary Protobuf or JSON, optionally
  gzip- or deflate-compressed, from devices with a device token (point an
  OTLP/HTTP exporter at `http://<api>/api/v1/otlp`). Each record becomes a log
  event of the device: body, severity, times, trace and span ids, the
  instrumentation scope, `exception.*`, `service.name`, `telemetry.sdk.*`, and
  the record's, scope's, and resource's attributes are mapped as documented in
  `docs/api/contracts.md`, and the SDK's default redaction runs before
  storage. Event ids derive from the request's content, so retried requests
  are stored once; records of a resource whose `device.id` names another
  device are rejected in a partial success. Requests are bounded (4 MiB before
  and after decompression, 1,000 records, 300,000 attributes and values,
  nesting depth 32), share the device's rate limit, and errors answer with a
  `google.rpc.Status`. Both encodings are read with the standard library;
  `DEBUGLENS_API_OTLP_ENABLED=false` switches the receiver off.
- Phase 11: statistical anomaly detection (ADR-019). `[[anomalies]]` tables in
  rule files declare detectors for one telemetry metric (optionally a unit,
  event name, and component), each with a baseline per device: the device's
  `baseline_samples` latest readings, within `max_age_seconds` when set. A
  reading is compared with it by the rolling median and MAD (`mad`, default)
  or the exponentially weighted mean and deviation (`ewma`, with `alpha`), and
  is anomalous when its score (the deviation in units of the baseline's scale)
  exceeds `threshold` on a watched `direction` and its deviation exceeds
  `min_deviation`; no verdict before `min_samples` readings (the cold start).
  Anomalous readings become findings of kind `anomaly` (severity `info`,
  `notice`, or `warning` only), grouped by `window_seconds`, evaluated with
  the rules in the same step, and correlated like rule findings; hypothesis
  rules may name detectors. Every reading and its assessment is stored
  (`metric_samples`; SQLite schema 7, PostgreSQL schema 6) and deleted with
  its event.
- Findings carry `kind` (`rule` or `anomaly`) over HTTP and in Incident
  Capsules; `GET /api/v1/findings/{finding_id}` gives each anomalous reading's
  assessment (method, value, center, scale, deviation, score, threshold,
  baseline size, and an explanation in words, never a probability);
  `GET /api/v1/rules` lists `anomaly_detectors` with their readings; capsules
  hold the assessments and the detectors' definitions and explain each
  anomalous reading in the report; `debuglens-api rules check` lists the
  detectors. The dashboard labels anomaly findings, shows the numbers behind
  each reading, and lists the detectors on the Rules page.
  `examples/rules/anomalies.toml` holds two example detectors.
- Container images (`apps/api/Dockerfile`, `apps/dashboard/Dockerfile` with
  `nginx.conf`, `apps/mqtt-bridge/Dockerfile`) and `docker-compose.yml`: the
  API on PostgreSQL 17 with the dashboard in front, volumes, health checks,
  ports on the host's loopback interface only, unprivileged users, read-only
  root file systems, no capabilities, and an optional `mqtt` profile with
  Mosquitto (users and a per-device ACL, `deploy/mosquitto/`) and the bridge.
  The images install the exact versions and hashes of `uv.lock` and pin their
  base images by digest; `.env.docker.example` and `docs/docker.md` describe
  the setup, TLS through a reverse proxy, backups, and upgrades. The
  `CI (containers)` workflow builds the images and starts the stack on every
  push; the `mqtt` profile is built but not started there.
- A device simulator, `debuglens-simulator` (`apps/simulator`, a new
  workspace member that depends on the SDK only). `run` simulates 1 to 1000
  devices (`--devices`, `--prefix`) every `--interval` seconds, for a
  `--duration` or a number of `--ticks` or until Ctrl+C or SIGTERM (the
  current interval finishes and buffered events get a final delivery
  attempt), with the scenarios heartbeat, temperature, resources, network
  (outages whose events arrive late), application, authentication (with
  guessing attacks), firmware, and anomalies (`--scenarios`), seeded per
  device (`--seed`); `--dry-run` prints the events as JSON lines. `story`
  sends one incident (a stalled fan, overheating, and ten errors in one
  trace) that the example rules turn into three findings and three
  hypotheses; `register` registers the devices with `debuglens-api devices
  add` on the API host and writes `simulator-tokens.toml` without showing
  the tokens. Every simulated event carries `simulated = true`; plain HTTP is
  allowed only to this machine.
- `examples/otel/send_logs.py` sends a short MQTT outage through the official
  OpenTelemetry SDK and OTLP/HTTP exporter, and
  `examples/otel/export-logs-request.json` is a sample OTLP/JSON request;
  `docs/opentelemetry.md` explains exporters, the Collector, the mapping, and
  troubleshooting.
- `GET /api/v1/integrations` and the dashboard's Integrations page: the state
  (`connected`, `disconnected`, `configured`, `not_configured`, `disabled`, or
  `unsupported`) of the database, HTTP ingestion, the SDK, the MQTT bridge,
  OpenTelemetry logs, OpenTelemetry traces and metrics (unsupported), and AI
  analysis, with the reason in words. A state comes from a database check made
  for the request, from the ingestion traffic that the API process accepted
  since it started (connected within 15 minutes; counted in memory per channel,
  told apart by the `User-Agent`, which is neither logged nor stored), or from
  the latest finished AI analysis, never from configuration alone; the AI
  provider is never contacted for it.
- SDK: `HttpTransport(..., user_agent="my-gateway/1.2")` names the sending
  application in the `User-Agent` header before `debuglens-python/<version>`.
  The MQTT bridge sends as `debuglens-mqtt-bridge/<version>` and the simulator
  as `debuglens-simulator/<version>`.
- `debuglens-api capsule verify <file>.zip` checks that an Incident Capsule is
  intact without trusting it: it reads the ZIP without extracting it, opens and
  runs none of its files, needs no database, settings, or network, refuses
  archives that are not shaped like a capsule or exceed what an export holds
  (ZIP bombs included), compares every file with `SHA256SUMS` and the manifest,
  and shows the manifest's text without control characters. It exits with 1
  when the capsule is not intact.
- A test against a real server process analyzes the example incident with
  Claude through Anthropic's SDK, against a fake Messages API on this machine
  (no data reaches Anthropic): nothing is sent before an operator approves the
  request, the request is the reviewed one, only the configured key is used,
  and the key appears in no log. Both AI tests now also check the integration
  status (configured before the analysis, connected after it).
- CI: the `Security` workflow audits the locked dependencies (pip-audit with the
  OSV database for every Python package; `pnpm audit`, failing on high and
  critical advisories), scans the tracked files for secrets with detect-secrets
  against the reviewed findings in `.secrets.baseline`, and runs CodeQL for
  Python, TypeScript, and the workflows, on every push and weekly.
  `CI (containers)` builds the images, starts the Compose stack, and checks the
  health endpoints, the dashboard, and its API proxy. In pre-commit,
  `scripts/update_secrets_baseline.py --check` runs detect-secrets without
  rewriting the baseline (detect-secrets' own hook writes Windows paths into
  it); without `--check`, the script refreshes the baseline with "/" in paths
  on every operating system.
- Documentation for users: `docs/user-guide.md` (quick start with the
  simulator, operators and roles, devices, sending events with the SDK, plain
  HTTP, MQTT, and OpenTelemetry, rules, the dashboard, the API from
  PowerShell, Incident Capsules, AI analysis, the audit log, integrations,
  retention, backups, upgrades, a security checklist, and known limitations;
  its PowerShell commands were run against a real API on Windows PowerShell
  5.1, except those it marks), `docs/windows.md`, `docs/troubleshooting.md`
  (moved out of the development guide and extended), and `docs/releasing.md`
  (versions, release checks, builds, CycloneDX SBOMs with `cyclonedx-py` and
  `pnpm sbom`, and publishing steps).
- `docs/releases/0.1.0.md`: draft release notes for 0.1.0, with what was and
  was not verified before the release.
- The packages' metadata (`[project.urls]`) and the installation instructions
  name the GitHub repository, `https://github.com/student4-0-4/DebugLensEdge`.
- `pnpm test:coverage`: the dashboard's unit tests with V8 coverage of `src`
  and an HTML report in `apps/dashboard/coverage` (`@vitest/coverage-v8`, a
  development dependency pinned to Vitest's version).
- The MQTT bridge guide asks for a broker user of the bridge's own, because
  some brokers keep sessions only for authenticated clients (amqtt drops an
  anonymous client's session, and its queued messages, when it disconnects);
  it also records the check against amqtt 0.12.2 made before 0.1.0.
- `docs/security/release-review.md`: the security review before the first
  release (dependency audits, secrets in the history and the files, static
  analysis, logs, AI providers, the dashboard), with the accepted risks.
- End-to-end tests with Playwright (`pnpm test:e2e`, `apps/dashboard/e2e`): the
  real API on SQLite in a throwaway directory and the dashboard's dev server, on
  ports of their own; devices and operators registered with `debuglens-api`;
  the simulator's incident story. They cover empty states on a fresh
  installation, the workflow from events to an exported capsule and its audit
  entry, the three roles, invalid and revoked tokens, session storage, an
  unreachable API, and every page on a phone and a desktop. Locally they use
  the installed Microsoft Edge; the new `CI (end-to-end)` workflow runs them
  with Playwright's Chromium.
- `debuglens-api` warns about `DEBUGLENS_API_*` variables, in the environment
  or in `.env`, that are not settings of the API: Settings ignores them, so a
  misspelled name (for example `DEBUGLENS_API_RULES_IR`) silently kept the
  default. The server logs the names at startup, and the management commands
  print them, also next to a configuration error; values are never shown.
  `DEBUGLENS_API_URL`, read by the simulator and the examples, is not reported.
  The log record "detection rules not configured" and `rules check` without a
  directory say how to load the example rules (`examples/rules`).
- Bash equivalents for Linux and macOS next to the PowerShell commands of the
  user guide, the troubleshooting guide, the OpenTelemetry guide, the examples,
  and the READMEs of the API, the MQTT bridge, the simulator, and the Docker
  guide (`export`, `curl` with `python3 -m json.tool`, `sha256sum -c`, `cp -a`,
  `ss` and `lsof` to find what uses a port); commands that are the same in both
  shells are shown once. The user guide's bash blocks were run in Git Bash on
  Windows, not on Linux or macOS.
- The dashboard's Incidents page, when it has no incidents to show, says when
  the API runs without detection rules (`rules_configured` of
  `GET /api/v1/rules` is false) and how to load them (`DEBUGLENS_API_RULES_DIR`,
  for example `examples/rules`), or that no rule or anomaly detector is
  enabled; without filters it also names `debuglens-simulator story` for an
  example incident. The HTTP contract is unchanged.
- `GET /api/v1/integrations` gives each integration a `next_step`: one sentence
  on what to do next (how to start an optional channel, what to check when
  traffic stopped or the database fails, how to switch on AI analysis or check
  Ollama before a request, or that `unsupported` is final), `null` when it is
  connected. It is a new response field, compatible within `/api/v1`, and the
  states keep their meaning. The dashboard's Integrations page shows it on each
  card that is not connected.
- `docs/deployment.md`: running DebugLens Edge on a Linux server without
  containers, with the API on `127.0.0.1` and TLS at a reverse proxy: an
  installation with `uv sync --all-packages --frozen --no-dev` and the
  dashboard's build, Caddy and nginx configurations that serve the dashboard
  with its security headers and forward `/api/`, and SELinux and firewalld
  steps for Fedora. The proxy configurations are marked as not tested: no
  Linux, Caddy, or nginx was available.
- The deployment guide's systemd units for the API and the MQTT bridge: an
  account for each, settings in `/etc/debuglens/*.env` readable only by root
  and the service, `StateDirectory` for the API's data, sandboxing
  (`ProtectSystem=strict`, `NoNewPrivileges`, and more), and restarts on
  failure that stop at exit code 2 (invalid settings); management commands
  run as the service's account through `systemd-run`. Not tested: no systemd
  was available.
- The troubleshooting guide has a section on Mosquitto on Fedora: a failing
  `systemctl start mosquitto` (`journalctl -xeu mosquitto`, file permissions
  and SELinux labels), port 1883 in use, and a minimal configuration with an
  anonymous listener on the loopback interface, marked as for local tests
  only. It was not tested: no Fedora or Mosquitto was available.
- The simulator's guide, the user guide, and the troubleshooting guide say what
  to do when `gateway-01` or the simulated devices are registered already:
  `devices rotate` issues a new token (the message of `devices add` names it),
  `--prefix` registers other devices.

### Fixed

- A port that another program already used stopped the API only after
  uvicorn had logged `Application startup complete`, with an error such as
  `[Errno 98] ... address already in use` and exit code 3. `debuglens-api` now
  checks before it starts the server, binding the address the way the server
  will: it says which port is in use, how to find the program that uses it on
  Linux, macOS, or Windows, and how to choose another port, and exits with
  code 1.
- `cross-spawn` 7.1.2 replaces 7.0.6 in `pnpm-lock.yaml`: a critical advisory
  (GHSA-ghv9-86vm-4v8m, command injection on Windows when spawning batch files)
  affects the 7.0 line, which ESLint and other development tools used. Nothing
  in the built dashboard contains it.
- On Python 3.14, documents nested tens of thousands of levels deep were
  parsed instead of refused, because Python's JSON parser no longer runs out of
  recursion depth there (the `CI (Python)` workflow's first run on 3.14 found
  it). The SDK now refuses events and batches whose arrays and objects nest
  more than 64 levels deep, and the OTLP/JSON decoder those nested more than
  144 levels deep, before parsing and with the same message on every Python
  version.
- Pagination cursors longer than 256 characters are refused without being
  decoded; before, a deeply nested cursor could answer `500` on Python 3.13
  and older instead of `422`. The SDK's transport and the AI providers' replies
  treat JSON that is nested too deeply as malformed on every Python version.
- Reading a finding or an AI analysis logs the stored record's id instead of
  the path parameter, so nothing a client sends reaches the log (CodeQL's
  `py/log-injection`; the ids were validated before, so no log could be forged).
- The Settings page no longer scrolls sideways on phones: long values such as
  the API's URL wrap, and the panels may shrink to the screen (the end-to-end
  tests' first run in CI, on Chromium on Linux, found it).

### Changed

- The README explains what DebugLens Edge is for, with an example incident,
  and how to install it on Windows and on Linux: the tools, the first run in
  PowerShell and bash, and a table of every optional part (rules, simulator,
  SDK, MQTT with Mosquitto, OpenTelemetry, PostgreSQL, Ollama, Claude,
  retention, Docker, a Linux server) with how to switch it on and its guide.
  The architecture overview names Phase 11 as the current phase.
- Event contract v1 (from the draft): attribute values can no longer be `null`;
  `correlation` must not be empty; all-zero W3C trace and span ids are
  invalid; timestamps reject out-of-range times and leap seconds; text must not
  contain U+0000; patterns use `[0-9]` instead of `\d`.
- The SDK records its provenance as `debuglens-python` in `source.sdk.name`
  (the example event was updated accordingly).
- Error responses of the API (for example `404`) now use
  `application/problem+json` instead of FastAPI's default `{"detail": ...}`
  body.
- The dashboard's Overview lists ingestion, device registration, the MQTT
  bridge, browsing devices and events, retention, and PostgreSQL storage as
  available; the
  Devices and Events pages ask visitors who are not signed in to sign in.
- The CI workflow type-checks and builds the MQTT bridge package.
- CORS also allows the `Authorization` header for allowlisted origins (still
  `GET` only, without credentials), so the development dashboard can send
  operator tokens.
- `GET /api/v1/events` now lists stored events for operators, so other methods
  than `GET` and `POST` on that path are answered with `405`.
- The API's "event store opened" log record names the storage backend, and the
  `devices` and `operators` commands print the PostgreSQL URL instead of the
  SQLite path when PostgreSQL is configured.
- The development environment (`uv sync --all-packages`) installs the API's
  PostgreSQL extra, and Ruff keeps psycopg out of the SDK and the MQTT bridge.
- `debuglens-api devices delete` also deletes the device's findings and says
  how many; its messages use singular and plural forms correctly.
- The dashboard's Overview lists detection rules as available, and its
  navigation has a Findings page; the Rules page shows the loaded rules to
  signed-in operators instead of an empty state.
- A rule file may hold only `[[hypotheses]]` tables; a file with neither
  `[[rules]]` nor `[[hypotheses]]` is refused with "must hold at least one
  [[rules]] or [[hypotheses]] table". The `rules check` summary uses singular
  forms where they apply ("1 file", "1 is enabled").
- `debuglens-api devices delete` also deletes the incidents that the device's
  findings belong to; the other devices' findings in them are correlated
  again.
- The dashboard's Overview lists incident correlation as available and the
  Incident Capsule as planned; the Incidents page lists incidents to signed-in
  operators instead of saying that incident analysis is not active.
- The dashboard's Overview lists the Incident Capsule as available and the
  optional AI adapters as planned.
- The dashboard's Overview lists optional AI analysis as available.
- CORS allows `POST` with a `Content-Type` header on
  `/api/v1/incidents/{incident_id}/analyses` only, so that the dashboard can
  request AI analyses; every other path stays `GET` only for browsers.
- AI analyses are deleted with their incident, with any device whose events
  they hold, and by retention once an event they hold is deleted; when
  incidents merge, their analyses move along.
- The API caps the loggers of the Anthropic SDK and its HTTP client at
  warnings, because at debug level they would log request bodies.
- Ruff keeps the Anthropic SDK out of the SDK and the MQTT bridge, and the
  development environment installs the API's `anthropic` extra.
- New operators are viewers: exporting capsules and requesting AI analyses
  need `--role responder` or `admin`. Operators registered before roles existed
  become admins when the database is migrated.
- `GET /api/v1/operators/me` also returns the operator's `role` and
  `permissions`. The dashboard keeps them with the session, so sessions from
  before ask to sign in again.
- `debuglens-api operators list` shows each operator's role, and the
  `devices` and `operators` commands record what they change in the audit log.
  `devices delete --yes` reports the findings it actually deleted.
- The retention task's failure message reads "deleting expired data failed",
  since it also deletes expired audit entries.
- `EventSender` takes `buffer=` (a `MemoryBuffer` or a `FileBuffer`);
  `max_buffered` still sets the default in-memory buffer's limit but cannot be
  combined with `buffer`. `close()` also closes the buffer, and closing again
  changes nothing. A transport that raises something other than a
  `DeliveryError` no longer loses the batch it was sending: the events stay
  buffered and the exception propagates.
- The development environment installs OpenTelemetry's SDK, OTLP/HTTP exporter,
  and Protobuf bindings (with `types-protobuf`) for the OTLP tests and
  `examples/otel`; the API depends on none of them, and Ruff bans
  `opentelemetry` and `google.protobuf` imports in its source. The telemetry
  tests now check the API's and FastAPI's declared dependencies instead of the
  environment, and show that environment variables cannot switch FastAPI's
  exporters on even though an exporter is installed.
- `device_token`, `authenticated_device`, and `enforce_rate_limit` in
  `debuglens_api.api.v1.events` are public, for the OTLP receiver.
- The repository's hygiene test allows `.env.docker.example`, the Compose
  settings template, besides `.env.example`; Dependabot also proposes updates
  of the images' base images and of the Compose file's images.
- A rule file may hold `[[anomalies]]` tables only; a file with none of the
  three kinds of tables is refused with "must hold at least one [[rules]],
  [[hypotheses]], or [[anomalies]] table", and a hypothesis that names an
  unknown id with "is not the id of a rule or anomaly detector in the rule
  files". `debuglens-api rules check` no longer reports a directory of
  detector-only files as holding no rule files.
- `evaluate_pending_events` and `run_rule_evaluation` take the anomaly
  detectors (`anomalies=`), and `EvaluationReport` counts `anomalies`; the
  "finding created" log record names the finding's `kind`, and "detection
  rules loaded" counts the anomaly detectors.
- Dashboard: on phones the top bar shows the logo mark without the product
  name (which stays available to screen readers) and keeps "Sign out" on one
  line; the Overview's release capabilities no longer name a phase and list the
  integration status and the device simulator; `RequireOperator` takes an
  optional `explanation` for pages that do not show stored data.
- Vitest runs `src/**/*.test.{ts,tsx}` only; `apps/dashboard/e2e` holds the
  Playwright tests.
