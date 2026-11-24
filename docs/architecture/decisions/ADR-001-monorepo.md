# ADR-001: Monorepo with independently buildable packages

- **Status:** Accepted
- **Date:** 2026-11-24

## Context

DebugLens Edge consists of a Python SDK, a Python API service, a TypeScript
dashboard, and language-neutral contracts (event schema, HTTP API). These parts
change together often, especially early on: a change to the event contract
touches the schema, the SDK, the API, and the dashboard.

At the same time, the SDK must remain independently installable and usable
without the rest of the platform ([ADR-002](ADR-002-core-sdk.md)), and the
dashboard is built with a completely different toolchain.

## Decision

Use a single repository with this layout:

```text
apps/api            Python service       uv workspace member
apps/dashboard      TypeScript app       pnpm workspace member
packages/python-sdk Python library       uv workspace member
schemas/            contracts            consumed by all components
docs/, examples/, scripts/, tests/
```

- **Python:** one [uv workspace](../../../pyproject.toml) with a virtual root
  (the root is not a package) and one lockfile, `uv.lock`. Each member has its
  own `pyproject.toml`, build backend, metadata, and MyPy configuration, and is
  built separately (`uv build --package <name>`).
- **Frontend:** one [pnpm workspace](../../../pnpm-workspace.yaml) with one
  lockfile, `pnpm-lock.yaml`. Each package owns its scripts (`lint`,
  `typecheck`, `test`, `build`).
- **CI:** one workflow per ecosystem (`ci-python.yml`, `ci-frontend.yml`), so
  each runs only its own toolchain.
- **Boundaries** between projects are enforced by tooling, not by directory
  layout alone: Ruff `banned-api` rules, import-isolation tests, and a clean
  environment install of the SDK wheel.

## Consequences

**Positive**

- Atomic changes across contract, SDK, API, and dashboard in one pull request.
- One place for documentation, governance, and CI configuration.
- Reproducible installs from two committed lockfiles.
- Contributors can work on one project without the other toolchain: Python
  contributors need only uv, frontend contributors only Node.js and pnpm.

**Negative**

- Two package managers and two CI workflows to maintain.
- The shared Python environment can hide an undeclared dependency (for example
  an accidental `import fastapi` in the SDK would still work locally). This is
  why the SDK has lint-level import bans and a clean-environment wheel check.
- Versioning is per package, which requires care when releases begin.

## Alternatives considered

- **Polyrepo (one repository per component).** Rejected for now: contract
  changes would need coordinated pull requests across repositories while the
  contracts are still unstable. The SDK can be split out later if needed,
  because it already builds and tests independently.
- **Polyglot build systems (Bazel, Pants, Nx, Turborepo).** Rejected as
  premature: their setup and maintenance cost outweighs the benefits at the
  current size. Native tools (uv, pnpm) cover the needs.
