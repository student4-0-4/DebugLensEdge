# DebugLens Edge MQTT bridge (`debuglens-mqtt-bridge`)

Forwards events that devices publish to an MQTT broker to the
[DebugLens Edge API](../api/README.md), with each device's own token. The
design is recorded in
[ADR-009](../../docs/architecture/decisions/ADR-009-mqtt-bridge.md).

> **Status: Phase 3b.** The bridge accepts complete events of the event
> contract v1.0 only. It does not convert other payload formats.

## How it works

1. Devices publish one v1 event (UTF-8 JSON, at most 64 KiB) per message to
   `debuglens/v1/<device-id>/events`, preferably with QoS 1. The event's
   `source.device_id` must be the device id in the topic.
2. The bridge subscribes to `debuglens/v1/#` with QoS 1 in a persistent
   session, so the broker keeps messages while the bridge is down.
3. It validates each event with the SDK and sends them to
   `POST /api/v1/events` in batches per device, with that device's token.
4. It acknowledges a message only once the API has stored it (or refused it
   for good), in arrival order. While the API is unavailable, messages stay
   unacknowledged and the broker holds back further ones; after a reconnect the
   broker delivers them again and the API stores each event once.

Messages that cannot succeed are acknowledged and dropped, with a throttled
warning: invalid events, events over 64 KiB, devices without a token,
mismatched device ids, events the API rejects, and devices whose token the API
refuses (`401`).

## Security requirements

- **Restrict publishing per device at the broker.** The bridge trusts the topic
  to say which device sent a message. Each device must only be allowed to
  publish to its own topic, or it could send events in another device's name.
  With Mosquitto, for example, give every device its device id as MQTT username
  and use the ACL line `pattern write debuglens/v1/%u/events`.
- **Give the bridge a user of its own at the broker**
  (`DEBUGLENS_BRIDGE_MQTT_USERNAME` and `DEBUGLENS_BRIDGE_MQTT_PASSWORD`) that
  may read `debuglens/v1/+/events`, as `deploy/mosquitto/acl` does for the
  Compose setup. The broker keeps messages for the bridge's
  persistent session while the bridge is down, but some brokers keep sessions
  only for authenticated clients: amqtt, for example, drops the session of an
  anonymous client as soon as it disconnects, and with it the queued messages.
- **Protect the token file** like a password file (`chmod 600` on POSIX
  systems; the bridge warns otherwise).
- TLS is used for every broker that is not on this machine. Plain HTTP to an
  API on another machine is refused unless explicitly allowed.

## Running

Register each device with the API and put its token into a token file:

```bash
uv run debuglens-api devices add greenhouse-node-07     # prints the token once
```

```toml
# mqtt-bridge-tokens.toml (git-ignored; keep it private)
[tokens]
"greenhouse-node-07" = "dlt_..."
```

Then start the bridge from the repository root:

```bash
DEBUGLENS_BRIDGE_TOKENS_FILE=mqtt-bridge-tokens.toml uv run debuglens-mqtt-bridge              # POSIX shells
$env:DEBUGLENS_BRIDGE_TOKENS_FILE = 'mqtt-bridge-tokens.toml'; uv run debuglens-mqtt-bridge    # PowerShell
```

`python -m debuglens_mqtt_bridge` is equivalent. The bridge runs until it
receives Ctrl+C or SIGTERM. Restart it after changing the token file.

## Configuration

All settings come from environment variables prefixed with
`DEBUGLENS_BRIDGE_` (or from a `.env` file in the working directory) and are
documented in [`.env.example`](../../.env.example):

| Variable                                 | Default                                          |
| ---------------------------------------- | ------------------------------------------------ |
| `DEBUGLENS_BRIDGE_TOKENS_FILE`           | required: TOML file with the device tokens       |
| `DEBUGLENS_BRIDGE_API_URL`               | `http://127.0.0.1:8000`                          |
| `DEBUGLENS_BRIDGE_API_ALLOW_INSECURE_HTTP` | `false`: plain HTTP only to this machine       |
| `DEBUGLENS_BRIDGE_MQTT_HOST`             | `127.0.0.1`                                      |
| `DEBUGLENS_BRIDGE_MQTT_PORT`             | `8883` with TLS, `1883` without                  |
| `DEBUGLENS_BRIDGE_MQTT_TLS`              | on, except for brokers on this machine           |
| `DEBUGLENS_BRIDGE_MQTT_CA_FILE`          | the system trust store                           |
| `DEBUGLENS_BRIDGE_MQTT_USERNAME`, `DEBUGLENS_BRIDGE_MQTT_PASSWORD` | none                    |
| `DEBUGLENS_BRIDGE_MQTT_CLIENT_ID`        | `debuglens-mqtt-bridge` (keep it stable)         |
| `DEBUGLENS_BRIDGE_MQTT_TOPIC_PREFIX`     | `debuglens/v1`                                   |
| `DEBUGLENS_BRIDGE_LOG_LEVEL`, `DEBUGLENS_BRIDGE_LOG_FORMAT` | `INFO`, `json`                        |

Invalid configuration or an invalid token file stops the bridge at startup
with a message that never contains tokens or passwords.

## Logging

Logs go to standard output, one record per line (JSON by default, or text with
`DEBUGLENS_BRIDGE_LOG_FORMAT=console`): connection changes, an
`events forwarded` record per batch with the device id and counts, and
throttled warnings about dropped messages. Payloads, tokens, and passwords are
never logged.

## Tests

```bash
uv run pytest apps/mqtt-bridge/tests
uv run --directory apps/mqtt-bridge mypy
```

The tests run the bridge against a minimal MQTT 3.1.1 broker that is part of
the test suite (`tests/conftest.py`), so no broker needs to be installed.

Before 0.1.0, the bridge was also run against an independent broker, amqtt
0.12.2, and a real API, with the bridge and a publisher logged in as users of
their own. It forwarded events published with QoS 1; dropped invalid messages,
messages of devices without a token, and events whose device id differs from
the topic; delivered the events published while the API was down once the API
was back; and, after a restart, received the messages that the broker kept for
its persistent session. Every event was stored once, and neither the tokens nor
the broker password appeared in its log. Mosquitto, which the Compose setup
uses, was not run.

## License

Apache License 2.0. See [LICENSE](LICENSE).
