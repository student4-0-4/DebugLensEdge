# Security baseline

This document lists the security controls in place as of Phase 10, how each is
enforced, and what is deliberately not implemented yet. It is a living document:
every phase updates it. To report a vulnerability, follow
[SECURITY.md](../../SECURITY.md).

## Product-level commitments

DebugLens Edge is a **defensive** tool. These commitments hold in every phase:

| Commitment                                | How it is upheld today                                                                                 |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| No secrets in source code                 | `.env`, key files, and `mqtt-bridge-tokens.toml` are git-ignored; `.env.example` holds names only; the `detect-private-key` pre-commit hook and `tests/test_repository.py` reject tracked `.env`, `.pem`, `.key`, `.p12`, `.pfx`, and bridge token files. Device tokens are generated at runtime, shown once, and stored only as hashes in the git-ignored data directory. |
| No wildcard production CORS               | Wildcard origins are rejected at startup in every environment; production allows no origin unless configured (`apps/api/tests/test_cors.py`, `test_config.py`). |
| No unnecessary external telemetry         | No analytics or phone-home code. FastAPI's native OpenTelemetry support is switched off, including environment-driven exporter auto-configuration; no telemetry SDK or exporter is installed (`apps/api/tests/test_telemetry.py`). The Anthropic SDK of the optional remote AI provider is created with its OpenTelemetry spans off. The dashboard loads no external resources. The SDK only contacts the API URL its user configures, and the API contacts an AI provider only when an operator configures one and requests an analysis. |
| No automatic network scanning             | No discovery or scanning code exists. Ingestion is push-based: devices send events; the platform never connects to them ([ADR-006](../architecture/decisions/ADR-006-data-flow.md)). |
| No remote device commands                 | Data flows one way, from devices to the platform; no command endpoints exist or are planned. Ingestion responses only report what happened to the submitted events. The MQTT bridge only subscribes and acknowledges; it never publishes to the broker. |
| No automatic remediation                  | Findings, hypotheses, and AI analyses are advisory only; the AI is instructed not to suggest commands or fixes, and nothing acts on its answer ([ADR-005](../architecture/decisions/ADR-005-optional-ai.md), [ADR-006](../architecture/decisions/ADR-006-data-flow.md), [ADR-013](../architecture/decisions/ADR-013-correlation-and-hypotheses.md), [ADR-015](../architecture/decisions/ADR-015-ai-incident-analysis.md)). |
| No execution of imported content          | Imported content is parsed as JSON data only, by the SDK's hardened parser (below), and stored as data. Values reach SQL only as bound parameters. Ruff's `flake8-bandit` rules (`S`) reject `eval`, `exec`, unsafe `pickle`/`yaml` loading, SQL queries assembled with string formatting, and shell execution in Python code. Detection rules are declarative TOML data, read with the standard library's `tomllib` and never executed (below). |
| No unnecessary data collection            | Request logs record method, path, status, and duration only; client addresses, query strings, headers, and bodies are never logged, and uvicorn's access log is disabled (verified against a real server process in `apps/api/tests/test_server_process.py`). Event validation logs only the outcome and the number of issues; ingestion logs only the device id and counts. The `User-Agent` of ingestion requests is read only to count them per channel (the SDK, the MQTT bridge, other clients) in the API's memory for `GET /api/v1/integrations`; it is never stored or returned (tested) and, like every header, never logged. Tokens and event content never appear in logs (tested). Configuration errors, validation issues, and problem details never echo input values. The event contract forbids raw personal identifiers, and the SDK redacts common secrets and e-mail addresses before sending. |

## Additional controls

**API service**

- Binds to `127.0.0.1` by default; exposing it requires explicit
  configuration.
- Configuration is validated at startup; invalid settings stop the process.
- CORS: explicit allowlist, no credentials (cookies), origins normalized and
  validated (`scheme://host[:port]`, no paths, no userinfo). `GET` with the
  `Authorization` header everywhere; `POST` with a `Content-Type` header only on
  `/api/v1/incidents/{incident_id}/analyses`, so that the dashboard can request
  AI analyses (tested). Browsers on other origins therefore cannot send events,
  and other origins cannot read stored data.
