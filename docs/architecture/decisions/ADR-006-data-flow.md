# ADR-006: One-way, validated, idempotent evidence flow

- **Status:** Accepted (Phase 3 implements push-based HTTP ingestion with
  per-device authentication and idempotent storage, see
  [ADR-008](ADR-008-authenticated-ingestion.md), Phase 3b the MQTT bridge,
  see [ADR-009](ADR-009-mqtt-bridge.md), Phase 4 the operators' query API,
  see [ADR-010](ADR-010-operator-access-and-retention.md), Phase 5 the
  deterministic rules that turn stored events into findings, see
  [ADR-012](ADR-012-detection-rules.md), Phase 6 the correlation of findings
  into incidents with hypotheses, see
  [ADR-013](ADR-013-correlation-and-hypotheses.md), Phase 7 the export of
  an incident's evidence, see [ADR-014](ADR-014-incident-capsule.md), and
  Phase 8 the optional AI analysis of incidents on request, see
  [ADR-015](ADR-015-ai-incident-analysis.md), and Phase 10 an opt-in SDK
  buffer that also survives restarts of the producing process, see
  [ADR-017](ADR-017-restart-safe-sdk-buffer.md))
- **Date:** 2026-11-24

## Context

The platform collects evidence from devices it does not control and must stay
trustworthy even when those devices are misconfigured or compromised. Network
links at the edge are unreliable. The flow therefore needs to be safe against
malicious input, tolerant of outages, and impossible to turn into a remote
control channel.

## Decision

1. **One-way flow.** Evidence flows from devices to the platform only. The
   platform exposes no mechanism to send commands to devices and performs no
   automatic remediation. Findings and hypotheses are advice for humans.
2. **Push-based ingestion.** Producers (the SDK, later collectors) push events.
   The platform never scans networks or probes devices to discover them.
3. **Transport.** HTTPS batches to a versioned ingestion endpoint come first.
   An MQTT bridge serves brokers that already exist in many IoT deployments; it
   forwards v1 events from the broker to the ingestion endpoint
   ([ADR-009](ADR-009-mqtt-bridge.md)).
4. **Validation at the boundary.** Every event is authenticated (per device),
   validated against the event schema
   ([ADR-003](ADR-003-event-model.md)), and size-limited before anything is
   stored. Invalid events are rejected with a reason and never partially stored.
5. **At-least-once with idempotency.** The SDK retries delivery and buffers
   locally during outages; the API deduplicates by `event_id`, so retries are
   safe.
6. **Staged analysis.** Store, then evaluate deterministic rules, then
   correlate into hypotheses that reference their evidence, then optionally
   enrich with AI ([ADR-005](ADR-005-optional-ai.md), implemented as optional
   analysis on request in [ADR-015](ADR-015-ai-incident-analysis.md)). Later
   stages never modify earlier records.
7. **Single read path.** The dashboard and other clients read through the
   versioned query API only, never from storage directly.

The resulting pipeline is described in [data flow](../data-flow.md).

## Consequences

**Positive**

- A compromised platform cannot be used to control devices.
- Network outages delay evidence instead of losing it; retries cannot create
  duplicates.
- Each stage can be tested and replaced independently.

**Negative**

- Remediation stays manual by design.
- Devices that cannot run the SDK need a collector or bridge to participate.
- Local buffering consumes storage on devices; buffer limits must be
  configurable.

## Alternatives considered

- **Agent with remote command support.** Rejected: it would make the platform
  a high-value attack target and conflicts with the defensive-only principle.
- **Pull-based polling of devices.** Rejected: requires inbound access to
  devices and active probing of networks.
- **Exactly-once delivery.** Rejected as unnecessary complexity:
  at-least-once delivery with idempotent ingestion gives the same result.
