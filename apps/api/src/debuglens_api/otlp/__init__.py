"""OpenTelemetry log ingestion over OTLP/HTTP (ADR-018).

Devices that already use an OpenTelemetry SDK, or an OpenTelemetry Collector,
send their log records to ``POST /api/v1/otlp/v1/logs``. This package reads
the export requests without third-party code:

- :mod:`debuglens_api.otlp.model`: the parts of an export request that
  DebugLens uses;
- :mod:`debuglens_api.otlp.protobuf`: the binary Protobuf encoding;
- :mod:`debuglens_api.otlp.json_format`: the JSON encoding;
- :mod:`debuglens_api.otlp.mapping`: log records as DebugLens log events.

Both decoders bound what they read (records, values, nesting), and both
refuse a malformed request as a whole, as OpenTelemetry's own receivers do.
"""
