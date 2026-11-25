# Security baseline

This document lists the security controls in place as of Phase 3b, how each is
enforced, and what is deliberately not implemented yet. It is a living document:
every phase updates it. To report a vulnerability, follow
[SECURITY.md](../../SECURITY.md).

## Product-level commitments

DebugLens Edge is a **defensive** tool. These commitments hold in every phase:

| Commitment                                | How it is upheld today                                                                                 |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| No secrets in source code                 | `.env`, key files, and `mqtt-bridge-tokens.toml` are git-ignored; `.env.example` holds names only; the `detect-private-key` pre-commit hook and `tests/test_repository.py` reject tracked `.env`, `.pem`, `.key`, `.p12`, `.pfx`, and bridge token files. Device tokens are generated at runtime, shown once, and stored only as hashes in the git-ignored data directory. |
| No wildcard production CORS               | Wildcard origins are rejected at startup in every environment; production allows no origin unless configured (`apps/api/tests/test_cors.py`, `test_config.py`). |
| No unnecessary external telemetry         | No analytics or phone-home code. FastAPI's native OpenTelemetry support is switched off, including environment-driven exporter auto-configuration; no telemetry SDK or exporter is installed (`apps/api/tests/test_telemetry.py`). The dashboard loads no external resources. The SDK only contacts the API URL its user configures. |
| No automatic network scanning             | No discovery or scanning code exists. Ingestion is push-based: devices send events; the platform never connects to them ([ADR-006](../architecture/decisions/ADR-006-data-flow.md)). |
| No remote device commands                 | Data flows one way, from devices to the platform; no command endpoints exist or are planned. Ingestion responses only report what happened to the submitted events. The MQTT bridge only subscribes and acknowledges; it never publishes to the broker. |
| No automatic remediation                  | Findings and hypotheses are advisory only ([ADR-005](../architecture/decisions/ADR-005-optional-ai.md), [ADR-006](../architecture/decisions/ADR-006-data-flow.md)). |
| No execution of imported content          | Imported content is parsed as JSON data only, by the SDK's hardened parser (below), and stored as data. Values reach SQL only as bound parameters. Ruff's `flake8-bandit` rules (`S`) reject `eval`, `exec`, unsafe `pickle`/`yaml` loading, SQL queries assembled with string formatting, and shell execution in Python code. Planned detection rules are declarative data, never code. |
| No unnecessary data collection            | Request logs record method, path, status, and duration only; client addresses, query strings, headers, and bodies are never logged, and uvicorn's access log is disabled (verified against a real server process in `apps/api/tests/test_server_process.py`). Event validation logs only the outcome and the number of issues; ingestion logs only the device id and counts. Tokens and event content never appear in logs (tested). Configuration errors, validation issues, and problem details never echo input values. The event contract forbids raw personal identifiers, and the SDK redacts common secrets and e-mail addresses before sending. |

## Additional controls

**API service**

- Binds to `127.0.0.1` by default; exposing it requires explicit
  configuration.
- Configuration is validated at startup; invalid settings stop the process.
- CORS: explicit allowlist, `GET` only, no credentials, origins normalized and
  validated (`scheme://host[:port]`, no paths, no userinfo). Browsers on other
  origins therefore cannot send events.
- `Cache-Control: no-store` on health responses; no `Server` header.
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

**Storage**

- One SQLite database in `DEBUGLENS_API_DATA_DIR` (default `data/`,
  git-ignored). On POSIX systems a new directory is created with mode `0700`
  and a new database file with `0600`.
- Acknowledged batches are durable (`synchronous=FULL`) and written in one
  transaction: a failure stores none of the batch's events.
- The schema version is checked on startup; a database written by a newer
  version is refused rather than modified.

**SDK (event parsing, redaction, and delivery)**

- `Event.from_json` rejects input over 64 KiB before decoding, requires strict
  UTF-8, and rejects duplicate member names (which different parsers resolve
  differently), `NaN`/`Infinity`, and nesting that would exhaust the parser.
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

**MQTT bridge** ([ADR-009](../architecture/decisions/ADR-009-mqtt-bridge.md))

- Reaches the API only through `POST /api/v1/events` with the SDK's
  `HttpTransport`, so every event passes the API's authentication, validation,
  device binding, rate limits, and deduplication. Ruff rules keep the API
  package and `sqlite3` out of the bridge.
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
  are used.
- Only `VITE_`-prefixed variables are exposed to browser code, and none may hold
  secrets.
- Empty states state plainly when a capability is missing. In particular, the
  Incidents page says that an empty list does not mean devices are secure, and
  the Events page says that an empty page does not mean no events were
  received.

**Supply chain**

- Committed lockfiles (`uv.lock`, `pnpm-lock.yaml`); CI installs with
  `uv sync --locked` and `pnpm install --frozen-lockfile`.
- pnpm refuses package versions published very recently
  (`minimumReleaseAgeStrict: true` in `pnpm-workspace.yaml`), and Dependabot
  waits seven days before proposing new versions (`cooldown`).
- GitHub Actions are pinned to full commit SHAs. Workflows run with read-only
  `contents` permission and do not persist checkout credentials.
- The SDK has zero runtime dependencies (ADR-002), minimizing what applications
  inherit. Storage uses the standard library's `sqlite3`.

## Not implemented yet (known gaps)

| Gap                                  | Consequence and interim guidance                                                  |
| ------------------------------------ | --------------------------------------------------------------------------------- |
| Operator authentication and authorization | Only ingestion is authenticated (per device). Anyone who can reach the API can call the other endpoints, and devices are managed on the API host only. Keep the default loopback binding or restrict access at the network level. |
| TLS                                  | The API speaks plain HTTP. Device tokens are bearer credentials: before devices connect over a network, put a TLS-terminating reverse proxy in front of the API. The SDK refuses plain HTTP to remote hosts by default. |
| Rate limiting of unauthenticated requests | Limits apply per authenticated device and per server process. Requests with missing or invalid tokens are not counted; each is answered after at most one indexed lookup, without reading its body. |
| Retention and deletion               | Stored events are kept until the database is deleted (planned for Phase 4). Treat the database file and its backups as sensitive: they hold everything devices sent. |
| Encryption at rest                   | The database is not encrypted. Use full-disk encryption where devices' data is sensitive. |
| Security headers (CSP, HSTS) for the served dashboard | Configure them at the reverse proxy for now; documented when the API serves the dashboard. |
| Audit logging                        | Registration, rotation, and revocation times are kept per device in the database; an audit log is planned together with operator authentication. |
| Broker access control                | The MQTT bridge trusts the topic to identify the device. Configure the broker so that each device can publish only to its own `debuglens/v1/<device-id>/events` topic (for example a Mosquitto `pattern write debuglens/v1/%u/events` ACL); otherwise a device could send events in another device's name. |
| Bridge token file                    | Holds the plaintext token of every device the bridge serves. Restrict it to the bridge's account (`chmod 600`) and keep it out of backups that others can read. |
| MQTT client certificates             | The bridge authenticates to the broker with username and password only; client certificates (mutual TLS) are not supported yet. |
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

Changes that touch these rules require an update to this document and, where
applicable, an ADR.
