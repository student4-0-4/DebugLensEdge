# Security baseline

This document lists the security controls in place as of Phase 2, how each is
enforced, and what is deliberately not implemented yet. It is a living document:
every phase updates it. To report a vulnerability, follow
[SECURITY.md](../../SECURITY.md).

## Product-level commitments

DebugLens Edge is a **defensive** tool. These commitments hold in every phase:

| Commitment                                | How it is upheld today                                                                                 |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| No secrets in source code                 | `.env` and key files are git-ignored; `.env.example` holds names only; the `detect-private-key` pre-commit hook and `tests/test_repository.py` reject tracked `.env`, `.pem`, `.key`, `.p12`, and `.pfx` files. |
| No wildcard production CORS               | Wildcard origins are rejected at startup in every environment; production allows no origin unless configured (`apps/api/tests/test_cors.py`, `test_config.py`). |
| No unnecessary external telemetry         | No analytics or phone-home code. FastAPI's native OpenTelemetry support is switched off, including environment-driven exporter auto-configuration; no telemetry SDK or exporter is installed (`apps/api/tests/test_telemetry.py`). The dashboard loads no external resources. |
| No automatic network scanning             | No discovery or scanning code exists. Ingestion is push-based by design ([ADR-006](../architecture/decisions/ADR-006-data-flow.md)). |
| No remote device commands                 | Data flows one way, from devices to the platform; no command endpoints exist or are planned.            |
| No automatic remediation                  | Findings and hypotheses are advisory only ([ADR-005](../architecture/decisions/ADR-005-optional-ai.md), [ADR-006](../architecture/decisions/ADR-006-data-flow.md)). |
| No execution of imported content          | Imported content is parsed as JSON data only, by the SDK's hardened parser (below). Ruff's `flake8-bandit` rules (`S`) reject `eval`, `exec`, unsafe `pickle`/`yaml` loading, and shell execution in Python code. Planned detection rules are declarative data, never code. |
| No unnecessary data collection            | Request logs record method, path, status, and duration only; client addresses, query strings, headers, and bodies are never logged, and uvicorn's access log is disabled (verified against a real server process in `apps/api/tests/test_server_process.py`). Event validation logs only the outcome and the number of issues. Configuration errors, validation issues, and problem details never echo input values. The event contract forbids raw personal identifiers, and the SDK's `Redactor` removes common secrets and e-mail addresses. |

## Additional controls

**API service**

- Binds to `127.0.0.1` by default; exposing it requires explicit
  configuration.
- Configuration is validated at startup; invalid settings stop the process.
- CORS: explicit allowlist, `GET` only, no credentials, origins normalized and
  validated (`scheme://host[:port]`, no paths, no userinfo).
- `Cache-Control: no-store` on health responses; no `Server` header.
- Interactive API docs (`/api/docs`, `/api/openapi.json`) are disabled in
  production by default. In development, Swagger UI loads its JavaScript and CSS
  from a public CDN when the page is opened: this is the only external request
  in the system, and only when a developer opens that page.
- FastAPI's debug mode is never enabled. Every error is answered with RFC 9457
  problem details that contain no request input and no internals; unexpected
  failures yield a generic `500` (`apps/api/tests/test_problems.py`).
- `POST /api/v1/events/validate`, the only endpoint that accepts a body, requires
  `application/json`, refuses bodies over 64 KiB (by `Content-Length` and while
  streaming, before the body is complete), stores nothing, and is not allowed
  for cross-origin browsers (CORS permits `GET` only).

**SDK (event parsing and redaction)**

- `Event.from_json` rejects input over 64 KiB before decoding, requires strict
  UTF-8, and rejects duplicate member names (which different parsers resolve
  differently), `NaN`/`Infinity`, and nesting that would exhaust the parser.
- Unknown members are rejected at every level; every string has a length
  limit; text may not contain U+0000 or unpaired surrogates.
- Validation messages describe the violated rule and never repeat the value.
- `Redactor` patterns bound every repetition, so redaction stays fast on
  adversarial input (tested with 8 KiB worst cases).

**Dashboard**

- Calls the API with `credentials: 'omit'` and `cache: 'no-store'`, and
  validates every response at runtime.
- `<meta name="referrer" content="no-referrer">`; no cookies or local storage
  are used.
- Only `VITE_`-prefixed variables are exposed to browser code, and none may hold
  secrets.
- Empty states state plainly when a capability is missing. In particular, the
  Incidents page says that an empty list does not mean devices are secure.

**Supply chain**

- Committed lockfiles (`uv.lock`, `pnpm-lock.yaml`); CI installs with
  `uv sync --locked` and `pnpm install --frozen-lockfile`.
- pnpm refuses package versions published very recently
  (`minimumReleaseAgeStrict: true` in `pnpm-workspace.yaml`), and Dependabot
  waits seven days before proposing new versions (`cooldown`).
- GitHub Actions are pinned to full commit SHAs. Workflows run with read-only
  `contents` permission and do not persist checkout credentials.
- The SDK has zero runtime dependencies (ADR-002), minimizing what applications
  inherit.

## Not implemented yet (known gaps)

| Gap                                  | Consequence and interim guidance                                                  |
| ------------------------------------ | --------------------------------------------------------------------------------- |
| Authentication and authorization     | Anyone who can reach the API can call it. Keep the default loopback binding or restrict access at the network level. |
| TLS                                  | The API speaks plain HTTP. Put a TLS-terminating reverse proxy in front of it before exposing it on a network. |
| Rate limiting                        | Requests are bounded in size and do bounded work, but their number is not limited. Required before ingestion ships. |
| Automatic redaction                  | `Redactor` exists but is applied only when producers call it; transports (Phase 3) will apply it by default. |
| Security headers (CSP, HSTS) for the served dashboard | Configure them at the reverse proxy for now; documented when the API serves the dashboard. |
| Audit logging                        | Planned together with authentication.                                             |
| SBOM and signed releases             | Planned before the first published release.                                       |

## Rules for contributors and coding agents

- Never commit secrets, tokens, or real configuration; use `.env` locally.
- Do not add code that scans networks, probes devices, sends commands to
  devices, or changes systems automatically.
- Never execute, `eval`, or deserialize imported content with unsafe loaders.
- Do not add telemetry, analytics, or external runtime resources (CDNs, web
  fonts) to any component.
- Do not log client addresses, query strings, headers, bodies, or secrets.
- Keep the SDK free of runtime dependencies.

Changes that touch these rules require an update to this document and, where
applicable, an ADR.
