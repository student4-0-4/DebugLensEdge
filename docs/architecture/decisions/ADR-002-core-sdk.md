# ADR-002: A standalone, dependency-free core SDK

- **Status:** Accepted
- **Date:** 2026-11-24

## Context

The standalone Python SDK is the most important product component: it is what
developers adopt first, it runs inside their applications on devices and
gateways, and it will hold the event model shared by the whole platform.

Code embedded in other people's applications, often on constrained hardware,
must be cheap to adopt: no dependency conflicts with the host application, no
compiled extensions that may lack wheels for a given platform, no network
access just to import it, and no coupling to a particular backend version.

## Decision

1. The SDK is the distribution `debuglens` (import `debuglens`) in
   `packages/python-sdk`, using a `src/` layout and the Hatchling build backend.
2. It has **no runtime dependencies**. It uses only the Python standard library
   (Python 3.11+). Adding a dependency requires a new ADR.
3. It **never imports** the API service, web frameworks, ORMs, database
   drivers, or Pydantic.
4. Importing it performs **no I/O and no network access**. Basic functionality
   will never require Internet access.
5. It is **fully typed** and ships a `py.typed` marker.
6. The **dependency direction is one-way**: the API may depend on the SDK (to
   share the event model, from Phase 2); the SDK never depends on the API.
7. The SDK holds the **reference implementation of the event contract**
   ([ADR-003](ADR-003-event-model.md)), implemented with standard-library
   dataclasses.
8. Optional capabilities that need third-party packages (for example an MQTT
   transport) will be published as optional extras or separate packages, never
   as mandatory dependencies.

These rules are enforced:

| Rule                     | Enforcement                                                                 |
| ------------------------ | --------------------------------------------------------------------------- |
| No runtime dependencies  | Wheel installed with `pip --no-index` in a fresh venv (`scripts/verify_sdk_wheel.py`, CI) |
| Forbidden imports        | Ruff `flake8-tidy-imports.banned-api` in `packages/python-sdk/pyproject.toml` |
| No import-time network   | `packages/python-sdk/tests/test_isolation.py` blocks sockets while importing |
| Backend modules unloaded | `packages/python-sdk/tests/test_isolation.py` checks `sys.modules` in a fresh interpreter |

## Consequences

**Positive**

- Installs anywhere CPython 3.11+ runs, with no conflicts in host applications.
- The event model has a single source of truth that the API can reuse.
- The SDK can be extracted into its own repository later without changes.

**Negative**

- No Pydantic means hand-written validation for the event model. This is
  accepted: the JSON Schema stays the normative contract, and contract tests
  keep the SDK implementation honest.
- Features such as compression or MQTT need optional extras, which adds
  packaging work.

## Alternatives considered

- **SDK built on Pydantic.** Rejected: `pydantic-core` is a compiled extension
  (not available for every device platform) and frequently conflicts with the
  Pydantic version pinned by host applications.
- **Thin HTTP client only.** Rejected: it offers no local-first value (no local
  validation, redaction, or buffering) and would make the SDK useless offline.
- **Shared code living inside the API package.** Rejected: devices would need to
  install the web service's dependencies to emit events.