- `Cache-Control: no-store` on health and readiness responses; no `Server`
  header.
- Interactive API docs (`/api/docs`, `/api/openapi.json`) are disabled in
  production by default. In development, Swagger UI loads its JavaScript and CSS
  from a public CDN when the page is opened: this is the only external request
  in the system, and only when a developer opens that page.
- FastAPI's debug mode is never enabled. Every error is answered with RFC 9457
  problem details that contain no request input and no internals; unexpected
  failures yield a generic `500`, and storage failures a generic `503`
  (`apps/api/tests/test_problems.py`, `test_ingest.py`).
- `POST /api/v1/events/validate` requires `application/json`, refuses bodies
  over 64 KiB (by `Content-Length` and while streaming, before the body is
  complete), and stores nothing.
- `POST /api/v1/events` ([ADR-008](../architecture/decisions/ADR-008-authenticated-ingestion.md)):
  - authenticates the device before looking at the body, then applies the
    device's rate limit (`429` with `Retry-After`);
  - requires `application/json` and refuses bodies over 1 MiB in the same way
    as the validation endpoint; a batch holds at most 100 events of at most
    64 KiB each;
  - rejects every event whose `source.device_id` is not the authenticated
    device, so a device cannot write evidence in another device's name;
  - stores each event at most once per `event_id`; a different event reusing a
    stored id is reported as a conflict and never overwrites it.
- `POST /api/v1/otlp/v1/logs`, the OpenTelemetry receiver
  ([ADR-018](../architecture/decisions/ADR-018-opentelemetry-log-ingestion.md)):
  - authenticates the device with its device token before looking at the
    body, and shares the device's rate limit with `POST /api/v1/events`;
    browsers cannot post to it (CORS);
  - stores every record as an event of the authenticated device, and rejects
    the records of a resource whose `device.id` names another device;
  - refuses bodies over 4 MiB before and after decompression (decompression
    stops at the limit, so a small compressed body cannot expand into a large
    one), more than 1,000 records or 300,000 attributes and values, values
    nested more than 32 levels deep, and OTLP/JSON nested more than 144 levels
    deep (checked before parsing);
  - reads Protobuf and JSON with the standard library: nothing in a request is
    executed or deserialized into objects other than plain values, and a
    malformed request fails as a whole (tested against truncated and
    corrupted encodings);
  - truncates values to the event contract's limits, builds every event with
    the SDK, and applies the SDK's default redaction before storage, because
    OTLP senders do not run DebugLens' redaction;
  - logs the device, the encoding, and counts, never record content or tokens;
  - is switched off with `DEBUGLENS_API_OTLP_ENABLED=false`.
- The API emits no telemetry of its own. OpenTelemetry's SDK and exporter are
  development dependencies (OTLP tests and `examples/otel`), never
  dependencies of the API; Ruff bans their imports in the API's source, and
  the telemetry tests check the declared dependencies and that environment
  variables cannot switch FastAPI's exporters on.

**Container deployment** ([Docker guide](../docker.md))

- The images run as unprivileged users; `docker-compose.yml` adds a read-only
  root file system, drops every Linux capability, and sets
  `no-new-privileges`. Images hold no configuration or secrets: the
  PostgreSQL password comes from `.env` (ignored by Git), the bridge's tokens
  and the broker's password file are mounted read-only at run time.
- Every port is published on the host's loopback interface only; the guide
  requires a TLS-terminating reverse proxy before anything is reachable from
  other machines.
- The images install the exact versions and hashes of `uv.lock`
  (`pip install --require-hashes`), and pin their base images by digest.
- Inside the Compose networks, PostgreSQL, the API, and the broker are
  reached without TLS; the settings that allow it are explicit in the Compose
  file and apply to its private networks only.
- The dashboard's nginx sends a strict Content Security Policy (only its own
  origin, no inline scripts, no framing) and `nosniff`, `no-referrer`, and
  permission headers.

**Device tokens and registration**

- Devices are registered only by an operator on the API host
  (`debuglens-api devices add|list|rotate|revoke`); there is no registration
  over the network.
