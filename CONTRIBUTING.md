# Contributing to DebugLens Edge

Thank you for your interest in improving DebugLens Edge. This guide explains
how to propose changes and what a pull request needs before it can be merged.

By participating you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
**Security vulnerabilities must not be reported in public issues**: follow
[SECURITY.md](SECURITY.md).

## Ways to contribute

- Report bugs and request features through the issue templates.
- Improve documentation, including the architecture documents and ADRs.
- Pick up issues labeled `good first issue` or `help wanted`.
- Review pull requests and share your experience running DebugLens Edge on real
  devices.

For anything larger than a small fix, open an issue first so the approach can
be agreed on before you invest time. Changes to the architecture (component
boundaries, dependencies of the SDK, contracts, security posture) need an
architecture decision record in `docs/architecture/decisions/`.

## Development setup

Follow the [development guide](docs/development.md). In short:

```bash
uv sync --all-packages
pnpm install
uv tool install pre-commit && pre-commit install   # optional but recommended
```

## Making a change

1. Create a branch from the default branch with a descriptive name, for example
   `fix/cors-origin-validation` or `feat/sdk-event-model`.
2. Keep the change focused: one concern per pull request.
3. Add or update tests. Bug fixes need a test that fails without the fix.
4. Update documentation that the change makes inaccurate (README, docs,
   `.env.example`, CHANGELOG `Unreleased` section).
5. Run the checks locally (see below) and make sure they pass.
6. Open a pull request and fill in the template.

### Required checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run --directory packages/python-sdk mypy
uv run --directory apps/api mypy
uv run pytest
pnpm check
pnpm test:e2e
```

CI runs the same checks, plus Python 3.11 to 3.14 and Windows, builds and
verifies the packages, and runs the end-to-end tests with Playwright's
Chromium.

## Standards

**General**

- Do not weaken, skip, or delete tests to make a change pass.
- Do not add dependencies without a clear need; explain the need in the pull
  request. The SDK must keep zero runtime dependencies (ADR-002).
- Never commit secrets or real configuration. Document new settings in
  `.env.example`. The detect-secrets hook and the `Security` workflow refuse
  findings that are not in `.secrets.baseline`. If a finding is a test fixture
  or a digest, run `python scripts/update_secrets_baseline.py`, review the
  findings it lists, and run it again with `--reviewed`. A real secret is
  never added to the baseline: remove it and revoke it.
- Respect the [security baseline](docs/security/baseline.md): no network
  scanning, no device commands, no automatic remediation, no telemetry, no
  execution of imported content.

**Python**

- Python 3.11 compatible, fully type-annotated, MyPy strict clean.
- Ruff lint and format clean (configuration in `pyproject.toml`).
- Docstrings in Google style for public modules, classes, and functions.
- Use timezone-aware datetimes and `pathlib`; absolute imports only.

**TypeScript and React**

- Strict TypeScript; no `any`, no non-null assertions without justification.
- Function components and hooks; framework-independent logic lives in plain
  TypeScript modules with unit tests.
- Accessible by default: semantic elements, labeled controls, visible focus,
  text alternatives for status colors. ESLint's accessibility rules must pass.
- Only design tokens from `src/styles/index.css` for colors.
- The dashboard never shows fabricated data, and every control must perform a
  real action.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/):

```text
feat(sdk): add event model dataclasses
fix(api): reject CORS origins with trailing slashes
docs(adr): record the ingestion transport decision
```

Common types: `feat`, `fix`, `docs`, `test`, `refactor`, `build`, `ci`,
`chore`. Use a scope (`sdk`, `api`, `dashboard`, `schemas`, `docs`, `ci`) when
it helps.

## Licensing of contributions

DebugLens Edge is licensed under the [Apache License 2.0](LICENSE). Unless you
state otherwise, any contribution you intentionally submit is licensed under
the same terms, as described in section 5 of the license.
