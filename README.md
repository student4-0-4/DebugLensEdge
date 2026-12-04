# DebugLens Edge

**Open-source, local-first IoT diagnostics and security intelligence.**

DebugLens Edge collects what your IoT devices report (sensor readings,
application logs, and security events such as failed logins), finds the
problems in it with rules that you can read, groups related problems into
**incidents**, and explains each incident with **hypotheses that cite their
evidence**. It runs on your own computer or server; nothing is sent anywhere
unless you configure it. AI assistance is optional and never required.

> **Project status: Phase 11, release readiness (in progress).** Nothing has
> been released yet and the packages are not on PyPI: you install DebugLens
> Edge from this repository. It is developed on Windows, and CI on GitHub
> tests every push on Ubuntu (Python 3.11 to 3.14, PostgreSQL 15 and 19, the
> dashboard in Chromium, the containers with Docker Compose), and the Python
> tests also on Windows. The Linux server instructions follow the first run on
> Fedora; the parts that could not be run anywhere are marked as not tested.
> See [Current status](#current-status) and the [roadmap](ROADMAP.md).

## What it is for

When an IoT device misbehaves, the evidence is scattered: readings in one
place, application logs in another, authentication failures somewhere else,
often from devices with unreliable connections. Finding the cause means
correlating these by hand, and the conclusion is rarely traceable to the
evidence. Many tools need a cloud service, look at one kind of signal only, or
state conclusions without showing why.

DebugLens Edge does this instead:

1. **Devices send events** to its API: with the Python SDK, through an MQTT
   broker and the MQTT bridge, or as OpenTelemetry logs. Each device has its own
   token.
2. **Detection rules** (TOML files you write or copy from the examples) and
   **anomaly detectors** (which learn each device's normal readings) turn
   matching events into **findings**, each with the events behind it.
3. **Correlation** groups findings of one device that happen close together,
   and findings of several devices that share a trace, into **incidents**, with
   root-cause **hypotheses** such as "overheating may cause application
   errors" that cite the findings and events they rest on.
4. **Operators** investigate in the **web dashboard**, export an incident as an
   **Incident Capsule** (a ZIP file with the evidence and an offline report) to
   share it, and may ask a local or remote AI model for a second opinion, after
   reviewing exactly what would be sent.

For example: a gateway's fan stalls, its temperature climbs to 92 °C, and its
application starts failing. With the example rules, DebugLens Edge records
three findings (overheating, a burst of errors, and an unusual temperature),
groups them into one incident, and proposes three hypotheses, each with the
readings and log records it is based on. The simulator tells exactly this story, so you can see it without hardware.

What it does not do: it never scans networks, probes devices, sends commands to
devices, or changes anything automatically. An empty incident list is not an
all-clear: only the loaded rules are checked. The dashboard never shows sample
or invented data.

## How it works

```mermaid
flowchart LR
    app["IoT application + DebugLens SDK"] -- "event batches<br/>(device token)" --> api["DebugLens API<br/>(FastAPI)"]
    device["MQTT device"] -- "v1 events" --> broker["MQTT broker"]
    broker --> bridge["MQTT bridge"]
    bridge -- "event batches<br/>(device tokens)" --> api
    otel["Application with OpenTelemetry"] -- "OTLP/HTTP logs<br/>(device token)" --> api
    api --> store[("Event store<br/>SQLite or PostgreSQL")]
    rules["Detection rules<br/>(TOML rule files)"] --> api
    api --> findings[("Findings")]
    findings --> incidents[("Incidents and<br/>hypotheses")]
    incidents --> capsule["Incident Capsule<br/>(ZIP export)"]
    incidents -. "on request,<br/>redacted brief" .-> ai["Optional AI analysis<br/>(Ollama or Claude)"]
    dashboard["Web dashboard<br/>(React)"] -- "HTTP /api/v1" --> api
```

| Component       | Path                   | What it is                                                               |
| --------------- | ---------------------- | ------------------------------------------------------------------------ |
| API             | `apps/api/`            | `debuglens-api`: receives and stores events, evaluates rules and anomaly detectors, correlates incidents, exports capsules, serves the dashboard's data to signed-in operators, and manages devices and operators from the command line. |
| Dashboard       | `apps/dashboard/`      | The web interface: devices, events, rules, findings, incidents with hypotheses, capsules, AI analysis, integrations, and the audit log. |
| Python SDK      | `packages/python-sdk/` | `debuglens`: builds, validates, redacts, and delivers events from your devices' Python code, with buffering and retries. No dependencies. |
| MQTT bridge     | `apps/mqtt-bridge/`    | `debuglens-mqtt-bridge`: forwards events that devices publish to an MQTT broker. |
| Simulator       | `apps/simulator/`      | `debuglens-simulator`: simulated devices and an incident story, for trying DebugLens Edge and for demonstrations. |
| Contracts       | `schemas/`, `docs/api/` | The versioned HTTP API, event format v1.0, rule format v1, and Incident Capsule format v1. |

The [architecture overview](docs/architecture/overview.md) explains the design
and links the architecture decision records.

## Installation

You install DebugLens Edge from this repository with two package managers:
[uv](https://docs.astral.sh/uv/) for the Python parts and pnpm for the
dashboard. The commands are the same on Windows and Linux except where both
versions are shown.

### 1. Install the tools

| Tool | Version | Needed for |
| ---- | ------- | ---------- |
| Git | any recent | getting the code |
| uv | 0.13 or newer | the API, the SDK, the bridge, the simulator (uv installs Python 3.11+ by itself) |
| Node.js | 24 LTS (22.22.2 or newer works) | the dashboard |
| pnpm | 12.23 | the dashboard |

**Windows** (PowerShell; the [Windows guide](docs/windows.md) has details,
including antivirus products that inspect HTTPS):

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
winget install --id OpenJS.NodeJS.LTS -e
# then, in a new PowerShell window:
npm install --global pnpm@12.23.0
```

**Linux** (bash; for Fedora, not tested here; on Debian or Ubuntu use `apt`
instead of `dnf`). Install uv with the installer from
[uv's documentation](https://docs.astral.sh/uv/getting-started/installation/),
and Node.js from your distribution if it offers version 22.22.2 or newer, else
from [nodejs.org](https://nodejs.org/):

```bash
sudo dnf install git nodejs npm
sudo npm install --global pnpm@12.23.0
git --version; uv --version; node --version; pnpm --version
```

### 2. Get DebugLens Edge

```shell
git clone https://github.com/student4-0-4/DebugLensEdge.git debuglens-edge
cd debuglens-edge
uv sync --all-packages
pnpm install
```

`uv sync --all-packages` creates `.venv` with the API, the SDK, the MQTT bridge,
the simulator, the optional PostgreSQL and Claude support, and the development
tools; `pnpm install` installs the dashboard's packages. If uv reports
`invalid peer certificate: UnknownIssuer`, an antivirus product or proxy
inspects HTTPS: set `UV_SYSTEM_CERTS=true` ([troubleshooting](docs/troubleshooting.md)).

### 3. First run: from nothing to an incident

Use three terminals in the repository folder. **Terminal 1** starts the API
with the example detection rules:

```powershell
# PowerShell (Windows)
$env:DEBUGLENS_API_RULES_DIR = 'examples/rules'
uv run debuglens-api
```

```bash
# bash (Linux, macOS)
export DEBUGLENS_API_RULES_DIR=examples/rules
uv run debuglens-api
```

The API listens on `http://127.0.0.1:8000`, on this machine only, and keeps its
data in the `data` folder. If port 8000 is taken, it says which command shows
the program that uses it.

**Terminal 2** creates the first administrator and prints the token once:
copy it.

```shell
uv run debuglens-api operators add alice --role admin
```

**Terminal 3** starts the dashboard; open <http://localhost:5173>, choose
**Sign in**, and paste the token:

```shell
pnpm dev
```

Back in **terminal 2**, let a simulated gateway tell its incident:

```powershell
# PowerShell (Windows)
$env:DEBUGLENS_TOKEN = uv run debuglens-api devices add gateway-01
uv run debuglens-simulator story
```

```bash
# bash (Linux, macOS)
export DEBUGLENS_TOKEN="$(uv run debuglens-api devices add gateway-01)"
uv run debuglens-simulator story
```

Within a few seconds the dashboard's **Incidents** page shows one incident with
three findings and three hypotheses. The [user guide](docs/user-guide.md)
continues from here: operators and roles, devices, sending your own events,
rules, capsules, AI analysis, the audit log, retention, and backups.

### 4. Optional parts

Everything below is optional; DebugLens Edge works without it. Settings are
environment variables (`$env:NAME = 'value'` in PowerShell, `export NAME=value`
in bash) or lines in a `.env` file in the repository folder; `.env.example`
documents every one.

| Part | What it adds | How to switch it on | Guide |
| ---- | ------------ | ------------------- | ----- |
| Detection rules of your own | Findings for your devices' events | Copy `examples/rules` to a folder, edit it, check it with `uv run debuglens-api rules check <folder>`, and set `DEBUGLENS_API_RULES_DIR` | [Rule format](docs/api/contracts.md#detection-rule-format-v1), [examples](examples/README.md) |
| Simulated devices | Readings, logs, logins, and problems from many devices | `uv run debuglens-simulator register --devices 3`, then `uv run debuglens-simulator run --devices 3` | [Simulator](apps/simulator/README.md) |
| Your own devices with the SDK | Events from Python code on the device | Register the device (`uv run debuglens-api devices add <device-id>`), then send with `debuglens.EventSender`; for another project, build the wheel (`uv build --package debuglens --out-dir dist/sdk`) | [SDK guide](packages/python-sdk/README.md) |
| MQTT devices | Events that devices publish to an MQTT broker | Run a broker (Mosquitto: the installer from [mosquitto.org](https://mosquitto.org/download/) on Windows, `sudo dnf install mosquitto` on Fedora; neither tested here), write the devices' tokens into a token file, and run `uv run debuglens-mqtt-bridge` with `DEBUGLENS_BRIDGE_TOKENS_FILE` | [MQTT bridge](apps/mqtt-bridge/README.md), [Mosquitto on Fedora](docs/troubleshooting.md#mosquitto-on-fedora) |
| OpenTelemetry logs | Log records from applications that use OpenTelemetry, without the SDK | On by default: point the application's OTLP/HTTP log exporter at `/api/v1/otlp/v1/logs` with a device token | [OpenTelemetry guide](docs/opentelemetry.md) |
| PostgreSQL | A PostgreSQL database instead of the SQLite file | Set `DEBUGLENS_API_POSTGRESQL_URL` and `DEBUGLENS_API_POSTGRESQL_PASSWORD` (support is installed by `uv sync --all-packages`) | [API guide](apps/api/README.md#using-postgresql) |
| AI analysis with Ollama (local) | A summary of an incident and a ranking of its hypotheses by a model on your machine | Install [Ollama](https://ollama.com), download a model yourself (`ollama pull llama3.2`, several gigabytes), and set `DEBUGLENS_API_AI_PROVIDER=ollama` and `DEBUGLENS_API_AI_MODEL=llama3.2` | [User guide](docs/user-guide.md#ai-analysis-optional) |
| AI analysis with Claude (remote) | The same analysis by Anthropic's Claude; the redacted brief leaves your installation | Only if your organization allows it: set `DEBUGLENS_API_AI_PROVIDER=anthropic` and `DEBUGLENS_API_AI_ANTHROPIC_API_KEY` | [User guide](docs/user-guide.md#ai-analysis-optional) |
| Retention | Deleting old events per kind | `DEBUGLENS_API_RETENTION_DAYS_TELEMETRY` (also `_LOG`, `_SECURITY`) | [User guide](docs/user-guide.md#retention-backups-and-upgrades) |
| Docker Compose | The API on PostgreSQL with the dashboard, optionally a broker and the bridge, in containers | `docker compose up --build --detach` after copying `.env.docker.example` to `.env`; CI builds and starts it on every push, without the `mqtt` profile's broker and bridge | [Docker guide](docs/docker.md) |
| A Linux server | The API and the bridge as systemd services, behind Caddy or nginx with TLS | See the guide (not tested here: written without a Linux machine) | [Deployment guide](docs/deployment.md) |

AI analysis is off unless you set a provider. Nothing is sent to a provider
until an operator has reviewed the exact request on the incident's page and
approved it, and the answer is advice that never changes anything.

### Before other machines connect

The API speaks plain HTTP and listens on `127.0.0.1` by default. Before
devices or browsers on other machines connect, put a reverse proxy that
terminates TLS in front of it ([deployment guide](docs/deployment.md#tls-with-a-reverse-proxy)),
and keep the device and operator tokens secret: each is shown once and stored
only as a hash. The [user guide's security checklist](docs/user-guide.md#security-checklist)
lists the rest.

## Current status

Implemented, with tests:

- Event contract v1.0 (stable) and the Python SDK: building, validating,
  redacting, and delivering events with buffering and retries, optionally kept
  in a file across restarts.
- The API: authenticated ingestion over HTTP with per-device rate limits,
  OpenTelemetry logs over OTLP/HTTP, SQLite or PostgreSQL storage, detection
  rules, statistical anomaly detection, correlation into incidents with
  hypotheses, Incident Capsules, optional AI analysis (Ollama or Claude),
  operators with three roles (viewer, responder, admin), an append-only audit
  log, retention, and the integration status.
- The MQTT bridge, the simulator, and the dashboard with every page above.
- On startup, the API checks that its port is free and warns about
  `DEBUGLENS_API_*` variables it does not know (usually misspellings).

Known limitations, among others: no built-in TLS; roles do not limit which
devices an operator sees; devices and operators are managed on the API host
only; OpenTelemetry traces, metrics, and OTLP/gRPC are not received; capsules
are not signed; data is not copied from SQLite to PostgreSQL. The
[user guide](docs/user-guide.md#known-limitations) lists them all.

## Documentation

| Guide | For |
| ----- | --- |
| [User guide](docs/user-guide.md) | Everyday use, from the first run to backups, in PowerShell and bash |
| [Windows guide](docs/windows.md) | Tools, antivirus products, ports, and folders on Windows |
| [Troubleshooting](docs/troubleshooting.md) | Common problems and their causes, including Mosquitto on Fedora |
| [Deployment guide](docs/deployment.md) | A Linux server with systemd and a TLS proxy |
| [Docker guide](docs/docker.md) | Containers with Docker Compose |
| [API guide](apps/api/README.md) and [contracts](docs/api/contracts.md) | Every endpoint, setting, and format |
| [Development guide](docs/development.md) | Running the checks and the tests |

## Development

Run the quality checks (one command per line, so they work in PowerShell and
bash alike):

```shell
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run --directory packages/python-sdk mypy
uv run --directory apps/api mypy
uv run --directory apps/mqtt-bridge mypy
uv run --directory apps/simulator mypy
uv run pytest
pnpm check               # Prettier, ESLint, TypeScript, Vitest, production build
pnpm test:e2e            # Playwright: the dashboard against the real API (installed Edge)
```

The PostgreSQL storage tests need a PostgreSQL server and are skipped without
one. The [development guide](docs/development.md) explains how to run them, and
covers every command and the technology stack (Python 3.11+, FastAPI,
Pydantic, SQLite or PostgreSQL; React 19, TypeScript 6, Vite 8, Tailwind 4).

## Roadmap

Phases 1 to 10 are done: the SDK and event model, ingestion, the MQTT bridge,
operator access, PostgreSQL, detection rules, correlation, Incident Capsules,
optional AI analysis, operator roles and the audit log, and the restart-safe
SDK buffer. Phase 11, release readiness, is in progress. Details and non-goals
are in [ROADMAP.md](ROADMAP.md).

## Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) and
the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues privately as
described in [SECURITY.md](SECURITY.md), never in public issues. For help, see
[SUPPORT.md](SUPPORT.md). Coding agents should start with
[AGENTS.md](AGENTS.md).

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