- Tokens are `dlt_` plus 256 random bits from `secrets`. Only their SHA-256
  hashes are stored; the plaintext is printed once, to standard output only
  (guidance goes to standard error), and is never logged (tested on the
  database files and on the server's logs).
- Rotation and revocation apply to the next request, also on a running server.
  Unknown, rotated, and revoked tokens get the same `401` answer.

**Operator access** ([ADR-010](../architecture/decisions/ADR-010-operator-access-and-retention.md))

- Stored devices and events are readable over HTTP only with an operator
  token (`GET /api/v1/operators/me`, `/devices`, `/events`). Operator tokens
  (`dlo_`) are created, rotated, and revoked on the API host only
  (`debuglens-api operators ...`), stored only as hashes, and handled like
  device tokens (shown once, never logged; tested).
- Device and operator tokens are kept in separate tables with separate
  prefixes and are never accepted in place of each other (tested both ways).
- The query API is read-only. Query parameters are validated strictly
  (unknown parameters, timestamps without offsets, and cursors the API did not
  issue are refused) and at most 100 events are returned per request.
- Operator queries are logged with the operator's name and the number of
  items; filters, tokens, and event content are not logged.

**Operator roles and the audit log** ([ADR-016](../architecture/decisions/ADR-016-operator-roles-and-audit-log.md))

- Every operator has one of three roles. Every role reads stored data; only
  responders and admins can export capsules and review or request AI analyses
  (the two ways data leaves the installation), and only admins can read the
  audit log. New operators are viewers. The API checks the permission on every
  gated endpoint and refuses others with `403` (tested for every role and
  endpoint); the dashboard hides what a role does not permit and explains why.
- Roles are set on the API host only (`debuglens-api operators add --role`,
  `operators set-role`); nothing over HTTP changes devices, operators, or roles.
- The audit log records device and operator registration, token rotation,
  revocation, deletion, and role changes (with the operating system account
  that ran the command), retention runs that deleted something, capsule
  exports, AI analysis requests, and every request refused for a role. A change
  and its entry are written in the same transaction, and a capsule is handed
  out only after its entry is written (tested on both storage backends and on
  a real server process).
- Entries hold names, ids, counts, roles, and the AI provider's location, model,
  and URL; never tokens, token hashes, event content, briefs, or AI answers
  (tested). Requests without a valid token are never written to the database.
- The log is append-only: no storage port, command, or endpoint changes or
  deletes single entries, and a database trigger refuses updates (tested on
  both backends). Only retention deletes entries, when
  `DEBUGLENS_API_AUDIT_RETENTION_DAYS` is set, and it records how many. Entries
  stay when the device, operator, or incident they name is deleted.
- Names written to the log lose control characters and are cut to 128
  characters; the command line and the dashboard show entries as text.

**Storage**

- By default, one SQLite database in `DEBUGLENS_API_DATA_DIR` (default
  `data/`, git-ignored). On POSIX systems a new directory is created with mode
  `0700` and a new database file with `0600`. Acknowledged batches are durable
  (`synchronous=FULL`).
- Alternatively, a PostgreSQL database set with `DEBUGLENS_API_POSTGRESQL_URL`
  ([ADR-011](../architecture/decisions/ADR-011-postgresql-storage.md)):
  - the URL must not contain a password; the password comes from
    `DEBUGLENS_API_POSTGRESQL_PASSWORD` or a PostgreSQL password file, and is
    never logged or echoed in configuration errors (tested);
  - the URL must name the server's host, so `PGHOST` cannot redirect the
    connection;
  - a server on another machine is reached over TLS that verifies its
    certificate and host name (`sslmode=verify-full` unless the URL asks for
    `verify-ca`); weaker modes are refused unless
    `DEBUGLENS_API_POSTGRESQL_ALLOW_INSECURE=true` (tested);
  - use a dedicated database and role.
- Every batch is written in one transaction: a failure stores none of the
  batch's events.
- The schema version is checked on startup; a database written by a newer
  version is refused rather than modified.

**SDK (event parsing, redaction, and delivery)**

- `Event.from_json` rejects input over 64 KiB before decoding, requires strict
  UTF-8, and rejects duplicate member names (which different parsers resolve
  differently), `NaN`/`Infinity`, and arrays and objects nested more than 64
  levels deep. The nesting is checked before parsing by a linear scan, so the
  outcome does not depend on how deep the Python version's JSON parser can
  recurse (Python 3.14 parses far deeper documents than 3.13; tested).
  `decode_batch` applies the same rules to batches of up to 1 MiB.
- Unknown members are rejected at every level; every string has a length
  limit; text may not contain U+0000 or unpaired surrogates.
- Validation messages describe the violated rule and never repeat the value.
- `Redactor` patterns bound every repetition, so redaction stays fast on
  adversarial input (tested with 8 KiB worst cases). `EventSender` applies the
  default redactor to every submitted event unless the caller opts out.
- `HttpTransport` sends tokens only over HTTPS, except to loopback addresses,
  unless `allow_insecure_http` is set explicitly; never follows redirects;
  keeps the token out of its `repr`; and reads at most 4 MiB of a response.
- `EventSender` holds at most `max_buffered` events (10,000 by default) and
  drops the oldest, counting them, instead of growing without bound.
- A `FileBuffer` (opt-in, ADR-017) writes events to disk only after redaction,
  bounds the backlog by event count and bytes, creates its file readable by its
  owner only (POSIX), holds the file exclusively, refuses files that belong to
  something else or a newer SDK without changing them, and reads stored
  documents back with the hardened parser, dropping what does not parse.
  Values reach SQL only as bound parameters. Importing the SDK never loads
  `sqlite3` (tested).

**Detection rules** ([ADR-012](../architecture/decisions/ADR-012-detection-rules.md))

- Rules are read only from the directory that `DEBUGLENS_API_RULES_DIR` names
  on the API host; they cannot be changed over HTTP. Files are bounded (at most
  200 files of 256 KiB, 500 rules, 32 conditions per rule, lists of 256 values,
  texts of 1024 characters) and validated completely; an invalid file stops the
  API at startup instead of being partly applied.
- Rule conditions use no regular expressions. Matching hostile event text costs
  time in proportion to its length, whatever the text contains (tested by the
  matching tests and enforced by the rule format, which has no pattern
  operator).
- Rules run in the background after events are stored, in batches of 100, one
  transaction each and one evaluator at a time. They cannot slow down or fail
  ingestion. A failing batch is rolled back, stays queued, and is retried after
  30 seconds, so a persistent problem does not flood the log.
- Findings are advice for operators: they trigger nothing on devices. They are
  readable over HTTP only with an operator token and cannot be changed there.
- Evaluation logs the rule id, device id, and number of evidence events of each
  new finding, never event content (tested on a real server process).

**Correlation and hypotheses** ([ADR-013](../architecture/decisions/ADR-013-correlation-and-hypotheses.md))

- Correlation works only on stored data. It reads the trace id and the parent
  event id of evidence events from their stored documents and uses them only
  if they have the contract's formats (32 lowercase hex digits; a UUID).
- Devices are grouped only through explicit links that they sent (shared trace
  ids, parent events), never by time alone; a device cannot pull another
  device's findings into its incident without sharing such a link. As trace
  context comes from devices, a device that knows another device's trace id
  can link its own findings to that device's incident; this affects how
  findings are grouped, never what is stored or who may read it.
- Work is bounded: batches of 100 queued evidence events, one transaction each,
  one correlator or rule evaluator at a time; at most 200 findings and 20
  traces analyzed per incident, 20 hypotheses per incident, and 50 cited events
  per hypothesis. A failing batch is rolled back, stays queued, and is retried
  after 30 seconds.
- Hypotheses are deterministic and advice for operators: they carry no numeric
  confidence, trigger nothing on devices, and cannot be changed over HTTP.
  Hypothesis rules are declarative data in the rule files, checked like rules.
- Correlation logs incident ids and counts, never event content or trace ids.

**Incident Capsule** ([ADR-014](../architecture/decisions/ADR-014-incident-capsule.md))

- A capsule deliberately copies an incident's event content, as stored, out of
  the installation. Only signed-in responders and admins can export one;
  the dashboard and the documentation say that it contains event content and
  must be shared only with people who may see it.
- Every export is recorded in the audit log before the capsule is sent, and
  logged as `capsule exported` with the operator's name, the incident id, and
  counts, never content (tested on a real server process).
- Exports are bounded: at most 1,000 findings, 10,000 events, and 50 MiB of
  event documents per capsule; the ZIP is built in a temporary file that spills
  to disk above 16 MiB and is deleted when the response ends.
- The report is one static page: every value is escaped as text (tested with
  markup in event content), it contains no scripts and loads nothing, and its
  Content Security Policy allows only its own inline styles.
- SHA-256 checksums of every file show whether a capsule was changed or
  damaged; they do not prove who exported it. The response is not cached
  (`Cache-Control: no-store`).
- `debuglens-api capsule verify` checks a capsule that was handed over without
  trusting it: it reads the ZIP without extracting it, opens and runs none of
  its files, and uses no database, settings, or network. It refuses archives
  that are not shaped like a capsule (other or extra entries, names outside
  the capsule's folder, encryption, or sizes beyond what an export holds, so a
  ZIP bomb is refused before anything is decompressed), hashes the files in
  bounded chunks, and shows text from the manifest without control characters
  (tested, including terminal escape sequences and a right-to-left override).

**AI analysis** ([ADR-015](../architecture/decisions/ADR-015-ai-incident-analysis.md))

- Off unless `DEBUGLENS_API_AI_PROVIDER` names a provider. The local provider
  (`ollama`) talks to an Ollama server the operator runs; the remote one
  (`anthropic`) sends the brief to Anthropic, a separate trust zone, and needs
  its API key in `DEBUGLENS_API_AI_ANTHROPIC_API_KEY` (never logged; keys and
  profiles from the environment are never used).
- Nothing is sent unless a signed-in operator requests it. The operator first
  sees the exact request (instructions, brief, output schema) and its SHA-256
  digest, and the request is refused if the incident changed since then. The
  worker sends the stored request exactly as approved, and refuses to send one
  whose provider, model, or URL no longer matches the configuration.
- Data minimization: the brief holds at most 40 findings and 60 events,
  reduced to their essentials after the SDK's default redactor (secrets and
  e-mail addresses), at most 64 KiB, with labels in place of the ids of events,
  findings, incidents, and traces; stack traces, SDK details, span ids, and
  observation times are never sent (tested).
