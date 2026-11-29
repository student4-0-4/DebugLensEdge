# AGENTS.md

Instructions for AI coding agents working in this repository. Humans may find
it a useful summary too. When this file conflicts with a direct instruction
from the user, follow the user and point out the conflict.

## Project snapshot

DebugLens Edge is an open-source, local-first IoT diagnostics and security
intelligence platform. The repository is a monorepo:

| Path                   | What                                                    | Language / tools                         |
| ---------------------- | ------------------------------------------------------- | ---------------------------------------- |
| `packages/python-sdk/` | Standalone SDK `debuglens`: reference implementation of the event contract | Python 3.11+, stdlib only, Hatchling     |
| `apps/api/`            | API service `debuglens-api`, import `debuglens_api`     | FastAPI, Pydantic v2, pydantic-settings, SQLite (`sqlite3`) or PostgreSQL (psycopg 3, optional extra), optional AI providers (Ollama over the standard library; Anthropic SDK, optional extra), an OTLP/HTTP log receiver (standard library) |
| `apps/mqtt-bridge/`    | MQTT bridge `debuglens-mqtt-bridge`, import `debuglens_mqtt_bridge` | paho-mqtt, pydantic-settings |
| `apps/simulator/`      | Simulated IoT devices `debuglens-simulator`, import `debuglens_simulator` | Python 3.11+, the SDK only |
| `apps/dashboard/`      | Web dashboard `@debuglens/dashboard`                    | React 19, TypeScript 6, Vite 8, Tailwind 4 |
| `schemas/`             | Versioned JSON Schema contracts (event v1.0 is stable)  | JSON Schema 2020-12                      |
| `docs/`                | Architecture, ADRs, contracts, security baseline        | Markdown, Mermaid                        |
| `tests/`               | Repository-level tests (contracts, hygiene)             | Pytest                                   |
| `scripts/`             | Cross-platform helper scripts                           | Python                                   |

The current phase and plan are in [ROADMAP.md](ROADMAP.md). Read
[docs/architecture/overview.md](docs/architecture/overview.md) before making
structural changes.

## Ground rules

1. **Stay within the current phase.** Implement only what the task asks for.
   Do not start future-phase features (administration or deletion over HTTP,
   operators limited to devices, permission flags beyond the three roles of
   ADR-016, managing rules, findings, or incidents over HTTP, copying SQLite
   data into PostgreSQL, payload mappings in the MQTT bridge, signed or
   pseudonymized capsules, hash-chained audit entries, AI beyond the analysis
   of ADR-015, such as new AI capabilities or providers) unless asked.
2. **No fake functionality.** No placeholder APIs that pretend to work, no
   decorative controls that do nothing, and no fabricated data in the
   dashboard (device counts, incidents, scores, traffic). Missing capabilities
   get an explicit empty state.
3. **Never claim a check passed without running it**, and report failures
   honestly. Never weaken, skip, or delete tests to get a green result.
4. **No publishing.** Do not push, publish packages, create releases, or change
   Git remotes without explicit authorization from the user.
5. **Keep documentation true.** If a change makes a document inaccurate, update
   it in the same change. Clearly separate implemented from planned behavior.

## Architectural boundaries (enforced)

- The SDK has **zero runtime dependencies** and must never import FastAPI,
  Starlette, Pydantic, SQLAlchemy, database drivers, uvicorn, or
  `debuglens_api`. Ruff `banned-api` rules and
  `packages/python-sdk/tests/test_isolation.py` enforce this. Adding an SDK
  dependency requires an ADR (see ADR-002).
- Dependency direction: dashboard → API (HTTP only); API → SDK (workspace
  dependency; the API validates events with the SDK, never with its own copy of
  the rules); MQTT bridge → SDK, and → API over HTTP only (it never imports
  `debuglens_api` or touches storage; Ruff `banned-api` rules enforce this);
  simulator → SDK, and → API over HTTP only, like a device (Ruff `banned-api`
  rules; its `register` command runs `debuglens-api devices add` on the API
  host as a separate process); SDK → nothing.
- Importing the SDK must not perform I/O or network access. Only
  `debuglens._buffer.FileBuffer` uses `sqlite3`, imported when a file buffer is
  created (ADR-017); `import debuglens` never loads it (tested).
