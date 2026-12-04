# Troubleshooting

Problems that come up when installing, running, and using DebugLens Edge, with
their usual causes. Commands run from the repository root; where PowerShell
(Windows) and bash (Linux, macOS) differ, both are shown. If a problem is not listed here, the API's log (the window where
`uv run debuglens-api` runs) usually names the cause; it never contains
tokens or event content, so it can be shared when asking for help
([SUPPORT.md](../SUPPORT.md)).

## Installing and building

**`invalid peer certificate: UnknownIssuer` from uv.** A proxy or antivirus
product is intercepting HTTPS with its own root certificate. Let uv use the
operating system's trust store: set `UV_SYSTEM_CERTS=true` (or pass
`--system-certs`). Node.js needs `NODE_EXTRA_CA_CERTS` pointing at the same
root certificate.

**pnpm refuses to install a version.** pnpm is configured to reject versions
published very recently (`minimumReleaseAgeStrict`). Request a version range
that allows an older release, or wait. Exceptions must be added deliberately to
`pnpm-workspace.yaml` and reviewed.

**PowerShell blocks `pnpm` (`running scripts is disabled on this system`).**
Allow signed scripts for your user once with
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or call `pnpm.cmd`.

**`Port 5173 is already in use`.** The dev server refuses to move to another
port, because the API's CORS allowlist only knows port 5173. Stop the other
process, or run the dashboard on another port and add that origin to
`DEBUGLENS_API_CORS_ALLOWED_ORIGINS`.

**Which port is in use, and by what?**

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen | Select-Object LocalAddress, LocalPort, OwningProcess
Get-Process -Id (Get-NetTCPConnection -LocalPort 8000 -State Listen).OwningProcess
```

```bash
ss -ltnp | grep ':8000 '                  # Linux; sudo shows other users' programs
lsof -nP -iTCP:8000 -sTCP:LISTEN          # macOS (and Linux with lsof)
```

The bash commands are not tested here: this guide was checked on Windows,
which has neither `ss` nor `lsof`.

## Starting the API

**`Invalid DebugLens API configuration` at startup.** The message names each
invalid `DEBUGLENS_API_*` variable; `.env.example` documents the accepted
values.

**`error: the API cannot start: port 8000 on 127.0.0.1 is already in use`.**
Another program listens on the port, often an API started earlier in another
terminal or a container. The message names the command that finds it:
`ss -ltnp 'sport = :8000'` on Linux, `lsof -nP -iTCP:8000 -sTCP:LISTEN` on
macOS, `Get-NetTCPConnection -LocalPort 8000 -State Listen` on Windows. Stop
that program, or start the API on another port with `--port 8001` or
`DEBUGLENS_API_PORT=8001` (the dashboard's dev server then needs
`VITE_DEBUGLENS_API_BASE_URL=http://127.0.0.1:8001`). The command exits with
code 1 before the server starts. `Windows refuses port ...` means that Windows
reserved the port (`netsh interface ipv4 show excludedportrange protocol=tcp`
lists the reserved ranges) or that another program uses it exclusively;
`permission denied for port ...` on Linux and macOS means a port below 1024.

**`unknown DEBUGLENS_API_* variables are ignored; check their spelling`.** A
variable in the environment or in `.env` has the API's prefix but is not one
of its settings, so the API ignores it and keeps that setting's default. The
warning names the variables (never their values): compare them with
`.env.example`. For example, `DEBUGLENS_API_RULES_IR` instead of
`DEBUGLENS_API_RULES_DIR` leaves the detection rules unloaded. The management
commands (`devices`, `operators`, `audit`, `rules`) print the same warning.
`DEBUGLENS_API_URL` belongs to the simulator and the examples and is not
reported.

**`detection rules not configured; no rules are evaluated`.** Not an error:
without `DEBUGLENS_API_RULES_DIR`, the API stores events but records no
findings or incidents. Set it to a directory of rule files, for example
`examples/rules`, and restart the API.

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

## Sending events

**Events are answered with `401`.** The token is wrong, was rotated, or the
device was revoked: `uv run debuglens-api devices list` shows the device's
status, and `devices rotate <device-id>` issues a new token. The device
commands and the server must use the same data directory, so run both from the
repository root (or set the same `DEBUGLENS_API_DATA_DIR`).