- Provider connections ignore proxy settings from the environment, follow no
  redirects (tested), and verify TLS with the operating system's trust store.
  A provider URL on another machine must use HTTPS unless explicitly allowed.
- Event content can try to steer the model (prompt injection). The
  instructions tell the model to treat the brief as evidence only; the answer
  must match a JSON Schema that lists the brief's labels; every statement must
  cite labels that were sent, and anything else is left out and counted
  (tested). Answers are shown as text (React escaping), labeled as
  AI-generated advice, and trigger nothing.
- Analyses are stored with the exact request and the raw answer, and deleted
  with their incident, with any device whose events they hold, and by
  retention once one of their events is deleted (tested on both backends).
- Bounded work: one analysis at a time per process with a timeout, at most one
  waiting analysis per incident and 20 in all, and the 20 newest analyses of
  each incident are kept.
- Logs record the operator, the ids, the provider and model, sizes, and
  durations, never briefs, answers, or keys. The loggers of the Anthropic SDK
  and its HTTP client are capped at warnings, because at debug level they log
  request bodies (tested).

**MQTT bridge** ([ADR-009](../architecture/decisions/ADR-009-mqtt-bridge.md))

- Reaches the API only through `POST /api/v1/events` with the SDK's
  `HttpTransport`, so every event passes the API's authentication, validation,
  device binding, rate limits, and deduplication. Ruff rules keep the API
  package, `sqlite3`, and psycopg out of the bridge.