- The dashboard talks to the API only through the versioned HTTP contract
  ([docs/api/contracts.md](docs/api/contracts.md)).
- Contract changes (`schemas/`, HTTP response shapes, `debuglens.__all__`)
  follow the versioning rules in the contracts document. A change to the event
  contract touches both `schemas/event-v1.schema.json` and the SDK
  (`_limits.py`, `_events.py`); `tests/test_sdk_schema_contract.py` fails if
  they disagree.
- SDK model objects are validated on construction and must stay immutable;
  never add a code path that creates an unvalidated `Event`.
- The batch format of `POST /api/v1/events` lives in the SDK (`_batch.py`);
  the API decodes batches with `debuglens.decode_batch`, never its own copy.
- API code reaches storage only through the ports in
  `debuglens_api.storage.base`, opened by `storage/factory.py`. There are two
  adapters, SQLite (default) and PostgreSQL (ADR-011), and they must behave
  the same: storage behavior tests use the `backend_store` fixture, which runs
  them on both. Schema changes are new entries appended to `_MIGRATIONS` in
  `storage/sqlite.py` and `storage/postgresql.py`; never edit a released
  migration. psycopg is an optional dependency: import it only in
  `storage/postgresql.py`.
- Detection rules are data (ADR-012): TOML files read with `tomllib`, never
  executed, and no condition uses regular expressions. A change to the rule
  format touches both `schemas/rules-v1.schema.json` and
  `debuglens_api/rules/` (`model.py`, `loader.py`);
  `tests/test_rules_schema_contract.py` fails if they disagree. Rules run in
  the background after storage (`rules/engine.py`, through the `RuleWork`
  port) and must never slow down or fail ingestion. Rules and findings are
  read-only over HTTP.
- Correlation (ADR-013) runs in its own background task after rule evaluation
  (`correlation/engine.py`, through the `CorrelationWork` port) and works only
  on stored data. Hypotheses are deterministic (`correlation/hypotheses.py`,
  pure functions), cite their evidence, carry no numeric confidence, and are
  advisory; incidents and hypotheses are read-only over HTTP. Devices are
  grouped only through explicit links (trace ids, parent events), never by
  time alone. Hypothesis rules are part of the rule format (`[[hypotheses]]`)
  and follow the rule-format rule above.
- Incident Capsules (ADR-014) are a versioned contract: a change to their
  documents touches both `schemas/capsule-v1.schema.json` and
  `debuglens_api/capsule/` (`writer.py`); `tests/test_capsule_schema_contract.py`
  fails if they disagree. Events go into a capsule byte for byte as stored, the
  report stays static (escaped text, no scripts, no external resources), and
  exports stay bounded and logged.
- AI analysis (ADR-015) is optional and lives in `debuglens_api/ai/`, behind
  the `AnalysisProvider` port. Only `ai/anthropic_provider.py` imports the
  Anthropic SDK (an optional extra; Ruff keeps it out of the SDK and the
  bridge, and a test checks that the API imports it only when selected). A
  provider receives only the brief of `ai/brief.py`: minimized, redacted with
  the SDK's default redactor, labeled, and bounded. Nothing is sent without an
  operator's approval of the exact request (its SHA-256 digest), the worker
  sends stored requests unchanged, every answer passes `ai/answer.py`'s checks,
  and analyses never change hypotheses or trigger anything.
- Operator roles and the audit log (ADR-016): the API checks permissions with
  `require_permission` (`api/v1/dependencies.py`), which also records every
  refusal; the role-to-permission mapping lives only in `debuglens_api/access.py`.
  The audit log is append-only: the `AuditStore` port adds and lists entries,
  only retention deletes them (and records that), and a database trigger
  refuses updates. An administrative change and its entry are written in the
  same transaction (the `audit=` arguments of the storage ports), and no
  capsule leaves without its entry. Entries never hold tokens, token hashes,
  event content, briefs, or AI answers. Devices and operators stay managed on
  the API host only.
- Anomaly detection (ADR-019) lives in `debuglens_api/anomalies/`: detectors
  are data (`[[anomalies]]` tables, part of the rule format, so the rule-format
  rule above applies), the statistics are pure functions
  (`anomalies/statistics.py`), and readings are assessed in each step of rule
  evaluation, through the `RuleWork` port. Verdicts are deterministic, cite
  their numbers, never state probabilities, and never exceed `warning`.
