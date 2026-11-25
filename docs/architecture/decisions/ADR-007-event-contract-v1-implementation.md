# ADR-007: Event contract v1.0 and its SDK reference implementation

- **Status:** Accepted
- **Date:** 2026-11-25

## Context

[ADR-003](ADR-003-event-model.md) chose a versioned event envelope and
published v1 as a draft. Phase 2 finalizes the contract and implements it in
the SDK, which [ADR-002](ADR-002-core-sdk.md) makes the reference
implementation, without runtime dependencies. Several rules cannot be
expressed in JSON Schema, and untrusted input needs defined parsing behavior.
These decisions must hold for every future producer and consumer.

## Decision

### 1. Contract v1.0 (changes from the draft)

`schemas/event-v1.schema.json` is stable at `schema_version` `"1.0"`. Compared
with the draft:

- Attribute values are strings, numbers, or booleans. `null` is no longer
  allowed: omit unknown values.
- `correlation` must contain at least one member, and all-zero W3C `trace_id`
  and `span_id` values are invalid (as in W3C Trace Context).
- Timestamps reject out-of-range hours, minutes, and seconds (no leap seconds).
- Text never contains U+0000, which common storage engines reject.
- Patterns use `[0-9]` instead of `\d`, so that ECMA-262 and Python validators
  agree.

### 2. Normative rules beyond JSON Schema

Every implementation must also enforce:

1. A single event, serialized as UTF-8 JSON, is at most **65,536 bytes**.
2. Timestamps are valid calendar dates (`format: date-time` semantics).
3. Numbers are finite; booleans are not numbers.
4. Object member names are unique.
5. Strings are valid Unicode (no unpaired surrogates).
6. `null` is never a valid value; optional members are omitted instead.

### 3. SDK model

- Frozen, keyword-only dataclasses validate themselves on construction, so an
  invalid `Event` cannot exist. `dataclasses.replace` re-validates.
- The event kind is derived from the payload type; kind and payload cannot
  disagree.
- Enumerations are `StrEnum`s; their string values are accepted and converted.
- Attributes are copied into a read-only mapping.
- `source.sdk` records provenance (`debuglens-python` and the SDK version) by
  default; producers can omit it.
- Event ids are UUIDv7 (RFC 9562) built from `time.time_ns()` and
  `os.urandom`, because `uuid.uuid7` exists only on Python 3.14 and newer.

### 4. Errors

`EventValidationError` carries every `ValidationIssue` found, each with a JSON
Pointer (RFC 6901) path. Messages describe the violated rule and never repeat
the offending value, so they are safe to log and to return to clients.

### 5. Parsing untrusted JSON

`Event.from_json` rejects input larger than the size limit before decoding,
requires strict UTF-8, rejects duplicate member names, `NaN` and `Infinity`,
and nesting deep enough to exhaust the parser, and reports unknown members at
every level. Field rules are shared between construction and parsing, so a
document's problems are reported together, including nested ones.

### 6. Serialization

`Event.to_json` writes compact JSON in contract member order. Timestamps use
the shortest exact precision (seconds, milliseconds, or microseconds), `Z` for
UTC, and keep other offsets. Precision beyond microseconds is truncated when
parsing.

### 7. Redaction

`Redactor` is deterministic and keeps the event id. It replaces the values of
attributes whose name has a sensitive segment (for example `wifi.password`,
`access_token`) and matches of free-text rules (credentials, tokens, private
keys, e-mail addresses) with `[REDACTED]`, and replaces matching actor and
target identifiers with `redacted`. IPv4 redaction is opt-in because addresses
are often essential evidence. Every rule bounds its repetitions to stay fast on
adversarial input. Redaction is not applied by the event model itself; since
Phase 3, the SDK's `EventSender` applies the default redactor to every
submitted event unless the caller opts out
([ADR-008](ADR-008-authenticated-ingestion.md)).

### 8. Keeping schema and SDK in sync

`tests/test_sdk_schema_contract.py` compares the SDK's limits, enumerations,
and patterns with the schema, round-trips the example events, validates
SDK-built events with a JSON Schema validator, and checks that both reject a
corpus of invalid documents.

### 9. The API uses the SDK model

The API declares a dependency on the SDK and offers
`POST /api/v1/events/validate`, which checks one event with `Event.from_json`
and stores nothing. Invalid events are a normal outcome of a validation
service: they are answered with `200` and a report, not with an error status.
All error responses use RFC 9457 problem details.

## Consequences

**Positive**

- One implementation of the contract for producers and the platform; the API
  rejects exactly what the SDK rejects.
- Invalid events fail where they are built, with complete, safe error reports.
- Hostile input is bounded before any parsing work.

**Negative**

- The SDK restates the schema's rules in Python. Contract tests catch drift,
  but changes must be made in both places.
- Validators that only implement JSON Schema must add the normative rules in
  section 2 themselves.

## Alternatives considered

- **Validate with a JSON Schema library inside the SDK.** Rejected: adds a
  runtime dependency (ADR-002) and still cannot express the rules in section 2.
- **Lenient parsing that ignores unknown members.** Rejected: hides typos and
  producer bugs. Evolution happens through explicit contract versions.
- **Answer invalid events with HTTP 422 in the validation endpoint.** Rejected
  for this endpoint, whose purpose is to report on validity. Ingestion
  (Phase 3) reports invalid events per event in its `200` response and uses
  problem details only for requests that are not a batch at all
  ([ADR-008](ADR-008-authenticated-ingestion.md)).