**Events are answered with `413`, `415`, `422`, or `429`.** `413`: the body is
larger than 1 MiB; send smaller batches (the SDK limits its batches by count and
bytes). `415`: the `Content-Type` is not `application/json`. `422`: the body is
not a batch of 1 to 100 events; `errors` names each problem. `429`: the device
sent more than its rate limit (`DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE`);
wait for the seconds in `Retry-After`, as the SDK does. An event that is larger
than 64 KiB or otherwise invalid is `rejected` inside a `200` answer, with the
reasons; `POST /api/v1/events/validate` checks one event without storing it.

**An event is answered with `conflict`.** Another event with the same
`event_id` but different content is already stored. Event ids must be unique
per event and reused only when the same event is sent again.

## Mosquitto on Fedora

The [MQTT bridge](../apps/mqtt-bridge/README.md) needs a broker. These notes
are for Mosquitto from Fedora's packages (`sudo dnf install mosquitto`) run by
systemd. **Not tested here:** they were written on Windows, without Fedora or
Mosquitto; check each step on your machine.

**`sudo systemctl start mosquitto` fails** (`Job for mosquitto.service failed
because the control process exited with error code`). systemd keeps the
broker's own message in the journal:

```bash
sudo journalctl -xeu mosquitto
```

The usual causes: an error in `/etc/mosquitto/mosquitto.conf` (the message
names the line); a password, ACL, or certificate file that the `mosquitto`
user cannot read, or that SELinux refuses because it was moved in from another
directory (`sudo restorecon -Rv /etc/mosquitto` restores the labels); or a
port in use.

**Port 1883 is in use** (`Address already in use` in the journal). Another
broker listens on it, often a container (the Compose file's `mqtt` profile
publishes port 1883 on the loopback interface) or a Mosquitto started by hand:

```bash
sudo ss -ltnp 'sport = :1883'
```

Stop the other broker, or give this one another port (`listener 1884` in its
configuration) and point the bridge at it with `DEBUGLENS_BRIDGE_MQTT_PORT=1884`.

**A minimal configuration for local tests.** Mosquitto 2 refuses clients
without a user name as soon as a listener is configured. On a development
machine, a listener on the loopback interface may accept anonymous clients.
**For local tests only:** never use this on a broker that other machines can
reach. A real broker needs a user for each device and for the bridge, an ACL,
and TLS: see the bridge's
[security requirements](../apps/mqtt-bridge/README.md#security-requirements)
and `deploy/mosquitto/`.

```conf
# mosquitto-dev.conf: for local tests only
listener 1883 127.0.0.1
allow_anonymous true
```

Run it in a terminal of its own, without systemd (`Ctrl+C` stops it):

```bash
mosquitto -c mosquitto-dev.conf -v
```

For the service instead, put the same two lines into
`/etc/mosquitto/mosquitto.conf` (keep a copy of the original) and run
`sudo systemctl restart mosquitto`. The bridge then needs no broker settings:
its defaults are `127.0.0.1`, port 1883, and no TLS for a broker on this
machine. `mosquitto_sub -h 127.0.0.1 -t 'debuglens/v1/#' -v` shows what devices
publish.

## Findings and incidents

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

## The dashboard

**The dashboard shows _Disconnected_ while the API is running.** Check the
browser console for a CORS error. The dashboard's origin (shown in the
Overview panel) must be listed in `DEBUGLENS_API_CORS_ALLOWED_ORIGINS`, and
`DEBUGLENS_API_ENVIRONMENT` must be `development` for the default allowlist to
apply.

**The dashboard signs out or refuses the token.** Operator tokens start with
`dlo_` (device tokens do not work there). `uv run debuglens-api operators list`
shows whether the operator was revoked; `operators rotate <name>` issues a new
token.

**The dashboard has no "Export capsule" button, or says a role does not permit
something.** The operator's role does not permit it: `operators list` shows the
role, and `operators set-role <name> responder` (or `admin`) changes it. Sign
in again afterwards: the dashboard reads the role at sign-in. Refused requests
are in `uv run debuglens-api audit list --outcome denied`.

## The Integrations page

**HTTP ingestion or the SDK shows _Configured_ although devices send events.**
Traffic is counted by the running API process since it started: after a
restart, an integration stays _Configured_ until the next batch arrives. With
several API processes, each one counts only its own traffic.

**The MQTT bridge shows _Not configured_ although it runs.** The API sees the
bridge only through the events it forwards (they name the bridge in their
`User-Agent`): a bridge with nothing to forward looks the same as no bridge.
The bridge's own log says whether it is connected to the broker.

**AI analysis shows _Disconnected_.** The latest analysis that finished did not
get an answer from the provider; the summary on the page gives the reason. The
API never contacts the provider to fill this page, so the state changes only
when the next analysis finishes.