- The OpenTelemetry receiver (ADR-018) lives in `debuglens_api/otlp/` and
  `api/v1/otlp.py`. It reads OTLP with the standard library: Ruff bans
  `opentelemetry` and `google.protobuf` imports in the API's source, and those
  packages are development dependencies for the tests and `examples/otel`
  only. Records are mapped to SDK `Event`s, redacted with the SDK's default
  redactor, and stored through `store_events` like any other event; the token
  decides the device. Decoding stays bounded (`otlp/model.py`), the mapping's
  limits follow the event contract (`tests/test_otlp_contract.py`), and the
  decoders are tested against OpenTelemetry's official bindings.
- The integration status (`api/v1/integrations.py`) reports only what the API
  observed: a database check, the in-memory ingestion counters of `activity.py`,
  and the latest finished AI analysis. It never contacts a provider or another
  system, never claims `connected` from configuration alone, and reads the
  `User-Agent` only to tell clients apart (never logged, stored, or returned).
- Architectural changes need a new ADR in `docs/architecture/decisions/`.

## Security rules

Follow [docs/security/baseline.md](docs/security/baseline.md). In particular:

- Never commit secrets, real configuration, database files, or bridge token
  files. New settings go into `.env.example` (a test checks that every API and
  bridge setting is documented).
- Device (`dlt_`) and operator (`dlo_`) tokens are shown once and stored only
  as hashes; never log them, echo them in responses, or write them anywhere
  else, and never accept one kind in place of the other. Stored data is
  readable over HTTP only with an operator token (ADR-010), and exporting,
  requesting AI analyses, and reading the audit log need a role that permits
  them (ADR-016).
- The dashboard keeps the operator token in the tab's session storage only
  (never cookies or local storage) and renders event content as text, never
  as HTML.
- Values reach SQL only as bound parameters; never format them into SQL text.
- The PostgreSQL password never goes into the URL or into logs, and
  connections to a PostgreSQL server on another machine verify its TLS
  certificate unless an operator explicitly allows otherwise.
- No network scanning, device probing, remote device commands, or automatic
  remediation.
- Never execute, `eval`, or unsafely deserialize imported content.
- No telemetry, analytics, or external runtime resources (CDNs, web fonts).
- Never log client addresses, query strings, headers, bodies, or secrets.
- CORS origins are always explicit; wildcards are rejected. Browsers may only
  `GET`, except to request an AI analysis (`ApiCorsMiddleware`).
- AI integrations are optional, disabled by default, and advisory only
  (ADR-005, ADR-015). Never log briefs, AI answers, or provider keys; never
  read provider credentials from anywhere but `Settings`; and treat event
  content as untrusted input to models (prompt injection).

## Commands

Run everything from the repository root. Commands work in PowerShell and POSIX
shells; do not chain with `&&` in documentation (Windows PowerShell 5.1 does not
support it).

```bash
# Setup
uv sync --all-packages
pnpm install

# Run
uv run debuglens-api            # API on http://127.0.0.1:8000
pnpm dev                        # dashboard on http://localhost:5173

# Devices and operators (database in DEBUGLENS_API_DATA_DIR, default data/)
uv run debuglens-api devices add <device-id>     # prints the token once
uv run debuglens-api devices list                # also: rotate, revoke, delete --yes
uv run debuglens-api operators add <name>        # a viewer; --role responder or admin
uv run debuglens-api operators list              # also: set-role, rotate, revoke
uv run debuglens-api audit list                  # the audit log; --json for JSON lines
uv run debuglens-api rules check examples/rules  # validate rule files (DEBUGLENS_API_RULES_DIR)
uv run debuglens-api capsule verify <file>.zip   # check that an Incident Capsule is intact

# MQTT bridge (needs DEBUGLENS_BRIDGE_TOKENS_FILE and an MQTT broker)
uv run debuglens-mqtt-bridge

# Simulated devices (apps/simulator/README.md)
uv run debuglens-simulator register --devices 3   # on the API host; writes simulator-tokens.toml
uv run debuglens-simulator run --devices 3        # until Ctrl+C; --dry-run sends nothing
uv run debuglens-simulator story                  # one incident (DEBUGLENS_TOKEN of gateway-01)

# Containers (docs/docker.md; .env from .env.docker.example)
docker compose up --build --detach
docker compose exec api debuglens-api operators add <name> --role admin

# Python checks
uv run ruff check .
uv run ruff format --check .
uv run mypy                                   # scripts/, tests/, examples/
uv run --directory packages/python-sdk mypy
uv run --directory apps/api mypy
uv run --directory apps/mqtt-bridge mypy
uv run --directory apps/simulator mypy
uv run pytest                                 # PostgreSQL tests need DEBUGLENS_TEST_POSTGRESQL_BIN or _URL

# Packages
uv build --package debuglens --out-dir dist/sdk
python scripts/verify_sdk_wheel.py dist/sdk
uv build --package debuglens-api --out-dir dist/api
uv build --package debuglens-mqtt-bridge --out-dir dist/mqtt-bridge
uv build --package debuglens-simulator --out-dir dist/simulator

# Frontend checks
pnpm format:check
pnpm lint
pnpm typecheck
pnpm test
pnpm build
pnpm check                      # all frontend checks in order
pnpm test:e2e                   # Playwright against the real API (installed Edge locally)
```

