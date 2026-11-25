# Examples

Examples only use functionality that exists today: the SDK builds, validates,
serializes, parses, redacts, and sends events; the API validates single events
and stores batches from registered devices, directly or through the MQTT
bridge (see the [roadmap](../ROADMAP.md) for what is planned).

| Path                                                     | What it shows                                                                  |
| -------------------------------------------------------- | ------------------------------------------------------------------------------ |
| [`sdk/create_events.py`](sdk/create_events.py)           | Building telemetry, log, and security events; redaction; parsing untrusted JSON. |
| [`sdk/send_events.py`](sdk/send_events.py)               | Sending events to a running API with `EventSender` (needs a registered device). |
| [`mqtt/publish_events.py`](mqtt/publish_events.py)       | Publishing events as a device to an MQTT broker, for the MQTT bridge.          |
| [`sdk/check_installation.py`](sdk/check_installation.py) | Verifies that the `debuglens` SDK is installed and importable.                 |
| [`events/v1/`](events/v1/)                               | Sample events for each kind (telemetry, log, security) in contract v1.0.       |

The sample events are checked against
[`schemas/event-v1.schema.json`](../schemas/event-v1.schema.json) and parsed
with the SDK by the contract tests in [`tests/`](../tests/), so they cannot
drift from the contract.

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