- Sends each event with the token of the device named in the topic, and only if
  the event's `source.device_id` matches it.
- Uses TLS with certificate and host name verification for every broker that is
  not on the same machine, unless explicitly turned off (logged as a warning).
  Plain HTTP to an API on another machine is refused unless explicitly allowed.
- Validates every payload with the SDK's hardened parser and drops anything
  that is not a v1 event of at most 64 KiB, without contacting the API.
- Holds at most the broker's in-flight window of unacknowledged messages in
  memory; the broker keeps the rest.
- Never logs payloads, tokens, or the broker password; warnings about dropped
  messages are throttled to one per reason and minute (tested). Startup errors
  never echo tokens or passwords, and the bridge warns when its token file is
  readable by other users on POSIX systems.

**Dashboard**

- Calls the API with `credentials: 'omit'` and `cache: 'no-store'`, and
  validates every response at runtime.
- `<meta name="referrer" content="no-referrer">`; no cookies or local storage
  are used. The operator token is kept in the tab's session storage only, sent
  as a bearer header (so cross-site requests cannot use it), and dropped on
  sign-out or on any `401`. The session also keeps the operator's role and
  permissions from sign-in, to hide controls; the API decides on every request,
  and a `403` makes the dashboard read the role again.
- Event content from devices is untrusted: it is rendered as text (React
  escaping), never as HTML, and its JSON is shown verbatim in a `<pre>`
  element (tested with markup in a log message).
