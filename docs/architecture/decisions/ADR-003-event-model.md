# ADR-003: A versioned event envelope as the core contract

- **Status:** Accepted. Contract v1.0 was finalized in Phase 2; see
  [ADR-007](ADR-007-event-contract-v1-implementation.md) for the final rules
  and the SDK implementation.
- **Date:** 2026-11-24 (updated 2026-11-25)

## Context

Evidence-based diagnostics needs telemetry, application logs, and security
events in a form that can be stored, correlated, and cited. These sources
differ widely in shape, but correlation needs common fields: what happened,
when, where, how severe, and how it relates to other events.

The contract is shared by the SDK (producer), the API (consumer), and the
dashboard (presentation), across two languages, and must evolve without
breaking deployed devices.

## Decision

1. **One envelope, kind-specific payloads.** Every event has a common envelope
   (`schema_version`, `event_id`, `kind`, `name`, `occurred_at`,
   `observed_at`, `severity`, `source`, `attributes`, `correlation`) and a
   `payload` whose shape depends on `kind`: `telemetry`, `log`, or `security`.
2. **JSON Schema (draft 2020-12) is the normative, language-neutral
   contract**: [`schemas/event-v1.schema.json`](../../../schemas/event-v1.schema.json).
   The SDK provides the reference implementation (Phase 2).
3. **Explicit versioning.** `schema_version` is `"1.0"`. Additive, optional
   fields keep the major version; any breaking change produces a new schema
   file (`event-v2.schema.json`) and a new major version. Consumers must reject
   unknown major versions.
4. **Strictness at the top level.** Unknown top-level fields are rejected
   (`additionalProperties: false`); extensibility goes through the bounded
   `attributes` map.
5. **Bounded by design.** Every string, map, and list has a maximum size,
   because events are untrusted input.
6. **Identifiers and time.** `event_id` is a UUID generated at the source
   (UUIDv7 recommended for time ordering); retries reuse it, which makes
   ingestion idempotent. Timestamps are RFC 3339 with an explicit offset.
   `occurred_at` (source time) and `observed_at` (collection time) are kept
   separately to expose clock skew.
7. **Correlation hooks.** Optional W3C Trace Context identifiers (`trace_id`,
   `span_id`) and a `parent_event_id` link events into evidence chains.
8. **Privacy in the contract.** Device identifiers are operator-assigned, not
   personal names. Security events identify actors pseudonymously; raw
   usernames, e-mail addresses, and IP addresses do not belong in events.
9. **Security events are observations, not instructions.** Nothing in an event
   ever causes an action.

Phase 1 delivered the documented draft. Phase 2 finalized v1.0, implemented
it in the SDK, and added contract tests that keep the schema and the SDK in
sync ([ADR-007](ADR-007-event-contract-v1-implementation.md)).

## Consequences

**Positive**

- One correlation model across telemetry, logs, and security evidence.
- Validation is identical in every language that has a JSON Schema validator.
- Idempotent ingestion and clock-skew detection are built in from the start.

**Negative**

- Producers must map their native formats onto the envelope.
- Within v1, changes are limited to additive, optional members; anything else
  needs event v2 and a migration path for deployed devices.

## Alternatives considered

- **OpenTelemetry data model as-is.** Strong for traces, metrics, and logs, but
  heavyweight for constrained devices and without first-class security event
  semantics. The envelope is designed to map to OpenTelemetry log records and
  to adopt its trace identifiers.
- **OCSF (Open Cybersecurity Schema Framework).** Comprehensive for security
  events but very large and security-only. The `securityPayload.category` values
  are chosen so that a mapping to OCSF categories is possible.
- **CloudEvents.** A good transport envelope but defines no payload semantics.
  A CloudEvents binding may be offered later for interoperability.
- **Protocol Buffers.** Efficient, but requires code generation and tooling on
  every producer. JSON comes first; a binary encoding of the same model can be
  added for constrained links.
