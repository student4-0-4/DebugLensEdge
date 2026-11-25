# DebugLens Edge API (`debuglens-api`)

The HTTP API service of [DebugLens Edge](../../README.md), built with FastAPI
and Pydantic v2.

> **Status: Phase 3.** The service ingests event batches from registered
> devices and stores them in a local SQLite database, using the
> [Python SDK](../../packages/python-sdk/README.md)'s event model for
> validation. Querying stored events, operator authentication, and incident
> and rule endpoints are planned (see the [roadmap](../../ROADMAP.md)) and
> intentionally do not exist yet.

## Endpoints

| Method | Path                       | Description                                         |
| ------ | -------------------------- | --------------------------------------------------- |
| GET    | `/api/v1/health/live`      | Liveness probe. Returns `200` while serving.        |
| POST   | `/api/v1/events`           | Stores a batch of 1 to 100 events (at most 1 MiB) from the device that the bearer token belongs to, once per event id, and reports what happened to each event. Rate-limited per device. |
| POST   | `/api/v1/events/validate`  | Checks one event (JSON, at most 64 KiB) against the event contract v1.0 and reports every issue. Stores nothing. |
| GET    | `/api/openapi.json`        | OpenAPI document (development default only).        |
| GET    | `/api/docs`                | Swagger UI (development default only; loads its assets from a CDN). |

Errors are RFC 9457 problem details (`application/problem+json`) that never
echo request input. The contracts are documented in
[docs/api/contracts.md](../../docs/api/contracts.md), the design in
[ADR-008](../../docs/architecture/decisions/ADR-008-authenticated-ingestion.md).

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

## Managing devices

Devices need a token to send events. Register each device on the API host;
the commands use the same configuration (and database) as the server and work
while it is running:

```bash
uv run debuglens-api devices add greenhouse-node-07     # prints the new token once
uv run debuglens-api devices list                       # status and event count per device
uv run debuglens-api devices rotate greenhouse-node-07  # new token; the old one stops working
uv run debuglens-api devices revoke greenhouse-node-07  # token stops working; events are kept
```

The token is the only output on standard output, so it can be captured, for
example with `TOKEN=$(uv run debuglens-api devices add node-2)` in POSIX shells
or `$token = uv run debuglens-api devices add node-2` in PowerShell. It is
shown only once and cannot be recovered: only its hash is stored. Store it on
the device like a password. Device ids follow the event contract (letters,
digits, and `.`, `_`, `:`, `@`, `/`, `-`; at most 128 characters), and every
event a device sends must carry its id in `source.device_id`.

Commands exit with `0` on success, `1` when the device is unknown or already
registered (or the database is unusable), and `2` for invalid arguments or
configuration.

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
| `DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE` | `120` requests per device and minute    |

Invalid configuration stops the server at startup with a message naming the
offending variable. Wildcard CORS origins are always rejected.

## Logging

Logs go to standard output, one record per line: JSON by default, or readable
text with `DEBUGLENS_API_LOG_FORMAT=console`. Each HTTP request produces one
`request completed` record with method, path, status code, and duration;
ingestion adds an `events ingested` record with the device id and counts.
Client addresses, query strings, headers, bodies, tokens, and event content are
never logged.

## Exposing the API to devices

The API speaks plain HTTP and binds to `127.0.0.1` by default. Device tokens
are bearer credentials, so before devices on other machines connect, put a
TLS-terminating reverse proxy in front of the API and give devices its
`https://` URL; the SDK refuses to send tokens over plain HTTP to remote hosts.
Only ingestion is authenticated: there is no operator authentication yet, so
keep the other endpoints off untrusted networks.

## Tests

```bash
uv run pytest apps/api/tests
uv run --directory apps/api mypy
```

## License

Apache License 2.0. See [LICENSE](LICENSE).
