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
