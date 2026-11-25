# DebugLens Edge API (`debuglens-api`)

The HTTP API service of [DebugLens Edge](../../README.md), built with FastAPI
and Pydantic v2.

> **Status: Phase 2.** The service exposes a liveness probe and event
> validation, which uses the [Python SDK](../../packages/python-sdk/README.md)'s
> event model and stores nothing. Ingestion, device, incident, and rule
> endpoints are planned (see the [roadmap](../../ROADMAP.md)) and intentionally
> do not exist yet.

## Endpoints

| Method | Path                       | Description                                         |
| ------ | -------------------------- | --------------------------------------------------- |
| GET    | `/api/v1/health/live`      | Liveness probe. Returns `200` while serving.        |
| POST   | `/api/v1/events/validate`  | Checks one event (JSON, at most 64 KiB) against the event contract v1.0 and reports every issue. Stores nothing. |
| GET    | `/api/openapi.json`        | OpenAPI document (development default only).        |
| GET    | `/api/docs`                | Swagger UI (development default only; loads its assets from a CDN). |

Errors are RFC 9457 problem details (`application/problem+json`) that never
echo request input. The contracts are documented in
[docs/api/contracts.md](../../docs/api/contracts.md).

## Running

From the repository root:

```bash
uv sync --all-packages
uv run debuglens-api            # http://127.0.0.1:8000
uv run debuglens-api --reload   # restart on source changes (development only)
```

`python -m debuglens_api` is equivalent to `debuglens-api`. Run
`uv run debuglens-api --help` for all options.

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

Invalid configuration stops the server at startup with a message naming the
offending variable. Wildcard CORS origins are always rejected.

## Logging

Logs go to standard output, one record per line: JSON by default, or readable
text with `DEBUGLENS_API_LOG_FORMAT=console`. Each HTTP request produces one
`request completed` record with method, path, status code, and duration.
Client addresses, query strings, headers, and bodies are never logged.

## Tests

```bash
uv run pytest apps/api/tests
uv run --directory apps/api mypy
```

## License

Apache License 2.0. See [LICENSE](LICENSE).