## Incident Capsules

**`capsule verify` says that a file does not match its digest.** The file was
changed or damaged after the export: ask for the capsule again, through a
channel you trust. Do not open the changed capsule's `report.html` in a browser
that holds sessions you care about.

**`capsule verify` refuses the ZIP file** (`not a readable ZIP file`, `holds an
entry that is not part of a capsule`, `the capsule misses ...`, `is larger
than ...`). The file is not a capsule as DebugLens exports it, or it was
repacked: for example, extracting a capsule and zipping it again adds or
renames entries. Check the original download.

**The export fails with `503`.** The audit entry of the export could not be
written, so the capsule was not handed out; check the database (the API's log
names the error).

## AI analysis

**The API does not start: `The ... provider is not installed` or a setting is
invalid.** `ollama` needs `DEBUGLENS_API_AI_MODEL`; `anthropic` needs
`DEBUGLENS_API_AI_ANTHROPIC_API_KEY` and the optional `anthropic` extra
(`uv sync --all-packages` installs it in a repository checkout). A provider URL
on another machine must use HTTPS unless `DEBUGLENS_API_AI_ALLOW_INSECURE=true`.

**An analysis fails with `could not be reached`.** The provider's server is not
running or not reachable from the API host: start Ollama (`ollama serve`), or
check the URL and the network. **`does not offer the model`**: pull the model
(`ollama pull <model>`) or name one the provider offers. **`rejected the API
key`** or **`rate limit`**: check the key and the account at the provider.

**The request is refused because the incident changed.** The incident changed
after the request was reviewed (new findings or hypotheses). Review the new
request and approve that one: only the exact reviewed request is sent.

## The simulator

**`register` refuses: `the token file simulator-tokens.toml already exists`.**
The devices are probably registered already: run `debuglens-simulator run` with
the existing file, or choose another file with `--tokens-file`. Delete the file
only if you also delete or rotate its devices.

**`device 'gateway-01' is already registered; use 'debuglens-api devices
rotate gateway-01' to issue a new token`.** `devices add` registers a device
once; the story's device usually exists from an earlier run. Issue a new token
with `uv run debuglens-api devices rotate gateway-01` (the old one stops
working). `register` stops with the same message when its devices exist:
register others with `--prefix`, or delete the old ones with
`devices delete <device-id> --yes`, which also deletes their events.

**`story` asks for `DEBUGLENS_TOKEN`.** The story is told by `gateway-01`:
register it with `uv run debuglens-api devices add gateway-01` and put its
token in `DEBUGLENS_TOKEN`: `$env:DEBUGLENS_TOKEN = uv run debuglens-api
devices add gateway-01` in PowerShell, `export DEBUGLENS_TOKEN="$(uv run
debuglens-api devices add gateway-01)"` in bash (or pass `--tokens-file`).

**No incident appears after the story.** The API needs the example rules:
start it with `DEBUGLENS_API_RULES_DIR=examples/rules`. Its log at startup
says `detection rules loaded` with the number of rules, or `detection rules
not configured`; a warning about unknown `DEBUGLENS_API_*` variables points
at a misspelled name.

## End-to-end tests

**`browserType.launch: Executable doesn't exist`.** The tests use the installed
Microsoft Edge unless `DEBUGLENS_E2E_BROWSER=chromium`. Without Edge, install
Playwright's Chromium once
(`pnpm --filter @debuglens/dashboard exec playwright install chromium`) and set
`DEBUGLENS_E2E_BROWSER=chromium` (`$env:DEBUGLENS_E2E_BROWSER = 'chromium'` in
PowerShell, `export DEBUGLENS_E2E_BROWSER=chromium` in bash).

**A server of the tests does not start, or a port is in use.** The tests start
their own API on port 8787 and dashboard on 5187, and never reuse running
servers. Stop what uses the port, or set `DEBUGLENS_E2E_API_PORT` and
`DEBUGLENS_E2E_DASHBOARD_PORT`. `uv sync --all-packages` must have run, because
the API starts with `uv run --no-sync`.

## Docker

**`docker compose` says `set POSTGRES_PASSWORD in .env`.** Copy
`.env.docker.example` to `.env` and set a password; the
[Docker guide](docker.md) explains every setting.

**The dashboard container answers, but its pages say the API is unreachable.**
The dashboard forwards `/api/` to the `api` service; `docker compose ps` shows
whether the API is healthy, and `docker compose logs api` why not.
