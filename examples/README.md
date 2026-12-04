# Examples

Examples only use functionality that exists today: the SDK builds, validates,
serializes, parses, redacts, and sends events; the API validates single events,
stores batches from registered devices, directly or through the MQTT bridge,
accepts OpenTelemetry log records over OTLP/HTTP, turns them into findings with detection rules, groups related findings into
incidents with hypotheses, and, when configured, has a local model analyze an
incident (see the [roadmap](../ROADMAP.md) for what is planned).

| Path                                                     | What it shows                                                                  |
| -------------------------------------------------------- | ------------------------------------------------------------------------------ |
| [`sdk/create_events.py`](sdk/create_events.py)           | Building telemetry, log, and security events; redaction; parsing untrusted JSON. |
| [`sdk/send_events.py`](sdk/send_events.py)               | Sending events to a running API with `EventSender` (needs a registered device). |
| [`sdk/send_login_failures.py`](sdk/send_login_failures.py) | Sending failed logins as security events, to try the detection rules.        |
| [`sdk/send_overheating_incident.py`](sdk/send_overheating_incident.py) | Sending a stalled fan, overheating, and application errors in one trace, to try correlation. |
| [`otel/send_logs.py`](otel/send_logs.py)                 | Sending log records with the official OpenTelemetry SDK and OTLP/HTTP exporter (ADR-018). |
| [`otel/export-logs-request.json`](otel/export-logs-request.json) | A sample OTLP/JSON log export request, to send without any OpenTelemetry library. |
| [`rules/`](rules/)                                       | Example detection rules (rule format v1): authentication, security, device health, hypothesis rules, and anomaly detectors for temperature and CPU load. |
| [`mqtt/publish_events.py`](mqtt/publish_events.py)       | Publishing events as a device to an MQTT broker, for the MQTT bridge.          |
| [`sdk/check_installation.py`](sdk/check_installation.py) | Verifies that the `debuglens` SDK is installed and importable.                 |
| [`events/v1/`](events/v1/)                               | Sample events for each kind (telemetry, log, security) in contract v1.0.       |

The sample events are checked against
[`schemas/event-v1.schema.json`](../schemas/event-v1.schema.json) and parsed
with the SDK by the contract tests in [`tests/`](../tests/), so they cannot
drift from the contract. The example rules are checked the same way against
[`schemas/rules-v1.schema.json`](../schemas/rules-v1.schema.json) and the
API's rule loader.

Run the offline SDK examples from the repository root:

```bash
uv run python examples/sdk/create_events.py
uv run python examples/sdk/check_installation.py
```

## Sending events to a running API

Start the API (`uv run debuglens-api`), then register the example's device in
another terminal and run the example with the printed token:

```bash
export DEBUGLENS_TOKEN="$(uv run debuglens-api devices add greenhouse-node-07)"
uv run python examples/sdk/send_events.py
```

```powershell
$env:DEBUGLENS_TOKEN = uv run debuglens-api devices add greenhouse-node-07
uv run python examples/sdk/send_events.py
```

If the device is already registered, `devices add` refuses and prints no
token; use `devices rotate greenhouse-node-07` to issue a new one.

