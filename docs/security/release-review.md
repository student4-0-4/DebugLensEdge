# Security review before the first release

This document records the security review made before the first public
release of DebugLens Edge (0.1.0): what was checked, what was found, and what
was accepted. It describes the repository as of 2026-11-29. Repeat the checks
before every release ([Repeating the checks](#repeating-the-checks)).

The controls themselves are described in the
[security baseline](baseline.md); how to report a vulnerability is in
[SECURITY.md](../../SECURITY.md).

## Scope

The SDK, the API, the MQTT bridge, the simulator, the dashboard, the container
images and the Compose file, the CI workflows, and the Git history.

## Checks and results

| Check | How | Result |
| ----- | --- | ------ |
| Known vulnerabilities in Python dependencies | `pip-audit` against the OSV database, for every package locked in `uv.lock`: all workspace members, extras, and development groups (61 packages) | None found |
| Known vulnerabilities in frontend dependencies | `pnpm audit` (the GitHub advisory database, through the npm registry) | One moderate advisory in a development-only dependency, accepted (below). Repeated on 2026-12-03, after the `Security` workflow failed: a critical advisory published since, in `cross-spawn` ([GHSA-ghv9-86vm-4v8m](https://github.com/advisories/GHSA-ghv9-86vm-4v8m), command injection on Windows when spawning batch files), reached through ESLint and other development tools; fixed by locking `cross-spawn` 7.1.2, which ESLint's range allows. A second moderate advisory in the same `minimatch`, accepted (below) |
| Secrets in the Git history | Every added line searched for DebugLens tokens, Anthropic, AWS, GitHub, and Slack keys, private keys, and passwords in URLs; every file ever added checked for `.env` files, databases, token files, and keys | Only test fixtures, canary values, and the documented templates `.env.example` and `.env.docker.example` |
| Secrets in tracked files | detect-secrets 1.5.0 over every tracked file | 42 findings, each reviewed: test fixtures of the redaction and configuration tests, hexadecimal ids and digests, commit SHAs of pinned hooks, and example cursors. They are recorded in `.secrets.baseline`; new findings fail the pre-commit hook and CI |
| Static analysis | Ruff with the flake8-bandit rules (`S`), MyPy (strict), ESLint (type-aware, with accessibility rules), and zizmor for the GitHub workflows | Clean. CodeQL (`security-extended` queries for Python, TypeScript, and the workflows) runs in the `Security` workflow on GitHub only |
| Secrets in logs | Tests against real server processes search the logs for device and operator tokens, AI provider keys, and AI answers | None found |
| AI providers | Fake provider servers on this machine for Ollama and for Anthropic's Messages API, called through Anthropic's SDK: nothing is sent before an operator approves the request, the sent request is the reviewed one, only the configured key is used, and redirects and proxies are not followed | Pass. No data reached a real provider; no real model or key was used |
| The dashboard in a browser | Playwright end-to-end tests: the token in session storage only, no cookies, invalid and revoked tokens, the three roles, an unreachable API | Pass, locally on Microsoft Edge |
| Incident Capsules that are handed over | `debuglens-api capsule verify`, added in this review: bounded reading without extraction, the capsule's shape, checksums, and text shown without control characters | Added, with tests |

## Accepted risks

- **minimatch, two moderate advisories
  ([GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249),
  [GHSA-c859-jr93-m5j4](https://github.com/advisories/GHSA-c859-jr93-m5j4)).**
  Crafted glob patterns can make `minimatch` 7 to 11.0.0 slow, and its
  `escape()` can return a pattern that matches more or less than the literal
  text (fixed in 11.0.8). The dashboard's development dependency
  `eslint-plugin-jsx-a11y-x` 0.2.0 requires `minimatch` 10. ESLint matches only
  patterns from this repository's own configuration, and the built dashboard
  does not contain the package. Release 0.2.1 of the plugin (2026-12-02) no
  longer depends on `minimatch`; adopt it once it is a week old, as Dependabot's
  cooldown does. The `Security` workflow fails on high and critical advisories
  only, so these do not block it.
- **Container images run in CI only.** Docker was not available where the
  images and the Compose file were written. The `CI (containers)` workflow
  builds the images and starts the stack on every push, and it has passed for
  `main` since 2026-11-29; the `mqtt` profile, events through the stack, and
  TLS in front of it were not run. Check them before relying on them
  ([docs/docker.md](../docker.md)).
- **Known gaps of the design**, listed under
  [Not implemented yet](baseline.md#not-implemented-yet-known-gaps): no
  built-in TLS, roles that do not limit which devices an operator reads,
  unsigned capsules, and an audit log that the host's administrators can
  change.

## Repeating the checks

From the repository root:

```powershell
uv export --all-packages --all-extras --all-groups --format requirements-txt --no-emit-workspace --no-hashes --frozen -o dist/requirements-audit.txt
uvx pip-audit -r dist/requirements-audit.txt --no-deps --disable-pip --vulnerability-service osv
pnpm audit
```

`dist/` is ignored by Git. `python scripts/update_secrets_baseline.py` scans
the tracked files for secrets and lists findings that are not reviewed yet.
The `Security` workflow runs the dependency audits, the secrets scan, and
CodeQL on every push and weekly.
