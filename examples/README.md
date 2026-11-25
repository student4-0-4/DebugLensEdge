# Examples

Examples only use functionality that exists today: the SDK builds, validates,
serializes, parses, and redacts events, and the API validates single events.
Nothing collects or stores events yet (see the [roadmap](../ROADMAP.md)).

| Path                                                     | What it shows                                                                  |
| -------------------------------------------------------- | ------------------------------------------------------------------------------ |
| [`sdk/create_events.py`](sdk/create_events.py)           | Building telemetry, log, and security events; redaction; parsing untrusted JSON. |
| [`sdk/check_installation.py`](sdk/check_installation.py) | Verifies that the `debuglens` SDK is installed and importable.                 |
| [`events/v1/`](events/v1/)                               | Sample events for each kind (telemetry, log, security) in contract v1.0.       |

The sample events are checked against
[`schemas/event-v1.schema.json`](../schemas/event-v1.schema.json) and parsed
with the SDK by the contract tests in [`tests/`](../tests/), so they cannot
drift from the contract.

Run the SDK examples from the repository root:

```bash
uv run python examples/sdk/create_events.py
uv run python examples/sdk/check_installation.py
```

Validate a sample event against a running API (`uv run debuglens-api`):

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/events/validate \
  -H "Content-Type: application/json" \
  --data-binary @examples/events/v1/telemetry-temperature.json
```

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/events/validate `
  -ContentType 'application/json' -InFile examples/events/v1/telemetry-temperature.json
```
