# DebugLens Edge simulator (`debuglens-simulator`)

Simulated IoT devices that send telemetry, logs, and security events to a
[DebugLens Edge](../../README.md) API, for demonstrations, trying rules, and
load on a test installation. The devices use the
[Python SDK](../../packages/python-sdk/README.md) exactly as real devices do
(buffering, redaction, retries) and reach the API over HTTP only. Every event
carries the attribute `simulated = true`, so simulated data can always be told
apart from real data.

> Do not point the simulator at an installation whose data must stay real: its
> events are stored like any other device's.

## Scenarios

| Scenario         | What each device reports                                                       |
| ---------------- | ------------------------------------------------------------------------------ |
| `heartbeat`      | Its uptime, every interval (`device.heartbeat`).                               |
| `temperature`    | Temperature readings around its own level (`sensor.temperature`, `Cel`).        |
| `resources`      | CPU and memory use (`cpu.usage`, `memory.usage`, `%`); memory grows slowly until the application restarts (a notice). |
| `network`        | Wi-Fi signal strength (`wifi.rssi`, `dBm`). Now and then the signal fades and the connection drops: the device keeps its events while offline and sends them, late, when it reconnects. |
| `application`    | Application errors with exceptions, now and then a burst of twelve.           |
| `authentication` | Successful and failed logins, now and then six failed logins in a row (from a documentation address, 198.51.100.23). |
| `firmware`       | Firmware updates: a notice and a configuration event; later events carry the new `firmware.version`. |
| `anomalies`      | Abnormal readings: temperature spikes and CPU bursts.                          |

Each device has its own levels and its own random generator, seeded from the
run's seed and its id: the same seed tells every device the same story again.
With the example rules and detectors (`examples/rules`), these readings and
events produce findings, anomaly findings, and incidents over time.

## Running devices

The simulator is part of the development environment (`uv sync
--all-packages`). On the API host, register the devices; their tokens go into
`simulator-tokens.toml` (ignored by Git), never to the screen:

```shell
uv run debuglens-simulator register --devices 3
```

`register` adds devices that do not exist yet. When they do, for example
because the token file was deleted, it stops at the first one with the API's
message (`device 'sim-node-01' is already registered; use 'debuglens-api
devices rotate sim-node-01' to issue a new token`). Register other devices
with `--prefix`, or delete the old ones first with `uv run debuglens-api
devices delete sim-node-01 --yes` (which permanently deletes their events and
findings too). `devices rotate` issues a new token for one existing device; it
prints the token but does not write the token file.

Then, with the API running, start the devices; stop them with Ctrl+C, which
lets the current interval finish and delivers what is still buffered:

```shell
uv run debuglens-simulator run --devices 3
```

| Option                    | Meaning                                                              |
| ------------------------- | -------------------------------------------------------------------- |
| `--devices N`             | Number of devices, 1 to 1000 (default 3).                            |
| `--prefix NAME`           | Device ids are `NAME-01`, `NAME-02`, ... (default `sim-node`).       |
| `--interval SECONDS`      | Time between readings (default 5).                                   |
| `--duration SECONDS`      | Stop after this long.                                                |
| `--ticks N`               | Stop after this many intervals.                                      |
| `--scenarios LIST`        | Comma-separated scenarios, or `all` (default).                       |
| `--seed N`                | Seed of the devices (default 1).                                     |
| `--api-url URL`           | The API (default `DEBUGLENS_API_URL` or `http://127.0.0.1:8000`). Plain HTTP only to this machine; use HTTPS for another one. |
| `--tokens-file PATH`      | The devices' token file (default `simulator-tokens.toml`).           |
| `--dry-run`               | Print the events as JSON lines instead of sending them; needs no API and no tokens. |
| `--quiet`                 | Print only the summary.                                              |

The simulator prints one line per interval with the events it sent and what
the API accepted, and below it the warnings and errors of that interval. It
exits with `0` when every event was delivered, `1` when some were not
accepted or are still waiting, and `2` for invalid options or token files.

## Telling a story

`story` sends the events of one realistic incident, as one device: its cooling
fan stalls, its temperature climbs from 21 °C to 92 °C, and its application
then fails ten times, all in one trace, over the half hour that ends now:

```powershell
$env:DEBUGLENS_TOKEN = uv run debuglens-api devices add gateway-01
uv run debuglens-simulator story
```

```bash
export DEBUGLENS_TOKEN="$(uv run debuglens-api devices add gateway-01)"
uv run debuglens-simulator story
```

`gateway-01` is registered only once. To tell the story again, for example
in a new shell, issue it a new token instead: `devices add` refuses a device
that exists and names the command (`device 'gateway-01' is already registered;
use 'debuglens-api devices rotate gateway-01' to issue a new token`). The old
token stops working.

```powershell
$env:DEBUGLENS_TOKEN = uv run debuglens-api devices rotate gateway-01
```

```bash
export DEBUGLENS_TOKEN="$(uv run debuglens-api devices rotate gateway-01)"
```

With the example rules loaded (`DEBUGLENS_API_RULES_DIR=examples/rules`), the
API turns the story into one incident within a few seconds; open it on the
dashboard's Incidents page. `--device`, `--seed`, `--tokens-file`, and
`--dry-run` work as for `run`.

## Development

```shell
uv run pytest apps/simulator/tests
uv run --directory apps/simulator mypy
```