- Only `VITE_`-prefixed variables are exposed to browser code, and none may hold
  secrets.
- Empty states state plainly what they mean. In particular, an empty incident
  list says that it does not mean devices are healthy or secure, and the pages
  of stored data ask for a sign-in instead of showing an empty list to visitors
  who are not signed in.

**Supply chain**

- Committed lockfiles (`uv.lock`, `pnpm-lock.yaml`); CI installs with
  `uv sync --locked` and `pnpm install --frozen-lockfile`.
- pnpm refuses package versions published very recently
  (`minimumReleaseAgeStrict: true` in `pnpm-workspace.yaml`), and Dependabot
  waits seven days before proposing new versions (`cooldown`).
- GitHub Actions are pinned to full commit SHAs. Workflows run with read-only
  `contents` permission and do not persist checkout credentials.
- The SDK has zero runtime dependencies (ADR-002), minimizing what applications
  inherit. SQLite storage uses the standard library's `sqlite3`; PostgreSQL
  support (psycopg 3 with its bundled libpq, and psycopg-pool) is an optional
  extra that SQLite installations do not install, and so is the Anthropic SDK
  of the remote AI provider (`debuglens-api[anthropic]`, locked to a release at
  least two weeks old). Ruff keeps the Anthropic SDK out of the SDK and the
  MQTT bridge, and the API imports it only when that provider is selected
  (tested).

## Not implemented yet (known gaps)

