# Sending OpenTelemetry logs to DebugLens

Applications and gateways that already log through
[OpenTelemetry](https://opentelemetry.io/) can send their log records to
DebugLens Edge without the DebugLens SDK: the API has an OTLP/HTTP receiver at
`/api/v1/otlp/v1/logs`. Each record becomes a log event of the device whose
token the exporter sends, and from there it is stored, evaluated by the
detection rules, correlated into incidents, and shown in the dashboard like
every other event. The design is in
[ADR-018](architecture/decisions/ADR-018-opentelemetry-log-ingestion.md), and
the exact behavior in the [API contract](api/contracts.md#post-apiv1otlpv1logs).

## What is supported

| Supported                                                         | Not supported                                  |
| ----------------------------------------------------------------- | ---------------------------------------------- |
| OTLP over HTTP (OTLP/HTTP), the logs signal                       | OTLP over gRPC (port 4317)                     |
| Binary Protobuf (`http/protobuf`, the exporters' default) and JSON (`http/json`) | Traces and metrics                |
| `gzip` and `deflate` compression, or none                         | Other compression (`zstd`, `br`)               |
| Up to 4 MiB and 1,000 log records per request                     | Larger requests (`413`; send smaller batches)  |
| One device per token; the token decides the device                | Several devices behind one token               |

The receiver is on by default and needs a device token, like
`POST /api/v1/events`. Set `DEBUGLENS_API_OTLP_ENABLED=false` on the API host
to switch it off.

## 1. Register the device

On the API host, register the device once; the command prints its token once:

```shell
uv run debuglens-api devices add greenhouse-node-07
```

Store the token on the device like a password. It authenticates every export,
and the device it belongs to becomes the source of every record.

## 2. Configure the exporter

Every OpenTelemetry SDK reads the standard exporter variables. Point the logs
exporter at the API and send the token in the `Authorization` header (in this
variable, the space after `Bearer` is written `%20`):

```powershell
$env:OTEL_EXPORTER_OTLP_LOGS_ENDPOINT = 'http://127.0.0.1:8000/api/v1/otlp/v1/logs'
$env:OTEL_EXPORTER_OTLP_LOGS_PROTOCOL = 'http/protobuf'
$env:OTEL_EXPORTER_OTLP_HEADERS = "Authorization=Bearer%20$env:DEBUGLENS_TOKEN"
$env:OTEL_SERVICE_NAME = 'telemetry-uplink'
```

```bash
export OTEL_EXPORTER_OTLP_LOGS_ENDPOINT=http://127.0.0.1:8000/api/v1/otlp/v1/logs
export OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer%20$DEBUGLENS_TOKEN"
export OTEL_SERVICE_NAME=telemetry-uplink
```

`OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:8000/api/v1/otlp` works too:
exporters append `/v1/logs` to it. The service name becomes the events'
component. Replace `127.0.0.1` with the API's address when the device is
another machine, and put a TLS-terminating reverse proxy in front of the API
before it leaves a trusted network (the API speaks plain HTTP; see the
[deployment guide](deployment.md#tls-with-a-reverse-proxy)).

Do not set the `device.id` resource attribute to anything but the device's
DebugLens id: records of a resource that names another device are rejected.

## 3. Try it with the Python example

[`examples/otel/send_logs.py`](../examples/otel/send_logs.py) uses the
official OpenTelemetry SDK and OTLP/HTTP exporter (development dependencies of
this repository) to log a short MQTT outage inside a trace. Start the API in
one terminal:

```shell
uv run debuglens-api
```

and run the example in another, with the token from step 1:

```powershell
$env:DEBUGLENS_TOKEN = '<token>'
uv run python examples/otel/send_logs.py
```

```bash
export DEBUGLENS_TOKEN='<token>'
uv run python examples/otel/send_logs.py
```

It prints `Exported 3 log records to http://127.0.0.1:8000.`; the Events
page of the dashboard then lists a warning, an error, and an info record, and
their event JSON shows the error's exception and one trace id for all three.
With `--errors 10` and the
example rules (`DEBUGLENS_API_RULES_DIR=examples/rules`), ten errors within
ten minutes create a finding of the `health.error-burst` rule.

To send a request without any OpenTelemetry library, post the sample
[`examples/otel/export-logs-request.json`](../examples/otel/export-logs-request.json)
(OTLP/JSON):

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

## Forwarding through an OpenTelemetry Collector

A Collector can forward logs to DebugLens with its `otlphttp` exporter. Use one
pipeline, and one token, per device, and keep batches at or below 1,000
records. The following configuration follows the Collector's documented
options but has **not been tested** in this repository; check it against the
documentation of your Collector version:

```yaml
exporters:
  otlphttp/debuglens:
    logs_endpoint: http://debuglens-host:8000/api/v1/otlp/v1/logs
    headers:
      Authorization: "Bearer ${env:DEBUGLENS_TOKEN}"
    compression: gzip
processors:
  batch:
    send_batch_size: 500
    send_batch_max_size: 1000
service:
  pipelines:
    logs:
      receivers: [otlp]
      processors: [batch]
      exporters: [otlphttp/debuglens]
```

## How records become events

| OTLP                          | DebugLens event                                                   |
| ----------------------------- | ----------------------------------------------------------------- |
| body                          | message (structured bodies as compact JSON)                       |
| severity number or text       | severity: debug, info, notice, warning, error, or critical         |
| time, else observed time      | when it occurred (to the microsecond)                             |
| trace and span ids            | correlation, which the incident view uses to group evidence       |
| event name                    | the event's name, else `otel.log`                                 |
| scope name                    | logger                                                            |
| `exception.*` attributes      | the event's exception                                             |
| `service.name`, `telemetry.sdk.*` | the source's component and SDK                                |
| attributes                    | attributes (record first, then scope, then resource)              |

The [API contract](api/contracts.md#post-apiv1otlpv1logs) lists every rule,
including how names are normalized and what happens beyond the limits. Before
a record is stored, the SDK's default redaction removes secrets (passwords,
tokens, keys, authorization headers) and e-mail addresses from its text and
attributes. Resending the same request stores nothing twice.

## Troubleshooting

| Symptom                                   | Cause and fix                                                                 |
| ----------------------------------------- | ----------------------------------------------------------------------------- |
| `401 Unauthorized`                        | The token is missing, mistyped, rotated, or revoked. Check `OTEL_EXPORTER_OTLP_HEADERS` (`Authorization=Bearer%20<token>`), or issue a new token with `uv run debuglens-api devices rotate <device-id>`. |
| `404 Not Found`                           | The URL lacks `/api/v1/otlp`, or the receiver is switched off (`DEBUGLENS_API_OTLP_ENABLED=false`). |
| `415 Unsupported Media Type`              | The exporter uses gRPC or another encoding; set the protocol to `http/protobuf` or `http/json`. |
| `413 Payload Too Large`                   | Batches are larger than 4 MiB or 1,000 records; lower the batch size of the exporter or Collector. |
| `429 Too Many Requests`                   | The device sends more requests than `DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE` (default 120 per minute, shared with `POST /api/v1/events`); batch more records per request. |
| A partial success with rejected records   | The resource's `device.id` names another device, or a record is too large for an event (64 KiB). The response's error message says which. |
| Events have no component                  | The resource has no `service.name`, or OpenTelemetry's placeholder `unknown_service`; set `OTEL_SERVICE_NAME`. |
| Records appear with the time of receipt   | The records carry no timestamps; OpenTelemetry SDKs set at least the observed time. |
