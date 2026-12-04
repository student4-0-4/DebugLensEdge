# DebugLens Edge API (`debuglens-api`)

The HTTP API service of [DebugLens Edge](../../README.md), built with FastAPI
and Pydantic v2.

> **Status: Phase 11.** The service ingests event batches from registered
> devices, and OpenTelemetry log records over OTLP/HTTP, stores them in a local SQLite database or in PostgreSQL (validated
> with the [Python SDK](../../packages/python-sdk/README.md)'s event model),
> evaluates detection rules that turn stored events into findings, groups
> related findings into incidents with root-cause hypotheses, lets signed-in
> operators read devices, events, rules, findings, and incidents and export an
> incident as an Incident Capsule, and deletes expired events when retention is
> configured. When an AI provider is configured (off by default), an operator
> can have an incident summarized and its hypotheses ranked by a local Ollama
> model or by Claude, after reviewing exactly what is sent. Operators have
> roles, and an append-only audit log records administration, deletions,
> exports, AI analysis requests, and refusals.

## Endpoints

| Method | Path                       | Token    | Description                                         |
| ------ | -------------------------- | -------- | --------------------------------------------------- |
| GET    | `/api/v1/health/live`      | none     | Liveness probe. Returns `200` while serving.        |
| GET    | `/api/v1/health/ready`     | none     | Readiness probe: `200` while the database can be used, else `503`. |
| POST   | `/api/v1/events`           | device   | Stores a batch of 1 to 100 events (at most 1 MiB) from the token's device, once per event id, and reports what happened to each event. Rate-limited per device. |
| POST   | `/api/v1/otlp/v1/logs`     | device   | Stores OpenTelemetry log records (OTLP/HTTP, Protobuf or JSON, at most 4 MiB and 1,000 records) from the token's device as log events, once per record. Rate-limited per device, with the batch endpoint. |
| POST   | `/api/v1/events/validate`  | none     | Checks one event (JSON, at most 64 KiB) against the event contract v1.0 and reports every issue. Stores nothing. |
| GET    | `/api/v1/operators/me`     | operator | Names the signed-in operator, their role, and what it permits. |
| GET    | `/api/v1/devices`          | operator | Lists devices with status, event count, and last receipt. |
| GET    | `/api/v1/events`           | operator | Lists stored events, newest first, with filters and cursor pagination. |
| GET    | `/api/v1/rules`            | operator | Lists the loaded detection rules with their conditions and findings, and the hypothesis rules. |
| GET    | `/api/v1/findings`         | operator | Lists findings, newest first, by rule, device, and minimum severity. |
| GET    | `/api/v1/findings/{finding_id}` | operator | One finding with up to 100 of its evidence events. |
| GET    | `/api/v1/incidents`        | operator | Lists incidents, newest first, by device and minimum severity. |
| GET    | `/api/v1/incidents/{incident_id}` | operator | One incident with its findings, hypotheses, cited events, and trace context. |
| GET    | `/api/v1/incidents/{incident_id}/capsule` | responder | The incident as an Incident Capsule: a ZIP file for sharing and offline review. Recorded in the audit log. |
| GET    | `/api/v1/ai/provider`      | operator | Whether AI analysis is on, and which provider, model, and URL it uses. |
| GET    | `/api/v1/incidents/{incident_id}/analysis-request` | responder | Exactly what an AI analysis of the incident would send, with its SHA-256 digest. Sends nothing. |
| POST   | `/api/v1/incidents/{incident_id}/analyses` | responder | Requests an AI analysis, quoting the digest of the reviewed request; it runs in the background. Recorded in the audit log. |
| GET    | `/api/v1/incidents/{incident_id}/analyses` | operator | The incident's AI analyses, newest first. |
| GET    | `/api/v1/analyses/{analysis_id}` | operator | One AI analysis with the exact request that was sent and the raw answer. |
| GET    | `/api/v1/integrations`     | operator | The state of the database, HTTP ingestion, the SDK, the MQTT bridge, OpenTelemetry, and AI analysis, from a check and the traffic accepted since the API started, never from configuration alone. |
| GET    | `/api/v1/audit-log`        | admin    | The audit log, newest first, with filters and cursor pagination. |
| GET    | `/api/openapi.json`        | none     | OpenAPI document (development default only).        |
| GET    | `/api/docs`                | none     | Swagger UI (development default only; loads its assets from a CDN). |

In the Token column, "operator" means any signed-in operator, "responder" the
responder or admin role, and "admin" the admin role only; other roles get `403`.
Errors are RFC 9457 problem details (`application/problem+json`) that never
echo request input. The contracts are documented in
[docs/api/contracts.md](../../docs/api/contracts.md), the design in
[ADR-008](../../docs/architecture/decisions/ADR-008-authenticated-ingestion.md),
[ADR-010](../../docs/architecture/decisions/ADR-010-operator-access-and-retention.md),
[ADR-011](../../docs/architecture/decisions/ADR-011-postgresql-storage.md),
[ADR-012](../../docs/architecture/decisions/ADR-012-detection-rules.md),
[ADR-013](../../docs/architecture/decisions/ADR-013-correlation-and-hypotheses.md),
[ADR-014](../../docs/architecture/decisions/ADR-014-incident-capsule.md),
[ADR-015](../../docs/architecture/decisions/ADR-015-ai-incident-analysis.md),
[ADR-016](../../docs/architecture/decisions/ADR-016-operator-roles-and-audit-log.md), and
[ADR-018](../../docs/architecture/decisions/ADR-018-opentelemetry-log-ingestion.md).
The OpenTelemetry receiver answers errors with OTLP's `google.rpc.Status`
instead of problem details.

## Running

From the repository root:

```bash
uv sync --all-packages
uv run debuglens-api            # http://127.0.0.1:8000
uv run debuglens-api --reload   # restart on source changes (development only)
```

`python -m debuglens_api` is equivalent to `debuglens-api`. Run
`uv run debuglens-api --help` for all options.

The server opens (and creates, on first start) the database
`debuglens.sqlite3` in `DEBUGLENS_API_DATA_DIR` (default `data/` in the working
directory, git-ignored) and refuses to start if it cannot use it.

## Using PostgreSQL

SQLite is the default. To keep devices, operators, and events in PostgreSQL
instead, install the optional dependencies and point the API at a dedicated,
empty database:

```bash
pip install "debuglens-api[postgresql]"    # psycopg 3 (with libpq) and psycopg-pool
```

Then set, in the environment or in `.env`:

```ini
DEBUGLENS_API_POSTGRESQL_URL=postgresql://debuglens@db.example.com:5432/debuglens
# Or leave it unset and use a PostgreSQL password file (PGPASSFILE).
DEBUGLENS_API_POSTGRESQL_PASSWORD=<password>
```

The server and the `devices` and `operators` commands then use PostgreSQL; the
development environment (`uv sync --all-packages`) already includes the
dependencies. The API creates and migrates its tables itself, so its role must
be allowed to create tables in the database's schema. A new PostgreSQL database
starts empty: there is no tool to copy an existing SQLite database yet, so
register devices and operators there again.

- The URL must name the host and must not contain a password, so it can be
  shown in command output and logs. The password is never logged.
- A server on another machine is reached over TLS that verifies its
  certificate and host name (`sslmode=verify-full`). Give libpq the server's CA
  certificate, for example with `?sslrootcert=/etc/debuglens/postgresql-ca.pem`
  in the URL, or use `sslmode=verify-ca`. Anything weaker (`require`, `prefer`,
  `allow`, `disable`) is refused unless `DEBUGLENS_API_POSTGRESQL_ALLOW_INSECURE=true`.
- The adapter targets PostgreSQL 15 or newer (the versions the PostgreSQL
  project maintains). Other libpq parameters, such as `connect_timeout` or
  `application_name`, can be set in the URL.

The design is recorded in
[ADR-011](../../docs/architecture/decisions/ADR-011-postgresql-storage.md).

## Managing devices

Devices need a token to send events. Register each device on the API host;
the commands use the same configuration (and database) as the server and work
while it is running:

```bash
uv run debuglens-api devices add greenhouse-node-07     # prints the new token once
uv run debuglens-api devices list                       # status, last receipt, and event count
uv run debuglens-api devices rotate greenhouse-node-07  # new token; the old one stops working
uv run debuglens-api devices revoke greenhouse-node-07  # token stops working; events are kept
uv run debuglens-api devices delete greenhouse-node-07 --yes   # device and all its events, for good
```

Without `--yes`, `devices delete` only says how many events and findings it
would delete. Deleting a device also deletes the incidents that its findings
belong to; the other devices' findings in those incidents are grouped again.

The token is the only output on standard output, so it can be captured, for
example with `TOKEN=$(uv run debuglens-api devices add node-2)` in POSIX shells
or `$token = uv run debuglens-api devices add node-2` in PowerShell. It is
shown only once and cannot be recovered: only its hash is stored. Store it on
the device like a password. Device ids follow the event contract (letters,
digits, and `.`, `_`, `:`, `@`, `/`, `-`; at most 128 characters), and every
event a device sends must carry its id in `source.device_id`.

Commands exit with `0` on success, `1` when the device is unknown or already
registered, a deletion is not confirmed, or the database is unusable, and `2`
for invalid arguments or configuration.

## Receiving OpenTelemetry logs

Applications that log through OpenTelemetry send their records to
`/api/v1/otlp/v1/logs` with an OTLP/HTTP exporter and a device token; each
record becomes a log event of that device. Configure the exporter with the
standard variables:

```powershell
$env:OTEL_EXPORTER_OTLP_LOGS_ENDPOINT = 'http://127.0.0.1:8000/api/v1/otlp/v1/logs'
$env:OTEL_EXPORTER_OTLP_HEADERS = "Authorization=Bearer%20$env:DEBUGLENS_TOKEN"
```

```bash
export OTEL_EXPORTER_OTLP_LOGS_ENDPOINT=http://127.0.0.1:8000/api/v1/otlp/v1/logs
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer%20$DEBUGLENS_TOKEN"
```

The [OpenTelemetry guide](../../docs/opentelemetry.md) covers exporters, the
Collector, the mapping, and troubleshooting, and
[`examples/otel/send_logs.py`](../../examples/otel/send_logs.py) sends records
with the official Python SDK. `DEBUGLENS_API_OTLP_ENABLED=false` switches the
receiver off.

## Managing operators

Operators read stored data, in the dashboard or through the operator
endpoints, and their role says what else they may do (ADR-016):

| Role        | May                                                                        |
| ----------- | -------------------------------------------------------------------------- |
| `viewer`    | Read devices, events, rules, findings, incidents, and stored AI analyses.  |
| `responder` | Also export Incident Capsules, and review and request AI analyses.         |
| `admin`     | Also read the audit log.                                                   |

Register each operator on the API host; their token is printed once, like a
device token. New operators are viewers unless `--role` says otherwise:

```bash
uv run debuglens-api operators add alice                     # a viewer; prints the token once
uv run debuglens-api operators add bob --role responder
uv run debuglens-api operators list                          # names, roles, and status
uv run debuglens-api operators set-role alice admin          # from alice's next request on
uv run debuglens-api operators rotate alice                  # new token; the old one stops working
uv run debuglens-api operators revoke alice                  # token stops working
```

Operator tokens start with `dlo_`, device tokens with `dlt_`; neither works in
place of the other. Every role reads every device's data. Operators registered
before roles existed are admins: review their roles after upgrading. The
dashboard learns the role at sign-in, so it shows a changed role once the
operator signs in again. In the dashboard, the token is kept in the browser tab
only and forgotten when the tab closes.

## Audit log

The audit log records who changed what, what was deleted, and what left the
installation: device and operator registration, token rotation, revocation,
deletion, and role changes (with the account on the API host that ran the
command), retention runs that deleted something, capsule exports, AI analysis
requests, and every request refused because the operator's role does not
permit it. Each change is recorded in the same transaction as the change
itself, and no capsule is handed out without its entry. Entries never hold
tokens or event content.

```bash
uv run debuglens-api audit list                                    # the 50 newest entries
uv run debuglens-api audit list --outcome denied --limit 200       # refused requests
uv run debuglens-api audit list --action device.delete --json      # JSON lines
```

Admins also read it on the dashboard's Audit log page and with
`GET /api/v1/audit-log`. Entries are only added: nothing changes or deletes
them except retention (`DEBUGLENS_API_AUDIT_RETENTION_DAYS`, off by default),
which records how many it deleted, and the database refuses updates. Whoever
can write the database or its files can still alter the log; to keep a copy
away from the API host, save `debuglens-api audit list --json --limit 100000`
regularly.

## Detection rules

Rules turn stored events into findings. They are TOML files (rule format
version 1) in a directory on the API host; nothing is detected until a
directory is configured. Start from the examples in
[`examples/rules/`](../../examples/rules/):

```bash
uv run debuglens-api rules check examples/rules     # validate files and list their rules
```

Then set `DEBUGLENS_API_RULES_DIR` to the directory with the rules you want and
restart the API. It loads every `*.toml` file there at startup and refuses to
start if one is invalid; `rules check` (without a directory, it checks
`DEBUGLENS_API_RULES_DIR`) lists every problem with its file and key and exits
with `1`.

```toml
format_version = 1

[[rules]]
id = "auth.repeated-failures"
title = "Repeated authentication failures"
severity = "warning"
threshold = 5            # matching events from one device ...
window_seconds = 300     # ... within five minutes

[rules.match]
kind = "security"
category = "authentication"
outcome = "failure"
```

The API evaluates newly stored events in the background, usually within a
few seconds; ingestion never waits for it. A finding groups one rule's matching
events on one device, and operators read rules and findings with
`GET /api/v1/rules` and `GET /api/v1/findings` or in the dashboard. Rules are
data: they are never executed and use no regular expressions. Adding or
changing a rule does not evaluate events that are already stored. The format,
its fields and operators, and how findings form are specified in
[docs/api/contracts.md](../../docs/api/contracts.md#detection-rule-format-v1).

Rule files can also hold anomaly detectors (`[[anomalies]]` tables,
[ADR-019](../../docs/architecture/decisions/ADR-019-statistical-anomaly-detection.md)):
each watches one telemetry metric and compares every reading with that
device's own latest readings, by the rolling median and median absolute
deviation (`method = "mad"`) or an exponentially weighted moving average
(`"ewma"`). Readings that deviate by more than the threshold become findings of
kind `anomaly`, with the numbers behind each verdict; a device's first
`min_samples` readings only build its baseline.
[`examples/rules/anomalies.toml`](../../examples/rules/anomalies.toml) watches
temperature and CPU load; the detectors' keys are listed in
[docs/api/contracts.md](../../docs/api/contracts.md#anomaly-detectors).

## Incidents and hypotheses

The API groups related findings into incidents in the background, a few
seconds after the findings change:

- findings of one device whose activity is at most the correlation window
  apart (`DEBUGLENS_API_CORRELATION_WINDOW_SECONDS`, 30 minutes by default);
- findings of any devices whose evidence events share a W3C trace id
  (`correlation.trace_id`) or a parent event (`correlation.parent_event_id`).

Each incident gets root-cause hypotheses, strongest first, that cite the
events they rest on: a declared relation between two rules, the first event of
severity warning or higher in a trace of the evidence, or the finding that
started first. Relations are declared in the rule files as `[[hypotheses]]`
tables:

```toml
[[hypotheses]]
id = "health.heat-causes-errors"
title = "Overheating may cause application errors"
cause = "health.overheating"   # rule ids
effect = "health.error-burst"
max_delay_seconds = 1800        # the effect starts at most 30 minutes after the cause
```

`rules check` validates them with the rules: `cause` and `effect` must name two
rules of the rule files. Hypotheses are advice for people: nothing acts on
them, and incidents cannot be changed over HTTP. Operators read incidents with
`GET /api/v1/incidents` and `GET /api/v1/incidents/{incident_id}` or in the
dashboard, which also shows the stored events of an incident's traces. The
details are in
[docs/api/contracts.md](../../docs/api/contracts.md#get-apiv1incidents) and
[ADR-013](../../docs/architecture/decisions/ADR-013-correlation-and-hypotheses.md).

## Exporting incidents

An operator with the responder or admin role can export an incident as an
Incident Capsule, with the "Export capsule" button on its page in the dashboard
or over the API. Every export is recorded in the audit log:

```bash
curl -sOJ "http://127.0.0.1:8000/api/v1/incidents/$INCIDENT_ID/capsule" \
  -H "Authorization: Bearer $DEBUGLENS_OPERATOR_TOKEN"
```

The capsule, `debuglens-capsule-<incident-id>.zip`, holds the incident, its
findings and hypotheses, its evidence and trace events as stored, the rule
definitions involved, a report that opens offline in any browser
(`report.html`), and SHA-256 checksums. It holds at most 10,000 events and says when the limits left
something out. **It contains event content as stored: share it only with
people who may see that content.** The format is specified in
[docs/api/contracts.md](../../docs/api/contracts.md#incident-capsule-format-v1)
and [ADR-014](../../docs/architecture/decisions/ADR-014-incident-capsule.md).

Whoever receives a capsule can check that it is intact before opening it:

```bash
uv run debuglens-api capsule verify debuglens-capsule-<incident-id>.zip
```

The command reads the ZIP without extracting it, opens and runs none of its
files, and needs no database, settings, or network. It refuses archives that
are not shaped like a capsule, compares every file with `SHA256SUMS` and the
manifest, and exits with 1 if anything does not match. Capsules are not
signed: the checksums show changes, not who exported a capsule.

## AI analysis (optional)

AI analysis is off unless `DEBUGLENS_API_AI_PROVIDER` names a provider. When it
is on, an operator with the responder or admin role can ask a model to
summarize an incident and rank its hypotheses; every request is recorded in the
audit log, and every role can read the analyses. Every statement cites the
findings and events it rests on, and the API checks the citations. The answer
is advice: the deterministic hypotheses stay as they are, and nothing acts on
it.

| Provider    | Where the model runs | Settings |
| ----------- | -------------------- | -------- |
| `ollama`    | On an Ollama server that you run (default `http://127.0.0.1:11434`) | `DEBUGLENS_API_AI_MODEL` (required, a model pulled with `ollama pull`), `DEBUGLENS_API_AI_OLLAMA_URL` |
| `anthropic` | Claude, Anthropic's remote service: the brief leaves the installation | `DEBUGLENS_API_AI_ANTHROPIC_API_KEY` (required), `DEBUGLENS_API_AI_MODEL` (default `claude-opus-5-5`), `DEBUGLENS_API_AI_ANTHROPIC_URL`; needs `pip install "debuglens-api[anthropic]"` |

```bash
ollama pull llama3.2
DEBUGLENS_API_AI_PROVIDER=ollama DEBUGLENS_API_AI_MODEL=llama3.2 uv run debuglens-api
```

```powershell
ollama pull llama3.2
$env:DEBUGLENS_API_AI_PROVIDER = 'ollama'; $env:DEBUGLENS_API_AI_MODEL = 'llama3.2'
uv run debuglens-api
```

```bash
ollama pull llama3.2
export DEBUGLENS_API_AI_PROVIDER=ollama DEBUGLENS_API_AI_MODEL=llama3.2
uv run debuglens-api
```

How it works:

- **Review first.** The incident page of the dashboard (or
  `GET .../analysis-request`) shows exactly what would be sent: the
  instructions, the brief, and the JSON Schema of the answer, with the request's
  SHA-256 digest. Requesting the analysis quotes that digest; if the incident
  changed in the meantime, nothing is sent and the operator reviews again.
- **A minimized, redacted brief.** Up to 40 findings, the hypotheses, and up to
  60 events reduced to their essentials (names, severities, times, messages,
  metrics, security actions and outcomes, up to 16 attributes) after the SDK's
  default redactor, at most 64 KiB. Labels such as `F1` and `E1` replace the
  ids of events, findings, incidents, and traces (device and rule ids are
  kept); stack traces, SDK details, and span ids are never sent.
- **Background work, bounded.** Analyses run one at a time with a timeout
  (`DEBUGLENS_API_AI_TIMEOUT_SECONDS`, default 300). Each incident has at most
  one waiting analysis, and at most 20 wait in all; the 20 newest analyses of
  each incident are kept. Requests that are waiting when AI analysis is
  switched off, or when the provider or model changes, are not sent.
- **Stored and deleted with the evidence.** An analysis keeps the exact request
  and the raw answer, so that anyone can check what was sent and said. It is
  deleted with its incident, with any device whose events it holds, and by
  retention once one of its events is deleted.

Ollama can also run hosted "cloud models" through the same local API; start it
with `OLLAMA_NO_CLOUD=1` to keep every request on your hardware. A provider URL
on another machine must use HTTPS unless `DEBUGLENS_API_AI_ALLOW_INSECURE=true`.
Proxy settings from the environment are not used, and redirects are not
followed. The Anthropic API key is passed to the SDK explicitly: keys in the
environment (such as `ANTHROPIC_API_KEY`) are never used. If Claude declines a
request, Anthropic's server-side fallback may answer it with another of its
models; the analysis records which model answered. The details are in
[docs/api/contracts.md](../../docs/api/contracts.md#ai-analysis-of-incidents) and
[ADR-015](../../docs/architecture/decisions/ADR-015-ai-incident-analysis.md).

## Retention

Events are kept until they are deleted, unless a retention period is set for
their kind: `DEBUGLENS_API_RETENTION_DAYS_TELEMETRY`, `..._LOG`, and
`..._SECURITY`, in days. Age counts from when the API received an event, so a
wrong device clock cannot shorten or extend it. The API deletes expired events
at startup and then every hour, logs how many it deleted, and records each run
that deleted something in the audit log. Audit entries are kept unless
`DEBUGLENS_API_AUDIT_RETENTION_DAYS` is set; the same hourly run then deletes
older ones and records how many.

## Configuration

All settings come from environment variables prefixed with `DEBUGLENS_API_`
(or from a `.env` file in the working directory). They are documented in
[`.env.example`](../../.env.example):

| Variable                             | Default                                         |
| ------------------------------------ | ----------------------------------------------- |
| `DEBUGLENS_API_ENVIRONMENT`          | `development` (`development` or `production`)   |
| `DEBUGLENS_API_HOST`                 | `127.0.0.1`                                     |
| `DEBUGLENS_API_PORT`                 | `8000`                                          |
| `DEBUGLENS_API_LOG_LEVEL`            | `INFO`                                          |
| `DEBUGLENS_API_LOG_FORMAT`           | `json` (`json` or `console`)                    |
| `DEBUGLENS_API_CORS_ALLOWED_ORIGINS` | Vite dev origins in development, none in production |
| `DEBUGLENS_API_API_DOCS_ENABLED`     | `true` in development, `false` in production    |
| `DEBUGLENS_API_DATA_DIR`             | `data` (relative to the working directory)      |
| `DEBUGLENS_API_POSTGRESQL_URL`       | unset: SQLite in `DEBUGLENS_API_DATA_DIR`       |
| `DEBUGLENS_API_POSTGRESQL_PASSWORD`  | unset (a PostgreSQL password file may provide it) |
| `DEBUGLENS_API_POSTGRESQL_ALLOW_INSECURE` | `false`: remote servers need verified TLS  |
| `DEBUGLENS_API_RULES_DIR`            | unset: no detection rules are evaluated         |
| `DEBUGLENS_API_CORRELATION_WINDOW_SECONDS` | `1800` (60 to 86400): one device's findings at most this far apart share an incident |
| `DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE` | `120` requests per device and minute    |
| `DEBUGLENS_API_OTLP_ENABLED`         | `true`: the OpenTelemetry receiver accepts log records from devices |
| `DEBUGLENS_API_RETENTION_DAYS_TELEMETRY`, `..._LOG`, `..._SECURITY` | unset: keep events of that kind |
| `DEBUGLENS_API_AUDIT_RETENTION_DAYS` | unset: keep every audit entry (1 to 36500)      |
| `DEBUGLENS_API_AI_PROVIDER`          | unset: AI analysis is off (`ollama` or `anthropic`) |
| `DEBUGLENS_API_AI_MODEL`             | required for `ollama`; `claude-opus-5-5` for `anthropic` |
| `DEBUGLENS_API_AI_OLLAMA_URL`        | `http://127.0.0.1:11434`                        |
| `DEBUGLENS_API_AI_ANTHROPIC_URL`     | `https://api.anthropic.com`                     |
| `DEBUGLENS_API_AI_ANTHROPIC_API_KEY` | unset (required for `anthropic`; never logged)  |
| `DEBUGLENS_API_AI_TIMEOUT_SECONDS`   | `300` (10 to 3600)                              |
| `DEBUGLENS_API_AI_ALLOW_INSECURE`    | `false`: provider URLs on other machines need HTTPS |

Invalid configuration stops the server at startup with a message naming the
offending variable. Wildcard CORS origins are always rejected. Variables with
the `DEBUGLENS_API_` prefix that are not settings, usually misspellings such as
`DEBUGLENS_API_RULES_IR`, are ignored: the server's log and every command name
them in a warning, without their values. `DEBUGLENS_API_URL`, which the
simulator and the examples read, is not reported. A port that another program
already uses stops `debuglens-api` before the server starts, with exit code `1`
and the command that finds that program.

## Logging

Logs go to standard output, one record per line: JSON by default, or readable
text with `DEBUGLENS_API_LOG_FORMAT=console`. Each HTTP request produces one
`request completed` record with method, path, status code, and duration;
ingestion adds an `events ingested` record with the device id and counts, and
operator queries an `events listed`, `devices listed`, `rules listed`,
`findings listed`, or `incidents listed` record with the operator's name and
the number of items (or `finding read` and `incident read` with the id). At
startup, `detection rules loaded` gives the number of rule files, rules, and
hypothesis rules; each new finding is logged as `finding created` with its
rule, device, and number of evidence events, and correlation logs
`incident created` and `incidents merged` with incident ids. Every capsule
export is logged as `capsule exported` with the operator's name, the incident
id, and counts. AI analysis logs `AI analysis request reviewed`,
`AI analysis requested`, `AI analysis started`, `AI analysis completed` or
`AI analysis failed` (with the reason), and `AI analysis read`, with the
operator, incident, and analysis ids, the provider and model, sizes, and
durations. A request refused for the operator's role is logged as
`request refused: insufficient role` with the operator, role, and permission,
and reading the audit log as `audit log read`; retention logs
`expired audit entries deleted`. The loggers of the Anthropic SDK and its HTTP
client are capped at warnings, because at debug level they would log request
bodies. Client
addresses, query strings, headers, bodies, tokens, trace ids, event content,
briefs, and AI answers are never logged.

## Exposing the API

The API speaks plain HTTP and binds to `127.0.0.1` by default. Device and
operator tokens are bearer credentials, so before devices or operators on other
machines connect, put a TLS-terminating reverse proxy in front of the API and
use its `https://` URL; the SDK refuses to send tokens over plain HTTP to
remote hosts. The health endpoints and `POST /api/v1/events/validate` need no
token.

## Tests

```bash
uv run pytest apps/api/tests
uv run --directory apps/api mypy
```

The storage tests run on SQLite and on PostgreSQL; without a PostgreSQL server
the PostgreSQL ones are skipped. The
[development guide](../../docs/development.md#postgresql-tests) explains how to
give them one.

## License

Apache License 2.0. See [LICENSE](LICENSE).