| Gap                                  | Consequence and interim guidance                                                  |
| ------------------------------------ | --------------------------------------------------------------------------------- |
| Operator scopes                      | Roles apply to the whole installation: every role reads every device's data, and operators cannot be limited to some devices. Devices, operators, and deletions are managed on the API host only. The health endpoints and event validation need no token: keep the default loopback binding or restrict access at the network level. |
| Content Security Policy for the dashboard | A script injected into the dashboard could read the operator token from session storage. The dashboard loads no third-party code; set a strict CSP at the reverse proxy that serves it. |
| TLS                                  | The API speaks plain HTTP. Device tokens are bearer credentials: before devices connect over a network, put a TLS-terminating reverse proxy in front of the API ([deployment guide](../deployment.md#tls-with-a-reverse-proxy), not tested with this release). The SDK refuses plain HTTP to remote hosts by default. |
| Rate limiting of unauthenticated requests and operator queries | Limits apply per authenticated device and per server process. Requests with missing or invalid tokens are not counted; each is answered after at most one indexed lookup, without reading its body. Operator queries are not rate limited. |
| Retention of backups                 | Retention (off unless configured) deletes expired events from the database, not from copies of it. Treat the database and its backups as sensitive: they hold everything devices sent. |
| Encryption at rest                   | DebugLens does not encrypt the database. Use full-disk encryption, or the PostgreSQL server's storage encryption, where devices' data is sensitive. |
| PostgreSQL role separation           | The API uses one PostgreSQL role for migrations and requests, so the role must be allowed to create tables in its schema. Give it a dedicated database and nothing else. |
| Security headers (CSP, HSTS) for the served dashboard | Configure them at the reverse proxy for now: the dashboard's container image and the deployment guide's Caddy and nginx examples set a strict CSP. |
| Audit log integrity                  | The audit log holds operators accountable, not the host's administrators: whoever can write the database or its files can change or delete entries, or drop the trigger, and entries are not chained or signed. Restrict access to the database, and keep a copy away from the API host (`debuglens-api audit list --json`). Reads of stored data are not in the audit log (they are in the application log), and neither are requests with missing or invalid tokens. The host account of a command is what the operating system reports for the account that ran it. |
| Upgraded operators                   | Operators registered before roles existed became admins when the database was migrated, so that nothing they did stopped working. Review their roles (`debuglens-api operators list`) and lower them with `operators set-role`. |
| Retention of findings and incidents  | Findings stay until their device is deleted, and incidents until a device whose findings they hold is deleted; retention deletes only evidence events and trace context. Rule matches below a threshold stay until their events are deleted. Hypotheses keep a snapshot of their cause event (device, name, severity, time) after the event itself expires. |
| Rule changes                         | Rule files change on the API host and apply after a restart; the audit log does not record who changed a rule. Keep the rules directory writable only by the account that administers the API, and under version control where possible. |
| Shared Incident Capsules             | Once shared, a capsule is outside the installation's access control and retention, and its checksums do not prove who exported it (capsules are not signed). Share capsules only with people who may see the content, through channels you trust, and delete copies that are no longer needed. |
| Remote AI providers                  | With `DEBUGLENS_API_AI_PROVIDER=anthropic`, each requested analysis sends a redacted copy of the incident's event content to Anthropic, where its terms and data handling apply; DebugLens cannot delete it there. Use the local provider for data that must stay on your machines. Ollama can run hosted "cloud models" through its local API: start it with `OLLAMA_NO_CLOUD=1`. |
| Trust in AI answers                  | Citations are checked, but citing evidence does not make a statement true, and event content can try to steer a model. Treat every AI analysis as advice to verify against the cited evidence; the deterministic hypotheses stay authoritative. |
| Broker access control                | The MQTT bridge trusts the topic to identify the device. Configure the broker so that each device can publish only to its own `debuglens/v1/<device-id>/events` topic (for example a Mosquitto `pattern write debuglens/v1/%u/events` ACL); otherwise a device could send events in another device's name. |
| Bridge token file                    | Holds the plaintext token of every device the bridge serves. Restrict it to the bridge's account (`chmod 600`) and keep it out of backups that others can read. |
| MQTT client certificates             | The bridge authenticates to the broker with username and password only; client certificates (mutual TLS) are not supported yet. |
| SDK buffer files                     | A `FileBuffer` keeps redacted event content on the device until it is delivered; the file is not encrypted, and on Windows it inherits its directory's permissions. Put it in a directory only the application's account can read, on an encrypted volume where devices' data is sensitive. |
| Anomaly baselines                    | Anomaly detectors (ADR-019) store every reading they watch again, with its assessment, until its event is deleted. The readings are as sensitive as the events; with many devices or frequent telemetry, configure retention (`DEBUGLENS_API_RETENTION_DAYS_TELEMETRY`) so that they do not grow without bound. |
| OpenTelemetry senders                | OTLP senders run no DebugLens redaction on the device: the API applies the SDK's default redaction before storing their records, which removes common secrets and e-mail addresses but not every kind of personal data. Configure the sender's resource and attributes so that they hold no personal data. A Collector that forwards many devices' logs with one token stores them all as that device's events. |
| SBOM and signed releases             | Planned before the first published release.                                       |

## Rules for contributors and coding agents

- Never commit secrets, tokens, real configuration, database files, or bridge
  token files; use `.env`, the git-ignored data directory, and
  `mqtt-bridge-tokens.toml` (git-ignored) locally.
- Do not add code that scans networks, probes devices, sends commands to
  devices, or changes systems automatically.
- Never execute, `eval`, or deserialize imported content with unsafe loaders,
  and never put values into SQL text: bind them as parameters.
- Do not add telemetry, analytics, or external runtime resources (CDNs, web
  fonts) to any component.
- Do not log client addresses, query strings, headers, bodies, tokens, event
  content, or other secrets.
- Keep the SDK free of runtime dependencies.
- Keep detection rules declarative: no regular expressions, no code, and no
  conditions whose cost grows faster than the size of the event they test.

Changes that touch these rules require an update to this document and, where
applicable, an ADR.
