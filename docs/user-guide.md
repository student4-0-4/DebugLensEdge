# User guide

This guide walks through DebugLens Edge from a first run to daily use: running
the API and the dashboard, managing operators and devices, sending events,
investigating incidents, sharing them as Incident Capsules, and keeping the
installation healthy. Commands run from the repository root. Where PowerShell
(Windows PowerShell 5.1 and PowerShell 7) and bash (Linux and macOS; zsh works
the same) differ, a PowerShell block is followed by its bash block; commands
that are the same in both shells are shown once.

Every PowerShell command in this guide was run against a real API on Windows
before the release, except where a section says otherwise (for example, the
AI providers and PostgreSQL, which need software that was not installed). The
bash blocks were run the same way in Git Bash on Windows, with curl, Python,
`sha256sum`, and `unzip`; they were not run on Linux or macOS.

**Contents**

1. [What DebugLens Edge does](#what-debuglens-edge-does)
2. [Install](#install)
3. [Quick start: from nothing to an incident](#quick-start-from-nothing-to-an-incident)
4. [Concepts](#concepts)
5. [Running the API](#running-the-api)
6. [Operators and roles](#operators-and-roles)
7. [Devices and their tokens](#devices-and-their-tokens)
8. [Sending events](#sending-events)
9. [Detection rules and anomaly detectors](#detection-rules-and-anomaly-detectors)
10. [Investigating in the dashboard](#investigating-in-the-dashboard)
11. [Using the API from PowerShell or bash](#using-the-api-from-powershell-or-bash)
12. [Incident Capsules](#incident-capsules)
13. [AI analysis (optional)](#ai-analysis-optional)
14. [The audit log](#the-audit-log)
15. [The Integrations page](#the-integrations-page)
16. [Retention, backups, and upgrades](#retention-backups-and-upgrades)
17. [Security checklist](#security-checklist)
18. [Known limitations](#known-limitations)

## What DebugLens Edge does

Devices (or the gateways and applications in front of them) send **events**:
telemetry readings, log records, and security events. The **API** validates and
stores them, **detection rules** and **anomaly detectors** turn matching events
into **findings**, and **correlation** groups findings into **incidents** with
root-cause **hypotheses** that cite their evidence. Operators investigate in
the **dashboard**, export an incident as an **Incident Capsule** to share it,
and may ask an AI model for a second opinion. Everything runs on your own
machines; nothing is sent anywhere unless you configure it.

DebugLens Edge only receives data. It never scans networks, probes devices,
sends commands to devices, or changes anything automatically.

## Install

You need Git, [uv](https://docs.astral.sh/uv/) 0.13 or later, Node.js 24 LTS
(22.22.2 or later also works), and pnpm 12.23. uv installs Python 3.11 or later
by itself. On Windows, the [Windows guide](windows.md) shows how to install
them.

```shell
git clone https://github.com/student4-0-4/DebugLensEdge.git debuglens-edge
cd debuglens-edge
uv sync --all-packages
pnpm install
```

`uv sync` installs the SDK, the API, the MQTT bridge, and the simulator into
`.venv`; `pnpm install` installs the dashboard's packages. (`git clone` was not
run while testing this guide.)

## Quick start: from nothing to an incident

This takes about ten minutes and uses three terminal windows (PowerShell on
Windows, bash or another shell on Linux and macOS), all in the repository
root. The simulator plays the devices, so no hardware is needed.

**Window 1: the API.** Start it with the example detection rules:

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

It listens on `http://127.0.0.1:8000`, on this machine only, and keeps its
database in the `data` directory. Leave it running; `Ctrl+C` stops it.

**Window 2: an operator.** Check that the API answers, then register an
administrator. The command prints the operator's token once: copy it.

```powershell
# PowerShell (Windows)
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/ready
uv run debuglens-api operators add alice --role admin
```

```bash
# bash (Linux, macOS)
curl -sS http://127.0.0.1:8000/api/v1/health/ready
uv run debuglens-api operators add alice --role admin
```

The first command answers `status: ready` (`"status":"ready"` in bash) when
the API and its database work. Keep the token in this window for the API calls
later in this guide:

```powershell
# PowerShell (Windows)
$env:DEBUGLENS_OPERATOR_TOKEN = '<the token printed above>'
```

```bash
# bash (Linux, macOS)
read -rs DEBUGLENS_OPERATOR_TOKEN && export DEBUGLENS_OPERATOR_TOKEN
```

In bash, `read -rs` waits for you to paste the token and press Enter; it shows
the token nowhere and keeps it out of the shell's history.

**Window 3: the dashboard.**

```shell
pnpm dev
```

Open <http://localhost:5173>, choose **Sign in**, and paste the token. The
dashboard keeps it in this browser tab only.

**Window 2 again: simulated devices.** Register three simulated devices and let
them send readings, logs, logins, and the occasional problem for a minute:

```shell
uv run debuglens-simulator register --devices 3
uv run debuglens-simulator run --devices 3 --duration 60
```

`register` writes the devices' tokens to `simulator-tokens.toml` (keep that
file private; Git ignores it). Then let one gateway tell a short incident: its
cooling fan stalls, it overheats, and its application starts failing.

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

The first line registers `gateway-01` and keeps its token in the variable
`DEBUGLENS_TOKEN` without showing it. If `gateway-01` is registered
already, from an earlier run, the command refuses and names
`devices rotate gateway-01`: run `uv run debuglens-api devices rotate
gateway-01` in its place to issue a new token. Within a few seconds the example
rules record three findings (overheating, a burst of errors, and an unusual
temperature), and correlation groups them into one incident with three
hypotheses. Open **Incidents** in the dashboard, then the incident: it explains
each hypothesis in words and lists the evidence it cites. **Export capsule**
saves the incident as a ZIP file; see [Incident Capsules](#incident-capsules)
for checking and sharing it.

When you are done, stop the dashboard and the API with `Ctrl+C`.

## Concepts

| Term | Meaning |
| ---- | ------- |
| Device | Something that sends events, registered on the API host with an id such as `gateway-01`. Each device has its own token (`dlt_...`). |
| Operator | A person who reads stored data, with a token of their own (`dlo_...`) and one role: viewer, responder, or admin. |
| Event | One telemetry reading, log record, or security event, in the versioned [event contract v1.0](api/contracts.md#event-contract-v10). The API stores each event once per `event_id`. |
| Detection rule | A declarative condition in a TOML file, such as "an error log, at least 10 times within 5 minutes on one device". Rules are data: they are never executed as code. |
| Anomaly detector | A rule-file table that compares a device's telemetry metric with that device's own recent readings (median and MAD, or EWMA) and reports readings that deviate, with their numbers. |
| Finding | What a rule or detector recorded, with the events that are its evidence. |
| Incident | Findings grouped by device and time, and across devices by shared trace ids or parent events. |
| Hypothesis | A possible root cause of an incident: a relation declared in the rule files, the order of events in a trace, or the order in time. Hypotheses cite their evidence and carry no confidence score; they are advice for people. |
| Incident Capsule | One incident as a ZIP file for sharing and offline review: JSON documents, the events as stored, a static report, and checksums. |
| Audit log | An append-only record of who registered, changed, or deleted devices and operators, who exported capsules or requested AI analyses, and which requests a role refused. |

## Running the API

`uv run debuglens-api` starts the API with its defaults: `127.0.0.1:8000`, a
SQLite database in `data\`, no detection rules, and no AI. Settings are
environment variables starting with `DEBUGLENS_API_`, or lines in a `.env` file
in the directory where the API starts. [`.env.example`](../.env.example)
documents every setting. The most common ones:

| Setting | Default | Purpose |
| ------- | ------- | ------- |
| `DEBUGLENS_API_RULES_DIR` | none | Directory of rule files; without it, no findings are recorded. |
| `DEBUGLENS_API_DATA_DIR` | `data` | Where the SQLite database lives. |
| `DEBUGLENS_API_HOST`, `DEBUGLENS_API_PORT` | `127.0.0.1`, `8000` | Where the API listens. |
| `DEBUGLENS_API_CORS_ALLOWED_ORIGINS` | the dashboard's dev server | Browser origins that may call the API. |
| `DEBUGLENS_API_POSTGRESQL_URL` | none | Use PostgreSQL instead of SQLite (see below). |
| `DEBUGLENS_API_RETENTION_DAYS_TELEMETRY` (also `_LOG`, `_SECURITY`) | none | Delete stored events after this many days, per kind. |
| `DEBUGLENS_API_AI_PROVIDER` | none | `ollama` or `anthropic` switches AI analysis on. |

For example, to keep the database elsewhere and listen on another port:

```powershell
# PowerShell (Windows)
$env:DEBUGLENS_API_DATA_DIR = "$HOME\debuglens-data"
$env:DEBUGLENS_API_PORT = '8100'
uv run debuglens-api
```

```bash
# bash (Linux, macOS)
export DEBUGLENS_API_DATA_DIR="$HOME/debuglens-data"
export DEBUGLENS_API_PORT=8100
uv run debuglens-api
```

Variables set with `$env:` (PowerShell) or `export` (bash) last until the
window closes. The
commands that manage devices and operators read the same settings: run them
with the same `DEBUGLENS_API_DATA_DIR` (or from the same directory) as the
server, or they work on another database.

**PostgreSQL.** Point the API at a database (not run while testing this guide;
the API's test suite covers it). `uv sync --all-packages` installs PostgreSQL
support in a repository checkout; an installation from the wheel needs
`debuglens-api[postgresql]`.

```powershell
# PowerShell (Windows)
$env:DEBUGLENS_API_POSTGRESQL_URL = 'postgresql://debuglens@db.example.internal/debuglens'
$env:DEBUGLENS_API_POSTGRESQL_PASSWORD = '<password>'
uv run debuglens-api
```

```bash
# bash (Linux, macOS)
export DEBUGLENS_API_POSTGRESQL_URL='postgresql://debuglens@db.example.internal/debuglens'
export DEBUGLENS_API_POSTGRESQL_PASSWORD='<password>'
uv run debuglens-api
```

The password never goes into the URL. For a server on another machine, the API
verifies its TLS certificate. Data in SQLite is not copied to PostgreSQL.

**The API has no built-in TLS.** It listens on this machine only by default.
To reach it from other machines, put a reverse proxy that terminates TLS in
front of it: the [deployment guide](deployment.md#tls-with-a-reverse-proxy)
shows Caddy and nginx on a Linux server, and the
[Docker guide](docker.md#tls-and-access-from-other-machines) the same for
containers.

## Operators and roles

| Role | May |
| ---- | --- |
| `viewer` | Read devices, events, rules, findings, incidents, AI analyses, and the integration status. |
| `responder` | Also export Incident Capsules and request AI analyses. |
| `admin` | Also read the audit log. |

Every role reads all stored data. Operators are managed on the API host only:

```shell
uv run debuglens-api operators add bob                   # a viewer
uv run debuglens-api operators set-role bob responder
uv run debuglens-api operators list
uv run debuglens-api operators rotate bob                # prints a new token; the old one stops working
uv run debuglens-api operators revoke bob                # the token stops working at once
```

Tokens are shown once and stored only as hashes: a lost token cannot be
recovered, only rotated. The dashboard keeps a token in the browser tab's
session storage, so closing the tab signs the operator out. When a token is
rotated or revoked, the dashboard signs the operator out at its next request.

## Devices and their tokens

```shell
uv run debuglens-api devices add greenhouse-node-07      # prints the device's token once
uv run debuglens-api devices list
uv run debuglens-api devices rotate greenhouse-node-07   # a new token; the old one stops working
uv run debuglens-api devices revoke greenhouse-node-07   # stops accepting its events; keeps them
uv run debuglens-api devices delete greenhouse-node-07   # says what would be deleted
uv run debuglens-api devices delete greenhouse-node-07 --yes
```

`delete --yes` permanently deletes the device and every event, finding, and
incident of it; without `--yes` it only says what it would delete. Device ids
have 1 to 128 characters: letters, digits, `.`, `_`, `:`, `@`, `/`, and `-`,
starting with a letter or digit, and never a person's name. A device token only
sends events of its own device; it cannot read anything.

## Sending events

**With the Python SDK.** The SDK validates, redacts (secrets and e-mail
addresses), buffers, and delivers events with retries. The example sends a few
events from one device:

```powershell
# PowerShell (Windows)
$env:DEBUGLENS_DEVICE_ID = 'greenhouse-node-07'
$env:DEBUGLENS_TOKEN = uv run debuglens-api devices add greenhouse-node-07
uv run python examples/sdk/send_events.py
```

```bash
# bash (Linux, macOS)
export DEBUGLENS_DEVICE_ID=greenhouse-node-07
export DEBUGLENS_TOKEN="$(uv run debuglens-api devices add greenhouse-node-07)"
uv run python examples/sdk/send_events.py
```

With `DEBUGLENS_BUFFER_FILE` set to a file name, for example `buffer.sqlite3`,
undelivered events wait in that file across restarts. The [SDK guide](../packages/python-sdk/README.md)
covers the API in detail.

**Over HTTP, without the SDK.** Any HTTP client can send a batch of 1 to 100
events to `POST /api/v1/events`. Every event needs a UUID as `event_id`
(retries reuse it, so the API stores each event once) and a timestamp with a
UTC offset:

```powershell
# PowerShell (Windows)
$deviceToken = uv run debuglens-api devices add lab-sensor-01
$event = @{
    schema_version = '1.0'
    event_id = [guid]::NewGuid().ToString()
    kind = 'telemetry'
    name = 'sensor.temperature'
    occurred_at = [DateTime]::UtcNow.ToString('o')
    severity = 'info'
    source = @{ device_id = 'lab-sensor-01' }
    payload = @{ metric = 'temperature'; value = 21.5; unit = 'Cel' }
}
$body = @{ events = @($event) } | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/v1/events' `
    -ContentType 'application/json' -Headers @{ Authorization = "Bearer $deviceToken" } -Body $body
```

```bash
# bash (Linux, macOS)
device_token="$(uv run debuglens-api devices add lab-sensor-01)"
event_id="$(uv run python -c 'import uuid; print(uuid.uuid4())')"
occurred_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
curl -sS -X POST http://127.0.0.1:8000/api/v1/events \
  -H 'Content-Type: application/json' -H "Authorization: Bearer $device_token" \
  --data @- <<EOF
{"events": [{"schema_version": "1.0", "event_id": "$event_id", "kind": "telemetry",
  "name": "sensor.temperature", "occurred_at": "$occurred_at", "severity": "info",
  "source": {"device_id": "lab-sensor-01"},
  "payload": {"metric": "temperature", "value": 21.5, "unit": "Cel"}}]}
EOF
```

The answer lists each event with `stored`, `duplicate`, `rejected` (with the
reasons), or `conflict`. The [API contract](api/contracts.md#post-apiv1events)
describes the batch format, limits, and errors; `POST /api/v1/events/validate`
checks one event without storing it.

**Through MQTT.** Devices that publish to an MQTT broker reach the API through
the MQTT bridge, which forwards v1 events with each device's token. See the
[MQTT bridge guide](../apps/mqtt-bridge/README.md) (not run while testing this
guide: it needs an MQTT broker).

**With OpenTelemetry.** Applications that already log through OpenTelemetry
export their logs to `POST /api/v1/otlp/v1/logs` with a device token; see the
[OpenTelemetry guide](opentelemetry.md).

**With the simulator.** `uv run debuglens-simulator --help` lists the commands;
the [simulator guide](../apps/simulator/README.md) describes the scenarios. Its
events carry the attribute `simulated = true`.

## Detection rules and anomaly detectors

Rules live in TOML files in the directory named by `DEBUGLENS_API_RULES_DIR`.
[`examples/rules`](../examples/rules) holds examples for authentication,
device health, security events, hypotheses, and anomalies. Check rule files
before starting the API with them:

```shell
uv run debuglens-api rules check examples/rules
```

It lists every rule, hypothesis relation, and anomaly detector, or names each
problem with its file and key. The API refuses to start with invalid rule
files, and reads them only at startup: restart it after changing a file. Rules
apply to events stored after they were loaded. The
[rule format](api/contracts.md#detection-rule-format-v1) is specified in the
API contract.

## Investigating in the dashboard

| Page | What it shows |
| ---- | ------------- |
| Overview | The API connection and what this release provides. |
| Devices | Registered devices, their status, event counts, and last receipt. |
| Events | Stored events, newest first, filtered by device, kind, and minimum severity. |
| Findings | What the rules and detectors recorded, with each finding's evidence on request. Anomaly findings show the numbers behind each reading. |
| Incidents | Incidents, newest first; an incident's page explains its hypotheses, lists its findings and the events of its traces, exports it as a capsule, and requests AI analyses. |
| Rules | The loaded rules, relations, and detectors, in words. |
| Integrations | How data reaches this installation, and whether it does (below). |
| Audit log | For admins: the audit log, with filters. |
| Settings | The dashboard's version and the API it talks to. |

Empty lists say what they do and do not mean: no incidents does not mean that
the devices are healthy, only that the loaded rules found nothing in the events
that devices sent. An empty Incidents page also says when the API runs without
detection rules (or with none enabled), and how the simulator's story produces
an example incident. The dashboard never shows sample data.

## Using the API from PowerShell or bash

Every dashboard page reads the [HTTP API](api/contracts.md), which operators
can call themselves with their token:

```powershell
# PowerShell (Windows)
$headers = @{ Authorization = "Bearer $env:DEBUGLENS_OPERATOR_TOKEN" }
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/devices' -Headers $headers |
    Select-Object -ExpandProperty devices | Format-Table device_id, status, event_count
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/events?kind=log&min_severity=warning' -Headers $headers |
    Select-Object -ExpandProperty events | Format-Table occurred_at, name, severity
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/incidents' -Headers $headers |
    Select-Object -ExpandProperty incidents | Format-Table incident_id, severity, finding_count, hypothesis_count
```

```bash
# bash (Linux, macOS)
auth="Authorization: Bearer $DEBUGLENS_OPERATOR_TOKEN"
curl -sS -H "$auth" http://127.0.0.1:8000/api/v1/devices | python3 -m json.tool
curl -sS -H "$auth" 'http://127.0.0.1:8000/api/v1/events?kind=log&min_severity=warning' |
  python3 -m json.tool
curl -sS -H "$auth" http://127.0.0.1:8000/api/v1/incidents | python3 -m json.tool
```

Lists come in pages: when an answer has a `next_cursor`, pass it as
`?cursor=...` to get the next page.

## Incident Capsules

A responder or admin exports an incident from its page in the dashboard
(**Export capsule**) or over the API:

```powershell
# PowerShell (Windows)
$incident = (Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/incidents' -Headers $headers).incidents[0].incident_id
Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8000/api/v1/incidents/$incident/capsule" `
    -Headers $headers -OutFile "debuglens-capsule-$incident.zip"
```

```bash
# bash (Linux, macOS)
incident="$(curl -sS -H "$auth" http://127.0.0.1:8000/api/v1/incidents |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["incidents"][0]["incident_id"])')"
curl -fsS -H "$auth" -o "debuglens-capsule-$incident.zip" \
  "http://127.0.0.1:8000/api/v1/incidents/$incident/capsule"
```

**A capsule contains the incident's event content as stored. Share it only
with people who may see that content.** Every export is recorded in the audit
log. Whoever receives a capsule can check that it is intact before opening it:

```shell
uv run debuglens-api capsule verify "debuglens-capsule-$incident.zip"
```

The check reads the ZIP without extracting it and opens none of its files; it
exits with 1 if any file differs from its checksum. Capsules are not signed:
matching checksums show that the files were not changed after the export (or
were changed together with their checksums), not who exported them.

To read a capsule, extract it and open `report.html` in a browser; it works
offline and contains no scripts. Without DebugLens installed, PowerShell or
bash can compare the files with `SHA256SUMS` after extracting:

```powershell
# PowerShell (Windows)
Expand-Archive "debuglens-capsule-$incident.zip" -DestinationPath capsule
Get-ChildItem capsule\*\* -Exclude SHA256SUMS | Get-FileHash -Algorithm SHA256 |
    Format-Table @{ Label = 'SHA256'; Expression = { $_.Hash.ToLower() } }, @{ Label = 'File'; Expression = { Split-Path $_.Path -Leaf } }
Get-Content capsule\*\SHA256SUMS
```

```bash
# bash (Linux, macOS)
unzip -q "debuglens-capsule-$incident.zip" -d capsule
(cd capsule/*/ && sha256sum -c SHA256SUMS)
```

In PowerShell, the two lists must name the same digests; `sha256sum -c` checks
them itself and says `OK` for each file (on macOS, use `shasum -a 256 -c`).

## AI analysis (optional)

AI analysis is off unless you switch it on. When it is on, a responder can ask
a model to summarize an incident and rank its hypotheses. Nothing is sent until
the responder has reviewed the exact request on the incident's page and
approved it; the request is a minimized, redacted brief, not the raw events.
Answers are advice: they never change hypotheses or trigger anything, and every
statement must cite evidence from the brief.

**A local model with Ollama.** Install [Ollama](https://ollama.com), download a
model yourself (for example `ollama pull llama3.2`, several gigabytes), and
start the API with the settings below. (While testing this guide, the API
started with them and the Integrations page showed AI analysis as
_Configured_; no analysis ran, because Ollama was not installed.)

```powershell
# PowerShell (Windows)
$env:DEBUGLENS_API_AI_PROVIDER = 'ollama'
$env:DEBUGLENS_API_AI_MODEL = 'llama3.2'
uv run debuglens-api
```

```bash
# bash (Linux, macOS)
export DEBUGLENS_API_AI_PROVIDER=ollama
export DEBUGLENS_API_AI_MODEL=llama3.2
uv run debuglens-api
```

**Claude, a remote service** (not run while testing this guide). Only if your
organization allows sending the redacted brief to Anthropic: give the API your
own key. `uv sync --all-packages` installs Anthropic's SDK in a repository
checkout; an installation from the wheel needs `debuglens-api[anthropic]`.

```powershell
# PowerShell (Windows)
$env:DEBUGLENS_API_AI_PROVIDER = 'anthropic'
$env:DEBUGLENS_API_AI_ANTHROPIC_API_KEY = '<your Anthropic API key>'
uv run debuglens-api
```

```bash
# bash (Linux, macOS)
export DEBUGLENS_API_AI_PROVIDER=anthropic
export DEBUGLENS_API_AI_ANTHROPIC_API_KEY='<your Anthropic API key>'
uv run debuglens-api
```

The [AI analysis section](../apps/api/README.md#ai-analysis-optional) of the
API guide lists every setting and what is sent.

## The audit log

```powershell
# PowerShell (Windows)
uv run debuglens-api audit list
uv run debuglens-api audit list --outcome denied
uv run debuglens-api audit list --json | Out-File -Encoding utf8 audit-copy.jsonl
```

```bash
# bash (Linux, macOS)
uv run debuglens-api audit list
uv run debuglens-api audit list --outcome denied
uv run debuglens-api audit list --json > audit-copy.jsonl
```

Admins also read it on the dashboard's **Audit log** page. Entries are only
added, never changed. They never hold tokens, event content, or AI answers.
Keep a copy away from the API host (`--json`), because whoever can write the
database can change it.

## The Integrations page

The **Integrations** page (and `GET /api/v1/integrations`) shows how data
reaches this installation, and whether it does:

```powershell
# PowerShell (Windows)
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/integrations' -Headers $headers |
    Select-Object -ExpandProperty integrations | Format-Table integration, state
```

```bash
# bash (Linux, macOS)
curl -sS -H "$auth" http://127.0.0.1:8000/api/v1/integrations | python3 -m json.tool
```

| State | Meaning |
| ----- | ------- |
| Connected | A check succeeded just now, or traffic arrived within the last 15 minutes. |
| Disconnected | A check failed, or traffic arrived earlier but not within the last 15 minutes. |
| Configured | Set up (for example, devices are registered), but nothing has shown yet that it works. |
| Not configured | Not set up, as far as the API can tell. |
| Disabled | Switched off in the API's settings. |
| Unsupported | Not available in this version (OpenTelemetry traces and metrics). |

A state never rests on configuration alone. Traffic is counted by the running
API process since it started, so a restart starts the counts again. Every
state but Connected comes with a next step: what to start or check, which
channels are optional, or, for Unsupported, that no setting changes it.

## Retention, backups, and upgrades

**Retention.** Stored events are kept until you delete them, unless a retention
period is set per event kind, for example 30 days for telemetry:

```powershell
# PowerShell (Windows)
$env:DEBUGLENS_API_RETENTION_DAYS_TELEMETRY = '30'
uv run debuglens-api
```

```bash
# bash (Linux, macOS)
export DEBUGLENS_API_RETENTION_DAYS_TELEMETRY=30
uv run debuglens-api
```

The API deletes expired events at startup and every hour, and records each run
that deleted something in the audit log.

**Backups of SQLite.** Stop the API, then copy the whole data directory (the
database and its `-wal` and `-shm` files belong together):

```powershell
# PowerShell (Windows)
Copy-Item -Recurse data "data-backup-$(Get-Date -Format yyyyMMdd)"
```

```bash
# bash (Linux, macOS)
cp -a data "data-backup-$(date +%Y%m%d)"
```

For PostgreSQL, use the database's own tools; the
[Docker guide](docker.md#backups-and-upgrades) shows `pg_dump`.

**Upgrades.** Stop the API, update the code, and install again (`git pull` was
not run while testing this guide, because the test checkout has no remote):

```shell
git pull
uv sync --all-packages
pnpm install
```

A newer API upgrades the database when it starts; an older API refuses a
database written by a newer one instead of changing it. Read the
[changelog](../CHANGELOG.md) before upgrading.

## Security checklist

- Keep the API on `127.0.0.1`, or behind a reverse proxy with TLS. Never expose
  it to untrusted networks: every role reads all stored data.
- Treat device and operator tokens like passwords. Rotate a token that may have
  leaked, and revoke devices and operators that no longer need access.
- Give operators the least role they need: viewers cannot export data.
- Share Incident Capsules only with people who may see their content, and check
  received capsules with `capsule verify`.
- Switch AI analysis on only with your organization's consent, and review each
  request before approving it.
- Restrict access to the data directory and keep audit log copies elsewhere.

The [security baseline](security/baseline.md) describes every control and gap,
and [SECURITY.md](../SECURITY.md) how to report a vulnerability.

## Known limitations

- The API has no built-in TLS, and operator roles do not limit which devices an
  operator reads.
- Devices and operators are managed on the API host only, not over HTTP; rule
  files change on the API host and apply after a restart.
- OpenTelemetry: logs over OTLP/HTTP only (no traces, metrics, or OTLP/gRPC).
- Incident Capsules are not signed; the audit log is append-only but not
  protected against the host's administrators.
- Data in SQLite is not copied to PostgreSQL.
- AI analysis supports Ollama and Anthropic's Claude only, and is advisory.
- The Integrations page counts traffic per API process, in memory.
- The container images and Compose file were not run on the machine where this
  release was prepared; CI builds and starts them.

The [troubleshooting guide](troubleshooting.md) covers common problems.
