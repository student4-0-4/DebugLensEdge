# Development guide

All commands run from the repository root and work the same in Windows
PowerShell and in POSIX shells (bash, zsh) unless a section says otherwise.

## Prerequisites

| Tool    | Version                                         | Install                                                       |
| ------- | ----------------------------------------------- | ------------------------------------------------------------- |
| Git     | any recent                                      | <https://git-scm.com/>                                        |
| Python  | 3.11 or newer (3.12 is the default, see `.python-version`) | uv can install it: `uv python install 3.12`          |
| uv      | 0.13 or newer                                   | <https://docs.astral.sh/uv/getting-started/installation/>     |
| Node.js | 24 LTS recommended (`.nvmrc`); 22.22.2+ supported | <https://nodejs.org/>                                       |
| pnpm    | 12.23.0 (pinned in `package.json`)              | `corepack enable` or `npm install --global pnpm@12.23.0`      |
| PostgreSQL | optional: 15 or newer, for the [PostgreSQL tests](#postgresql-tests) | <https://www.postgresql.org/download/> |

## First-time setup

```bash
git clone <repository-url> debuglens-edge
cd debuglens-edge
uv sync --all-packages    # Python: creates .venv with the SDK, the API, and dev tools
pnpm install              # Frontend: installs the dashboard workspace
```

No configuration is needed for local development: the defaults connect the
dashboard to the API. To override settings, copy `.env.example` to `.env` and
uncomment what you need:

```bash
cp .env.example .env              # POSIX shells
Copy-Item .env.example .env       # Windows PowerShell
```

## Running the stack

Use two terminals:

```bash
uv run debuglens-api              # API on http://127.0.0.1:8000 (add --reload while editing)
pnpm dev                          # Dashboard on http://localhost:5173
```

Open <http://localhost:5173>. The header shows the live API connection state;
stop the API and press **Check now** on the Overview page to see the
_Disconnected_ state.

The API keeps registered devices and ingested events in
`data/debuglens.sqlite3` (git-ignored; `DEBUGLENS_API_DATA_DIR` moves it), or
in PostgreSQL when `DEBUGLENS_API_POSTGRESQL_URL` is set (see the
[API README](../apps/api/README.md#using-postgresql)). Delete the `data/`
directory to start over. To send events locally, register a
device and run the SDK example in a third terminal:

```bash
uv run debuglens-api devices add greenhouse-node-07   # prints the token once
uv run debuglens-api devices list                     # devices and their event counts
```

Then set `DEBUGLENS_TOKEN` to the printed token and run
`uv run python examples/sdk/send_events.py` (see
[examples/README.md](../examples/README.md) for both shells).

To see the stored devices and events in the dashboard, create an operator token
and paste it on the dashboard's sign-in page (top bar, **Sign in**). New
operators are viewers; an admin may also export capsules, request AI analyses,
and read the audit log (ADR-016):

```bash
uv run debuglens-api operators add alice --role admin    # prints the operator token once
uv run debuglens-api audit list                          # what has been recorded so far
```

To try detection rules, check the example rule files and start the API with
them (they can be used as they are; copy them into a directory of your own to
change them):

```bash
uv run debuglens-api rules check examples/rules                                  # lists the rules
DEBUGLENS_API_RULES_DIR=examples/rules uv run debuglens-api                      # POSIX shells
$env:DEBUGLENS_API_RULES_DIR = 'examples/rules'; uv run debuglens-api            # Windows PowerShell
```

Events that match an enabled rule become findings within a few seconds, and
related findings become incidents a few seconds later: the dashboard's Rules
page lists the loaded rules and hypothesis rules, the Findings page their
findings, and the Incidents page the incidents with their hypotheses.
`examples/sdk/send_events.py` sends readings and a log entry, which the example
rules do not flag on their own; failed logins and the overheating story of
`examples/sdk/send_overheating_incident.py` (see
[examples/README.md](../examples/README.md)) do.

To try the MQTT bridge, run an MQTT broker on this machine (for example
[Mosquitto](https://mosquitto.org/) on port 1883; the repository does not
include one), put the device's token into `mqtt-bridge-tokens.toml`
(git-ignored), and start the bridge in another terminal:

```bash
DEBUGLENS_BRIDGE_TOKENS_FILE=mqtt-bridge-tokens.toml uv run debuglens-mqtt-bridge             # POSIX shells
$env:DEBUGLENS_BRIDGE_TOKENS_FILE = 'mqtt-bridge-tokens.toml'; uv run debuglens-mqtt-bridge   # Windows PowerShell
```

`uv run python examples/mqtt/publish_events.py` then publishes events as the
device. The bridge's tests do not need a broker: they bring a minimal one.

To try the optional AI analysis, install [Ollama](https://ollama.com/), pull a
model, and start the API with it as the AI provider (along with the example
rules, so that there are incidents to analyze):

```bash
ollama pull llama3.2
DEBUGLENS_API_RULES_DIR=examples/rules DEBUGLENS_API_AI_PROVIDER=ollama DEBUGLENS_API_AI_MODEL=llama3.2 uv run debuglens-api
```

```powershell
ollama pull llama3.2
$env:DEBUGLENS_API_RULES_DIR = 'examples/rules'; $env:DEBUGLENS_API_AI_PROVIDER = 'ollama'; $env:DEBUGLENS_API_AI_MODEL = 'llama3.2'
uv run debuglens-api
```

An incident's page then has an **AI analysis** panel: review what would be
sent, send it, and read the analysis when it ends. Start Ollama with
`OLLAMA_NO_CLOUD=1` to keep it local. The API's tests do not need Ollama or an
Anthropic key: `apps/api/tests/ai_testing.py` provides a local HTTP server that
plays either provider and records what it receives.

Useful API URLs in development:

- <http://127.0.0.1:8000/api/v1/health/live>: liveness probe
- <http://127.0.0.1:8000/api/v1/health/ready>: readiness probe (database)
- `GET http://127.0.0.1:8000/api/v1/devices`, `.../api/v1/events`,
  `.../api/v1/rules`, `.../api/v1/findings`, and `.../api/v1/incidents`:
  stored data, rules, findings, and incidents (needs an operator token)
- `GET http://127.0.0.1:8000/api/v1/incidents/{incident_id}/capsule`: an
  incident as an Incident Capsule (ZIP; needs a responder or admin token)
- `GET http://127.0.0.1:8000/api/v1/ai/provider` and
  `.../api/v1/incidents/{incident_id}/analysis-request`: whether AI analysis is
  on (any operator token), and exactly what an analysis would send (needs a
  responder or admin token)
- `GET http://127.0.0.1:8000/api/v1/audit-log`: the audit log (needs an admin
  token)
- `POST http://127.0.0.1:8000/api/v1/events`: ingest a batch of events (needs
  a device token)
- `POST http://127.0.0.1:8000/api/v1/events/validate`: validate an event
  without storing it (see [examples/README.md](../examples/README.md) for
  `curl` and PowerShell commands)
- <http://127.0.0.1:8000/api/docs>: Swagger UI (loads its assets from a CDN)
- <http://127.0.0.1:8000/api/openapi.json>: OpenAPI document

To try the production build of the dashboard against the local API:

```bash
pnpm build
pnpm preview                      # http://localhost:4173, proxies /api to 127.0.0.1:8000
```

## Python checks

```bash
uv run ruff check .                              # lint
uv run ruff format --check .                     # formatting (use "ruff format ." to fix)
uv run mypy                                      # type-check scripts/, tests/, examples/
uv run --directory packages/python-sdk mypy      # type-check the SDK
uv run --directory apps/api mypy                 # type-check the API
uv run --directory apps/mqtt-bridge mypy         # type-check the MQTT bridge
uv run --directory apps/simulator mypy           # type-check the simulator
uv run pytest                                    # all Python test suites
```

Each member project is type-checked from its own directory with its own MyPy
configuration, so the projects stay independent. Run a single suite with, for
example, `uv run pytest apps/api/tests`.

### PostgreSQL tests

The API's storage tests run on SQLite and on PostgreSQL. The PostgreSQL ones
need a server and are skipped without one. Give them either of these:

- The `bin` directory of a PostgreSQL installation. The tests start a
  throwaway cluster in a temporary directory, reachable from 127.0.0.1 only
  with a random password, and delete it afterwards; no running server or
  administrator rights are needed. On Windows, the zip archive of the binaries
  linked from <https://www.postgresql.org/download/windows/> is enough.

  ```bash
  DEBUGLENS_TEST_POSTGRESQL_BIN=/usr/lib/postgresql/17/bin uv run pytest apps/api/tests   # POSIX shells
  $env:DEBUGLENS_TEST_POSTGRESQL_BIN = 'C:\pgsql\bin'; uv run pytest apps/api/tests       # Windows PowerShell
  ```

- An existing server, as a URL whose user may create databases. The tests
  create a database of their own, drop it at the end, and touch nothing else.

  ```bash
  DEBUGLENS_TEST_POSTGRESQL_URL=postgresql://postgres@127.0.0.1:5432/postgres uv run pytest apps/api/tests
  ```

`DEBUGLENS_TEST_POSTGRESQL_REQUIRED=1` turns the skips into failures; CI sets
it and runs the tests against PostgreSQL 15 and 19.

### AI provider tests

The AI analysis tests need neither Ollama nor an Anthropic API key, and make no
network requests: `apps/api/tests/ai_testing.py` runs a local HTTP server that
answers as Ollama or as Anthropic's Messages API would, and records each request,
so the tests check what DebugLens sends byte for byte. `uv sync --all-packages`
installs the API's optional `anthropic` extra, so that the Claude adapter is
type-checked and tested too.

### Building packages

```bash
uv build --package debuglens --out-dir dist/sdk          # SDK sdist and wheel
python scripts/verify_sdk_wheel.py dist/sdk              # isolated install check
uv build --package debuglens-api --out-dir dist/api      # API sdist and wheel
uv build --package debuglens-mqtt-bridge --out-dir dist/mqtt-bridge   # bridge sdist and wheel
```

`verify_sdk_wheel.py` creates a fresh virtual environment with the standard
library, installs the wheel with `pip --no-index` (which proves it has no
runtime dependencies), and imports it in isolated mode. Delete `dist/` before
building if it contains older wheels.

## Frontend checks

```bash
pnpm format:check     # Prettier (use "pnpm format" to fix)
pnpm lint             # ESLint, type-aware, zero warnings allowed
pnpm typecheck        # TypeScript (strict)
pnpm test             # Vitest
pnpm build            # type-check and production build
pnpm check            # all of the above, in order
```

The root scripts run the same script in every workspace package. Inside
`apps/dashboard`, `pnpm test:watch` runs Vitest in watch mode.

### End-to-end tests

`pnpm test:e2e` runs the Playwright tests in `apps/dashboard/e2e` against the
real stack. It starts the API (`uv run debuglens-api` with SQLite in
`apps/dashboard/test-results/stack` and the example rules) on
`http://127.0.0.1:8787` and the dashboard's dev server on
`http://localhost:5187`, so a development setup on 8000 and 5173 keeps running.
The tests register devices and operators with `debuglens-api`, as an
administrator would, send the simulator's incident story, and then work through
the dashboard: empty states on a fresh installation, the incident from its
events to an exported capsule, the three roles, invalid and revoked tokens, the
tab's session storage, an unreachable API, and every page on a phone and a
desktop (with screenshots in `apps/dashboard/test-results`).

```powershell
uv sync --all-packages
pnpm install
pnpm test:e2e
```

- Locally the tests use the installed Microsoft Edge, so no browser is
  downloaded. To use Playwright's Chromium instead, as CI does, run
  `pnpm --filter @debuglens/dashboard exec playwright install chromium` once and
  set `DEBUGLENS_E2E_BROWSER=chromium`.
- `DEBUGLENS_E2E_API_PORT` and `DEBUGLENS_E2E_DASHBOARD_PORT` move the two
  servers to other ports.
- Every run starts with an empty database: Playwright empties
  `apps/dashboard/test-results` first. The servers and commands ignore the
  `DEBUGLENS_*` and `VITE_*` variables of your shell and the repository's
  `.env` file.
- The test operators' tokens stay in the tests' memory. Playwright's traces of
  failed tests (in `test-results`) contain them, for that throwaway database
  only.

## Pre-commit hooks (optional)

```bash
uv tool install pre-commit
pre-commit install            # run the hooks on every commit
pre-commit run --all-files    # run them once on the whole repository
```

The hooks check whitespace, YAML, TOML, and JSON syntax, private keys, large
files, Ruff, GitHub workflow and Dependabot schemas, GitHub Actions security
(zizmor), and new secrets (detect-secrets, against the reviewed findings in
`.secrets.baseline`; `python scripts/update_secrets_baseline.py` refreshes it). Frontend formatting and linting run through local hooks that
use the workspace's own `pnpm` installation.

## Configuration reference

| Variable                             | Used by   | Default                                              |
| ------------------------------------ | --------- | ---------------------------------------------------- |
| `DEBUGLENS_API_ENVIRONMENT`          | API       | `development`                                        |
| `DEBUGLENS_API_HOST`                 | API       | `127.0.0.1`                                          |
| `DEBUGLENS_API_PORT`                 | API       | `8000`                                               |
| `DEBUGLENS_API_LOG_LEVEL`            | API       | `INFO`                                               |
| `DEBUGLENS_API_LOG_FORMAT`           | API       | `json` (`console` is easier to read locally)         |
| `DEBUGLENS_API_CORS_ALLOWED_ORIGINS` | API       | Vite dev origins in development, none in production  |
| `DEBUGLENS_API_API_DOCS_ENABLED`     | API       | `true` in development, `false` in production         |
| `DEBUGLENS_API_DATA_DIR`             | API       | `data` (database directory, relative to the working directory) |
| `DEBUGLENS_API_POSTGRESQL_URL`       | API       | unset: SQLite in the data directory; set: that PostgreSQL database (needs the `postgresql` extra) |
| `DEBUGLENS_API_POSTGRESQL_PASSWORD`  | API       | unset (a PostgreSQL password file may provide it)    |
| `DEBUGLENS_API_POSTGRESQL_ALLOW_INSECURE` | API  | `false`: a remote PostgreSQL server needs verified TLS |
| `DEBUGLENS_API_RULES_DIR`            | API       | unset: no detection rules (a directory of `*.toml` rule files) |
| `DEBUGLENS_API_CORRELATION_WINDOW_SECONDS` | API | `1800`: one device's findings at most this many seconds apart share an incident |
| `DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE` | API | `120` ingestion requests per device and minute |
| `DEBUGLENS_API_RETENTION_DAYS_TELEMETRY`, `..._LOG`, `..._SECURITY` | API | unset: keep events of that kind |
| `DEBUGLENS_BRIDGE_*`                 | MQTT bridge | Token file (required), API URL, broker host, port, TLS, CA file, credentials, client id, topic prefix, logging: see [`apps/mqtt-bridge/README.md`](../apps/mqtt-bridge/README.md) |
| `VITE_DEBUGLENS_API_BASE_URL`        | Dashboard | `http://127.0.0.1:8000` (dev server), same origin (builds) |

The API reads `.env` from its working directory; the dashboard reads the
repository-root `.env` (Vite `envDir`). Starting both from the repository root
lets one file configure both.

Setting a variable for one command:

```bash
DEBUGLENS_API_LOG_FORMAT=console uv run debuglens-api                       # POSIX shells
$env:DEBUGLENS_API_LOG_FORMAT = 'console'; uv run debuglens-api             # Windows PowerShell
```

## Troubleshooting

**`Port 5173 is already in use`.** The dev server refuses to move to another
port, because the API's CORS allowlist only knows port 5173. Stop the other
process, or run the dashboard on another port and add that origin to
`DEBUGLENS_API_CORS_ALLOWED_ORIGINS`.

**The dashboard shows _Disconnected_ while the API is running.** Check the
browser console for a CORS error. The dashboard's origin (shown in the
Overview panel) must be listed in `DEBUGLENS_API_CORS_ALLOWED_ORIGINS`, and
`DEBUGLENS_API_ENVIRONMENT` must be `development` for the default allowlist to
apply.

**`invalid peer certificate: UnknownIssuer` from uv.** A proxy or antivirus
product is intercepting HTTPS with its own root certificate. Let uv use the
operating system's trust store: set `UV_SYSTEM_CERTS=true` (or pass
`--system-certs`). Node.js needs `NODE_EXTRA_CA_CERTS` pointing at the same
root certificate.

**pnpm refuses to install a version.** pnpm is configured to reject versions
published very recently (`minimumReleaseAgeStrict`). Request a version range
that allows an older release, or wait. Exceptions must be added deliberately to
`pnpm-workspace.yaml` and reviewed.

**`Invalid DebugLens API configuration` at startup.** The message names each
invalid `DEBUGLENS_API_*` variable; `.env.example` documents the accepted
values.

**The API does not start: `cannot open the database` or `schema version`.**
The data directory must be writable (`DEBUGLENS_API_DATA_DIR`). A database
created by a newer version of `debuglens-api` is refused rather than changed:
upgrade, or point `DEBUGLENS_API_DATA_DIR` at another directory.

**The API does not start: `cannot use the PostgreSQL database`.** The rest of
the message is libpq's or the server's reason (possibly in the server's
language). Check that the server is reachable from the API host, that the
database exists, and the password (`DEBUGLENS_API_POSTGRESQL_PASSWORD` or a
password file). For a server on another machine, libpq verifies its
certificate: name the CA file with `sslrootcert=` in the URL. `PostgreSQL
support is not installed` means the `postgresql` extra is missing
(`pip install "debuglens-api[postgresql]"`).

**The API does not start: `Invalid detection rules`.** A rule file in
`DEBUGLENS_API_RULES_DIR` is invalid; the message names each file and key.
`uv run debuglens-api rules check` lists the same problems without starting the
server. The rule format is specified in
[docs/api/contracts.md](api/contracts.md#detection-rule-format-v1).

**A rule matches but no finding appears.** Findings appear a few seconds after
their events are stored, and rules apply only to events stored after the API
loaded them. A rule with a `threshold` needs that many matching events from one
device within `window_seconds`, by the events' `occurred_at`; disabled rules
(`enabled = false`) are listed but not evaluated.

**Findings of two devices are not in one incident.** Findings of different
devices are grouped only when their evidence shares a W3C trace id
(`correlation.trace_id`) or a parent event (`correlation.parent_event_id`),
never by time alone. Findings of one device share an incident when their
activity is at most `DEBUGLENS_API_CORRELATION_WINDOW_SECONDS` apart. A
declared relation (`[[hypotheses]]`) becomes a hypothesis only when both
findings are in one incident, in the right order, and within its
`max_delay_seconds`.

**Events are answered with `401`.** The token is wrong, was rotated, or the
device was revoked: `uv run debuglens-api devices list` shows the device's
status, and `devices rotate <device-id>` issues a new token. The device
commands and the server must use the same data directory, so run both from the
repository root (or set the same `DEBUGLENS_API_DATA_DIR`).

**The dashboard signs out or refuses the token.** Operator tokens start with
`dlo_` (device tokens do not work there). `uv run debuglens-api operators list`
shows whether the operator was revoked; `operators rotate <name>` issues a new
token.

**The dashboard has no "Export capsule" button, or says a role does not permit
something.** The operator's role does not permit it: `operators list` shows the
role, and `operators set-role <name> responder` (or `admin`) changes it. Sign
in again afterwards: the dashboard reads the role at sign-in. Refused requests
are in `uv run debuglens-api audit list --outcome denied`.

**PowerShell blocks `pnpm` (`running scripts is disabled on this system`).**
Allow signed scripts for your user once with
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or call `pnpm.cmd`.
