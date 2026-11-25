# ADR-009: MQTT bridge as a separate, at-least-once HTTP client

- **Status:** Accepted
- **Date:** 2026-11-25

## Context

Many IoT deployments already run an MQTT broker, and devices there publish to
it rather than calling HTTP APIs. [ADR-006](ADR-006-data-flow.md) planned a
bridge that converts broker messages into v1 events before ingestion, and
[ADR-008](ADR-008-authenticated-ingestion.md) defined how events are ingested:
per-device bearer tokens, per-device rate limits, validation with the SDK, and
idempotent storage. The bridge has to fit that model without weakening it,
survive broker and API outages without losing messages, and keep MQTT code out
of the SDK ([ADR-002](ADR-002-core-sdk.md)).

## Decision

### 1. A separate service that uses the public ingestion API

The bridge is its own package and process, `debuglens-mqtt-bridge`
(`apps/mqtt-bridge`). It subscribes to the broker and forwards events to
`POST /api/v1/events` with the SDK's `HttpTransport`. It never imports the API
package or touches its storage, so every event still passes the same
authentication, validation, device binding, rate limits, and deduplication as
events sent directly by devices. The API gains no MQTT dependency.

### 2. Topic contract: one v1 event per message

Devices publish one complete event of the event contract v1.0 (UTF-8 JSON, at
most 64 KiB) per message to `<prefix>/<device-id>/events`, by default
`debuglens/v1/<device-id>/events`. Device ids may contain `/`, so the bridge
subscribes to `<prefix>/#` and takes everything between the prefix and the
final `/events` as the device id. Other topics under the prefix are ignored.
Payload formats other than v1 events (for example plain readings) are not
converted.

### 3. Identity: the topic selects the device token

The bridge holds the token of every device it serves, issued with
`debuglens-api devices add`, in a TOML token file. A message is forwarded with
the token of the device named in its topic, and its `source.device_id` must
match that device. Revocation, rotation, and per-device rate limits therefore
keep working unchanged.

This makes the broker's access control part of the security boundary: each
device must be allowed to publish only to its own topic (for example a
Mosquitto ACL `pattern write debuglens/v1/%u/events` with the device id as the
MQTT username). Otherwise a device could publish under another device's topic
and the bridge would forward its events with the other device's token.

### 4. At-least-once delivery with in-order acknowledgements

- The bridge subscribes with QoS 1 in a persistent session (`clean_session=0`
  and a fixed client id), so the broker keeps undelivered messages while the
  bridge is down.
- Messages are acknowledged manually, and only once their fate is final:
  stored or already stored (duplicate) by the API, refused for good by the API,
  or dropped by the bridge. A message whose delivery failed transiently stays
  unacknowledged and is retried.
- Acknowledgements are sent in the order the messages arrived, as MQTT 3.1.1
  requires. While the head of the queue waits for the API, the broker stops
  sending once its in-flight window is full and queues the rest: backpressure
  instead of unbounded buffering in the bridge.
- After a lost connection, unacknowledged messages are forgotten; the broker
  redelivers them, and the API's deduplication by event id makes the repeat
  harmless.

### 5. What is retried and what is dropped

| Situation                                                    | Bridge behavior                         |
| ------------------------------------------------------------ | --------------------------------------- |
| API unreachable, `429`, `5xx`, or a wrong API URL (`404`, `405`, `415`, redirects) | Keep, retry with exponential backoff and jitter (1 s to 60 s, at least `Retry-After`) |
| Stored or duplicate                                          | Acknowledge                             |
| Rejected or conflicting event (per-event result)             | Acknowledge and drop (retrying cannot help) |
| `401`: the API refuses the device's token                    | Acknowledge and drop that device's batch, log an error, so one misconfigured device cannot stall the others |
| Batch refused as a whole (other `4xx`)                       | Acknowledge and drop, log an error      |
| Not a valid v1 event, over 64 KiB, unknown device, invalid device id, or device id not matching the topic | Acknowledge and drop without contacting the API |

Events are batched per device (up to 100 events and 1 MiB) and retried in
arrival order. Warnings about dropped messages are throttled to one record per
reason and minute, with the number of suppressed messages, so a misbehaving
publisher cannot flood the logs.

### 6. Connection security

- TLS is on by default for every broker except loopback addresses, with
  certificate and hostname verification against the system trust store or a
  configured CA file. Turning it off for a remote broker is possible but logged
  as a warning.
- Broker credentials and device tokens come from configuration
  (`DEBUGLENS_BRIDGE_*` variables and the token file) and are never logged.
  The bridge warns when the token file is readable by other users on POSIX
  systems.
- Plain HTTP to a remote API is refused unless explicitly allowed, as in the
  SDK.

### 7. Dependencies and logging

The bridge depends on the SDK, `paho-mqtt` (Eclipse, the de facto standard
Python MQTT client, supports manual acknowledgements), and `pydantic-settings`
for configuration, like the API. It logs in the API's formats (JSON or
console): connection changes, per-device forwarding counts, and throttled drop
reasons, never payloads, tokens, or passwords.

## Consequences

**Positive**

- Devices that already speak MQTT can contribute evidence without HTTP
  clients, and their events get exactly the same checks as direct ones.
- Broker and API outages delay evidence instead of losing it, as long as the
  broker keeps persistent sessions.
- The API and the SDK stay free of MQTT code.

**Negative**

- The broker's ACLs become security-critical (section 3).
- The bridge's token file holds one secret per device and must be protected
  like a password file.
- A device that hits its rate limit delays acknowledgements, and therefore new
  messages for all devices, by up to its `Retry-After` time.
- Events of a device whose token the API refuses are dropped until the token
  file is fixed and the bridge restarted.
- Durability across bridge restarts depends on the broker's persistence
  settings. MQTT 5 features (message expiry, receive maximum) are not used.

## Alternatives considered

- **Subscriber inside the API process.** Rejected: it would add an MQTT
  dependency and a second ingestion path to secure inside the API.
- **One bridge token valid for many devices.** Rejected for now: it changes the
  API, and one leaked token could write events for every device it covers.
- **Converting arbitrary payloads with mapping rules.** Deferred: it needs a
  mapping format of its own; devices can publish v1 events with the SDK or any
  JSON library.
- **Automatic acknowledgements with an in-memory buffer.** Rejected: a bridge
  restart would lose every buffered event, although the broker could have kept
  them.
- **Acknowledging out of order.** Rejected: MQTT 3.1.1 requires PUBACKs in
  arrival order, even if many brokers tolerate violations.