To see events survive a restart, set `DEBUGLENS_BUFFER_FILE` to a file path:
the example then keeps undelivered events in that file. Run it once while the
API is stopped (it reports that it kept the events), start the API, and run it
again: it sends the waiting events first, then its new ones.
`uv run debuglens-api devices list` then shows the stored event count. To send
a sample event without the SDK, see the `curl` and PowerShell requests in the
[API contract](../docs/api/contracts.md#post-apiv1events).

## Trying the detection rules

Check the example rules and start the API with them:

```bash
uv run debuglens-api rules check examples/rules
DEBUGLENS_API_RULES_DIR=examples/rules uv run debuglens-api
```

```powershell
uv run debuglens-api rules check examples/rules
$env:DEBUGLENS_API_RULES_DIR = 'examples/rules'; uv run debuglens-api
```

In another terminal, register a gateway and send five failed logins as that
device:

```bash
export DEBUGLENS_TOKEN="$(uv run debuglens-api devices add gateway-01)"
uv run python examples/sdk/send_login_failures.py
```

```powershell
$env:DEBUGLENS_TOKEN = uv run debuglens-api devices add gateway-01
uv run python examples/sdk/send_login_failures.py
```

A few seconds later the rule `auth.repeated-failures` has a finding for
`gateway-01`: see the dashboard's Findings page, or
`GET /api/v1/findings` with an operator token
(`uv run debuglens-api operators add <name>`). The finding also becomes an
incident of its own on the Incidents page. Exporting it and requesting an AI
analysis (below) need the responder or admin role: register the operator with
`--role responder`, or change the role with
`uv run debuglens-api operators set-role <name> responder` and sign in again.

## Trying correlation

With the API running on the example rules (as above) and `gateway-01`'s token
in `DEBUGLENS_TOKEN`, send a short story in one W3C trace: a cooling fan stalls
(a warning that no example rule matches), the device overheats, and an
application fails ten times:

```bash
uv run python examples/sdk/send_overheating_incident.py
```

A few seconds later the Incidents page lists one incident with two findings,
`Device overheating` and `Burst of application errors`, and two hypotheses:
the declared relation `health.heat-causes-errors` from
[`rules/hypotheses.toml`](rules/hypotheses.toml), and the trace order, whose
first warning is the stalled fan. The incident's page also shows the events of
the trace, including the fan event that no rule matched. Running the example
again within 30 minutes adds to the same incident.

## Exporting the incident

On the incident's page, **Export capsule** (shown to responders and admins)
downloads `debuglens-capsule-<incident-id>.zip`, and the export is recorded in
the audit log (`uv run debuglens-api audit list`). Extract it and open `report.html` in a
browser (it works offline), or check the files:

```bash
cd debuglens-capsule-<incident-id>
sha256sum -c SHA256SUMS
```

```powershell
Set-Location debuglens-capsule-<incident-id>
Get-Content SHA256SUMS | ForEach-Object {
  $digest, $file = $_ -split '  '
  "$file $(if ((Get-FileHash $file -Algorithm SHA256).Hash -eq $digest) { 'OK' } else { 'CHANGED' })"
}
```

The capsule contains the events as stored: share it only with people who may
see them.

## Asking a local model about the incident

With [Ollama](https://ollama.com/) running on this machine (start it with
`OLLAMA_NO_CLOUD=1` to keep everything local) and a model pulled, restart the
API with the example rules and AI analysis on:

```bash
ollama pull llama3.2
DEBUGLENS_API_RULES_DIR=examples/rules DEBUGLENS_API_AI_PROVIDER=ollama DEBUGLENS_API_AI_MODEL=llama3.2 uv run debuglens-api
```

```powershell
ollama pull llama3.2
$env:DEBUGLENS_API_RULES_DIR = 'examples/rules'; $env:DEBUGLENS_API_AI_PROVIDER = 'ollama'; $env:DEBUGLENS_API_AI_MODEL = 'llama3.2'
uv run debuglens-api
```

On the incident's page, the **AI analysis** panel says where the request would
go. **Review what would be sent** shows the redacted brief (labels such as `F1`
and `E1` stand in for ids) and the exact request; **Send to Ollama** sends it.
Once the model has answered, the panel shows its summary and its ranking of the
two hypotheses, each statement with the evidence it cites. It is advice from a
language model: check it against the cited events. Small models give weaker
answers, and answers that cite evidence that was not sent are left out.

## Sending OpenTelemetry logs

Applications that log through OpenTelemetry need no DebugLens SDK: their
OTLP/HTTP exporter sends log records to the API (see the
[OpenTelemetry guide](../docs/opentelemetry.md)). With the API running and the
device's token in `DEBUGLENS_TOKEN`:

```shell
uv run python examples/otel/send_logs.py
```

It logs an MQTT outage (a warning, an error with its exception, and an info
record) inside one trace and prints `Exported 3 log records to
http://127.0.0.1:8000.`. `--errors 10` logs ten errors, which the example
rule `health.error-burst` turns into a finding when the API runs with
`DEBUGLENS_API_RULES_DIR=examples/rules`. Without any OpenTelemetry library,
send the sample OTLP/JSON request:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/otlp/v1/logs `
  -Headers @{ Authorization = "Bearer $env:DEBUGLENS_TOKEN" } -ContentType 'application/json' `
  -InFile examples/otel/export-logs-request.json
```

```bash
curl -sS -X POST http://127.0.0.1:8000/api/v1/otlp/v1/logs \
  -H "Authorization: Bearer $DEBUGLENS_TOKEN" -H 'Content-Type: application/json' \
  --data-binary @examples/otel/export-logs-request.json
```

## Publishing events through MQTT

With an MQTT broker on this machine (port 1883) and the MQTT bridge running
with `greenhouse-node-07`'s token in its token file (see
[`apps/mqtt-bridge/README.md`](../apps/mqtt-bridge/README.md)), publish events
as that device:

```bash
uv run python examples/mqtt/publish_events.py
```

The bridge forwards them to the API; `uv run debuglens-api devices list` shows
the new event count.

## Validating an event without storing it

Validate a sample event against a running API (no token needed):

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/events/validate \
  -H "Content-Type: application/json" \
  --data-binary @examples/events/v1/telemetry-temperature.json
```

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/events/validate `
  -ContentType 'application/json' -InFile examples/events/v1/telemetry-temperature.json
```
