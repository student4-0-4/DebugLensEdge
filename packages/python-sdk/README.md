# DebugLens Edge Python SDK (`debuglens`)

The standalone Python SDK of [DebugLens Edge](../../README.md), an open-source,
local-first IoT diagnostics and security intelligence platform, and the
reference implementation of the
[event contract v1.0](../../docs/api/contracts.md#event-contract-v10).

> **Status: pre-alpha (0.1.x).** The SDK builds, validates, serializes,
> parses, and redacts events, and delivers them to a DebugLens API with
> buffering and retries, optionally keeping undelivered events in a file across
> restarts. It sends nothing unless you create a transport (see the
> [roadmap](../../ROADMAP.md)).

## Design constraints

These constraints are enforced by tests and lint rules, not just documented:

- **Zero runtime dependencies.** The wheel declares no `Requires-Dist`
  entries and installs on a bare Python 3.11+ interpreter.
- **Independent of the backend.** The SDK never imports FastAPI, Starlette,
  Pydantic, SQLAlchemy, database drivers, or the `debuglens_api` service.
- **Local-first.** Importing the SDK or building events performs no network
  access; only an `HttpTransport` you create talks to the API you configure.
- **Valid by construction.** Every object validates itself when it is created,
  so an invalid event cannot exist.
- **Typed.** The package ships a `py.typed` marker (PEP 561).

See [ADR-002](../../docs/architecture/decisions/ADR-002-core-sdk.md) and
[ADR-007](../../docs/architecture/decisions/ADR-007-event-contract-v1-implementation.md).

## Installation

The SDK is not published to PyPI yet. Build and install it from source:

```bash
uv build --package debuglens --out-dir dist/sdk
python -m pip install dist/sdk/debuglens-0.1.0-py3-none-any.whl
```

Or install it directly from a checkout:

```bash
python -m pip install ./packages/python-sdk
```

## Building events

An event has a name, a source, and a payload. The payload type determines the
event kind (`telemetry`, `log`, or `security`).

```python
from debuglens import Event, Source, TelemetryPayload

source = Source(device_id="greenhouse-node-07", component="sensor-reader")

event = Event(
    name="sensor.temperature",
    source=source,
    payload=TelemetryPayload(metric="temperature", value=21.7, unit="Cel"),
    attributes={"zone": "north", "firmware.version": "1.4.2"},
)

event.kind  # EventKind.TELEMETRY
event.event_id  # a new UUIDv7
event.to_json()  # compact JSON, ready to store or send
```

Defaults: `severity` is `info`, `occurred_at` is now (UTC), `event_id` is a new
UUIDv7, and `source.sdk` records this SDK (`debuglens-python` and its version).

Log entries and security observations work the same way:

```python
from debuglens import ExceptionInfo, LogPayload, SecurityPayload, Severity

try:
    read_sensor()
except TimeoutError as error:
    failure = Event(
        name="sensor.read_failed",
        source=source,
        severity=Severity.ERROR,
        payload=LogPayload(
            message="Sensor did not answer",
            logger="app.sensors",
            exception=ExceptionInfo.from_exception(error),
        ),
    )

login = Event(
    name="auth.login_failed",
    source=source,
    severity="warning",  # enum values are accepted as strings
    payload=SecurityPayload(category="authentication", action="login", outcome="failure"),
)
```

Events are immutable: use `dataclasses.replace(event, ...)` to derive a
modified copy (it is validated again).

## Validation

Every class validates itself on construction and raises
`EventValidationError`, which lists every problem with a JSON Pointer path.
Messages never repeat the offending value, so they are safe to log.

```python
from debuglens import Event, EventValidationError

try:
    Event(name="Sensor Temperature", source=source, payload=payload, attributes={"Zone": 1})
except EventValidationError as error:
    for issue in error.issues:
        print(issue.path, issue.message)
# /name must be a dotted lowercase name such as 'sensor.temperature' (...)
# /attributes/Zone attribute name must be a dotted lowercase name of at most 128 characters
```

## Parsing untrusted JSON

`Event.from_json` accepts `str` or `bytes` and treats them as untrusted: input
over 65,536 bytes is rejected before decoding, and duplicate member names,
`NaN`/`Infinity`, unknown members, and excessive nesting are rejected.

```python
event = Event.from_json(received_bytes)  # raises EventValidationError if invalid
same = Event.from_dict(event.to_dict())  # from an already decoded object
```

## Redaction

`Redactor` removes secrets and e-mail addresses before events leave the
process. It is deterministic and keeps the event id.

```python
from debuglens import Redactor

safe = Redactor().redact(event)
```

It replaces the values of attributes whose names indicate secrets (for example
`wifi.password`, `access_token`) and, in log messages, exception details, and
string attributes, credentials in URLs, authorization headers,
`password=...`-style pairs, JSON Web Tokens, AWS access key ids, private key
blocks, and e-mail addresses. IPv4 redaction is opt-in:

```python
from debuglens import DEFAULT_REDACTION_RULES, IPV4_ADDRESS_RULE, Redactor

redactor = Redactor(rules=(*DEFAULT_REDACTION_RULES, IPV4_ADDRESS_RULE))
```

Redaction is a safety net, not a guarantee: keep secrets and personal data out
of events in the first place.

## Sending events

An operator registers the device on the API host with
`debuglens-api devices add <device-id>`, which prints the device's token once
([API README](../../apps/api/README.md#managing-devices)). The device then
sends its events with an `EventSender`:

```python
from debuglens import EventSender, HttpTransport

transport = HttpTransport("https://gateway.example:8443", token)
sender = EventSender(transport)  # redacts with the default Redactor on submit
sender.start(interval=5.0)  # flush in a background thread every 5 s

sender.submit(event)  # never blocks on the network

sender.close()  # final delivery attempt; returns a FlushReport
```

Every event must use the registered device id as `source.device_id`. What
happens on delivery:

- Events are sent in batches of up to 100 events and 1 MiB.
- The API stores each event once per event id. Retries reuse the ids, so a
  batch whose response was lost can be sent again safely.
- Network failures, `429`, and `5xx` answers keep the events buffered and
  retry with exponential backoff and jitter (1 s doubling up to 300 s),
  waiting at least as long as `Retry-After` asks (up to that maximum).
- A wrong token or URL (`401`, `403`, `404`, `405`, `415`, redirects) keeps the
  events too: `last_error` and each `FlushReport.error` say what is wrong.
- Events the API rejects as invalid or conflicting are dropped and reported in
  `FlushReport.dropped`, because retrying cannot help.
- By default the buffer holds at most `max_buffered` events (10,000) in
  memory. When it is full the oldest event is dropped and counted in
  `dropped`. These events do not survive a restart of the process; a
  `FileBuffer` keeps them (below).

### Keeping events across restarts

Pass a `FileBuffer` to keep the events that wait for delivery in a file
([ADR-017](../../docs/architecture/decisions/ADR-017-restart-safe-sdk-buffer.md)).
After a restart, a crash, or a power cut, the next sender with the same file
sends them first, oldest first, with their original event ids:

```python
from debuglens import EventSender, FileBuffer, HttpTransport

buffer = FileBuffer("/var/lib/my-app/debuglens-events.sqlite3")
sender = EventSender(HttpTransport("https://gateway.example:8443", token), buffer=buffer)
print(sender.buffered, "events from earlier runs wait for delivery")
sender.start(interval=5.0)
...
sender.close()  # also closes the file; undelivered events stay in it
```

- The file is a SQLite database (through the standard library's `sqlite3`).
  It and its directory are created if missing, readable by the owner only on
  POSIX systems. Events are stored after redaction, as they would be sent.
- `sync="full"` (the default): `submit()` returns once the event is synced to
  disk, so even a power cut loses nothing submitted; each event costs a disk
  sync. `sync="normal"` is faster: a power cut or an operating system crash can
  lose the most recent events, an application crash cannot.
- `max_events` (50,000) and `max_bytes` (16 MiB of event documents, at least
  64 KiB) bound the backlog; the oldest waiting events make room and are
  counted in `dropped`, never a batch being sent. The file itself is larger
  than its documents and does not shrink after delivery.
- One process at a time uses a file. A file that belongs to something else,
  that a newer SDK wrote, or that is damaged (checked when it is opened) is
  refused with `FileBufferError` and left unchanged; so is a Python build
  without `sqlite3`. Messages name the cause: a full disk, a read-only file,
  an input/output error, a damaged file, or a file in use.
- `submit()` never raises because of the file: an event that cannot be written
  is dropped, counted, and logged. `flush()` raises `FileBufferError` if the
  file cannot be read. A batch delivered just before a crash is sent again
  after the restart; the API stores it once.

Call `flush()` yourself instead of `start()` if the program has its own loop.
`HttpTransport` sends tokens only over HTTPS, except to loopback addresses
(`localhost`, `127.0.0.1`, `::1`); pass `allow_insecure_http=True` only on a
network you trust completely. Redirects are never followed. A complete
example is [`examples/sdk/send_events.py`](../../examples/sdk/send_events.py).

`HttpTransport(url, token, user_agent="my-gateway/1.2")` names the sending
application in the `User-Agent` header before the SDK itself
(`my-gateway/1.2 debuglens-python/0.1.0`). A product is a name and a version
separated by `/`, without spaces or control characters; anything else raises
`ValueError`. The API counts the batches of each kind of client for its
Integrations page and does not log or store the header.

The SDK logs delivery problems through the standard `logging` module under
the `debuglens` logger, which stays silent unless the application configures
logging.

## Development

From the repository root:

```bash
uv sync --all-packages                           # install the workspace
uv run pytest packages/python-sdk/tests          # run the SDK tests
uv run pytest tests                              # schema and SDK contract tests
uv run --directory packages/python-sdk mypy      # type-check the SDK
uv build --package debuglens --out-dir dist/sdk  # build the sdist and wheel
python scripts/verify_sdk_wheel.py dist/sdk      # isolated install check
```

## License

Apache License 2.0. See [LICENSE](LICENSE).
