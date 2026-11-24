# Examples

Examples only use functionality that exists today. As of Phase 1 that is
deliberately little: the SDK is a typed, dependency-free package foundation,
and the event contract is a documented draft.

| Path                                                               | What it shows                                                        |
| ------------------------------------------------------------------ | -------------------------------------------------------------------- |
| [`sdk/check_installation.py`](sdk/check_installation.py)           | Verifies that the `debuglens` SDK is installed and importable.       |
| [`events/v1/`](events/v1/)                                         | Sample events for each kind (telemetry, log, security) in the draft v1 contract. |

The sample events are validated against
[`schemas/event-v1.schema.json`](../schemas/event-v1.schema.json) by the
contract tests in [`tests/test_event_schema_v1.py`](../tests/test_event_schema_v1.py),
so they cannot drift from the schema. Nothing produces or ingests these events
yet: capture, transport, and ingestion arrive in later phases (see the
[roadmap](../ROADMAP.md)).

Run the SDK example from the repository root:

```bash
uv run python examples/sdk/check_installation.py
```