## Coding standards

**Python**

- Python 3.11 compatible; type hints everywhere; MyPy strict must pass.
- Ruff lint and format must pass. Google-style docstrings on public code.
- Absolute imports only; timezone-aware datetimes; `pathlib` for paths.
- API configuration goes through `debuglens_api.config.Settings` and bridge
  configuration through `debuglens_mqtt_bridge.config.BridgeSettings`; never
  read `os.environ` directly in application code.
- Use the logging module with `extra=` for structured context; never `print`
  in library or service code.
- Tests: Pytest, hermetic (the API and bridge test suites clear their
  `DEBUGLENS_*` variables and run in a temporary directory). Test files need
  full type annotations. Bridge tests use the minimal MQTT broker in
  `apps/mqtt-bridge/tests/mqtt_testing.py`; no external broker is needed.
  PostgreSQL tests use `apps/api/tests/postgresql_testing.py`: a throwaway
  cluster from `DEBUGLENS_TEST_POSTGRESQL_BIN`, or a server from
  `DEBUGLENS_TEST_POSTGRESQL_URL`; without either they are skipped
  ([development guide](docs/development.md#postgresql-tests)). Report skipped
  PostgreSQL tests as not run.

**TypeScript and React**

- Strict TypeScript (`exactOptionalPropertyTypes`, `noUncheckedIndexedAccess`);
  no `any`; ESLint (type-aware, accessibility rules) with zero warnings;
  Prettier formatting.
- Keep logic framework-independent where possible (see
  `src/features/api-health/apiHealthMonitor.ts`) and test it with Vitest.
- Test components through the full app with `src/test/renderApp.tsx` and
  Testing Library queries by role and accessible name.
- End-to-end tests (Playwright, `apps/dashboard/e2e`) run against the real API
  in a throwaway data directory; they register devices and operators with the
  `debuglens-api` command and keep tokens in memory, never printing them.
- Use design tokens from `src/styles/index.css`; the default Tailwind palette
  is disabled on purpose.
- Accessibility: semantic landmarks, labeled controls, visible focus, keyboard
  support, status text in addition to color.

## Dependencies

- Add a dependency only with a clear need, and prefer the standard library.
- Always commit updated lockfiles (`uv.lock`, `pnpm-lock.yaml`).
- pnpm rejects versions published very recently (`minimumReleaseAgeStrict`);
  request a version range that allows an older release instead of adding an
  exception.
- TypeScript stays on 6.0.x until `typescript-eslint` supports 7.x.

## Environment notes

- On machines whose HTTPS traffic is inspected by antivirus or proxy software,
  uv needs `UV_SYSTEM_CERTS=true` to use the operating system's trust store.
- `pnpm dev` uses a strict port (5173) because the API's development CORS
  allowlist expects it.

## Definition of done for a change

- All checks listed above pass locally, and new behavior has tests.
- Documentation, `.env.example`, and `CHANGELOG.md` (`Unreleased`) are updated
  where relevant.
- No secrets, no fabricated data, no scope creep beyond the task.
