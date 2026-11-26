# Examples

Examples only use functionality that exists today: the SDK builds, validates,
serializes, parses, redacts, and sends events; the API validates single events,
stores batches from registered devices, directly or through the MQTT bridge,
and turns them into findings with detection rules (see the
[roadmap](../ROADMAP.md) for what is planned).

| Path                                                     | What it shows                                                                  |
| -------------------------------------------------------- | ------------------------------------------------------------------------------ |
| [`sdk/create_events.py`](sdk/create_events.py)           | Building telemetry, log, and security events; redaction; parsing untrusted JSON. |
| [`sdk/send_events.py`](sdk/send_events.py)               | Sending events to a running API with `EventSender` (needs a registered device). |
| [`sdk/send_login_failures.py`](sdk/send_login_failures.py) | Sending failed logins as security events, to try the detection rules.        |
| [`rules/`](rules/)                                       | Example detection rules (rule format v1): authentication, security, device health. |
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
(`uv run debuglens-api operators add <name>`).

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
