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

### Changed

- Event contract v1 (from the draft): attribute values can no longer be `null`;
  `correlation` must not be empty; all-zero W3C trace and span ids are
  invalid; timestamps reject out-of-range times and leap seconds; text must not
  contain U+0000; patterns use `[0-9]` instead of `\d`.
- The SDK records its provenance as `debuglens-python` in `source.sdk.name`
  (the example event was updated accordingly).
- Error responses of the API (for example `404`) now use
  `application/problem+json` instead of FastAPI's default `{"detail": ...}`
  body.
