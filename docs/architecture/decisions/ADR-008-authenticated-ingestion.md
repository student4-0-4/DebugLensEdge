# ADR-008: Authenticated batch ingestion with local storage

- **Status:** Accepted (the storage ports gained a PostgreSQL adapter in Phase
  4b, see [ADR-011](ADR-011-postgresql-storage.md); SQLite stays the default)
- **Date:** 2026-11-25

## Context

[ADR-006](ADR-006-data-flow.md) decided that evidence is pushed by producers,
authenticated per device, validated at the boundary, and stored idempotently.
Phase 3 implements that flow for HTTP. It has to decide how a batch is
processed, how devices prove who they are, where accepted events are kept
before PostgreSQL arrives (Phase 4), how a misbehaving device is contained, and
how the SDK delivers events over unreliable links, all without adding runtime
dependencies to the SDK ([ADR-002](ADR-002-core-sdk.md)). The MQTT bridge is
deferred to Phase 3b.

## Decision

### 1. One batch endpoint

`POST /api/v1/events` accepts `{"events": [...]}` with 1 to 100 events, at most
1 MiB in total and 64 KiB per event. The SDK owns the format: `encode_batch`
writes it and `decode_batch` reads it, so producers and the API share one
implementation, as they already do for single events
([ADR-007](ADR-007-event-contract-v1-implementation.md)).

### 2. Partial acceptance, reported per event

A valid batch is answered with `200` and one result per event, in request
order: `stored`, `duplicate`, `rejected`, or `conflict`, with JSON Pointer
issues into the request body (for example `/events/2/name`). Valid events are
stored even when other events of the batch are invalid. Each event is stored
completely or not at all. Only a body that is not a batch at all (not JSON,
not an object, no `events` array, more than 100 events) is refused as a whole,
with a `422` problem listing every issue. This refines ADR-007, which expected
ingestion to answer invalid events with problem details.

### 3. Idempotency by event id

The event id is the deduplication key, and the first write wins. Resending an
event with identical content from the same device is a `duplicate`: it counts
as delivered and changes nothing. The same id with different content, or from
another device, is a `conflict`: it is not stored and is reported. Events are
stored in the SDK's canonical serialization, so the comparison is exact.

### 4. Per-device bearer tokens

- An operator registers each device on the API host:
  `debuglens-api devices add <device-id>` prints a new token once. `rotate`
  replaces it, `revoke` disables it, and `list` shows devices and their event
  counts. There is no enrollment over the network.
- A token is `dlt_` followed by 256 random bits (URL-safe Base64). Only its
  SHA-256 hash is stored. A fast hash is enough for random tokens of this
  strength; the prefix lets secret scanners recognize leaked tokens.
- Devices send `Authorization: Bearer <token>`. A missing or unknown token
  gets `401` with `WWW-Authenticate: Bearer realm="debuglens"` (RFC 6750),
  plus `error="invalid_token"` when a token was presented.
- Every event's `source.device_id` must be the authenticated device. Other
  events are rejected, so a device can never write evidence in another
  device's name.
- Tokens are looked up on every request, so rotation and revocation apply to
  the next request, including on a running server.

### 5. SQLite behind storage ports

- The service uses the `DeviceStore` and `EventStore` ports
  (`debuglens_api.storage.base`). The first adapter, `SqliteStore`, uses the
  standard library's `sqlite3`: no new dependency and no separate server.
- One database file in `DEBUGLENS_API_DATA_DIR` holds devices and events. WAL
  journaling lets the device commands run next to the server, and
  `synchronous=FULL` makes every acknowledged batch durable. A new directory
  and file are private to their owner on POSIX systems.
- The schema is versioned with `PRAGMA user_version` and migrated forward on
  startup. A database written by a newer version is refused.
- Each event is stored as its canonical JSON document plus indexed columns
  (device, kind, name, severity, occurrence time, receipt time) for the query
  API that follows.
- PostgreSQL, retention, and deletion remain Phase 4, behind the same ports.

### 6. Per-device rate limiting

Each device has a token bucket in the server process:
`DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE` requests per minute (default 120),
with bursts of up to a sixth of that. Excess requests get `429` with
`Retry-After` in whole seconds. The limit applies after authentication, keyed
by device id, so the number of buckets is bounded by the registered devices
and nobody can use up another device's allowance.

### 7. Order of checks

Authentication, rate limit, content type, size limit, batch shape, per-event
validation, device binding, storage. Nothing about the body is examined before
the device is known, and nothing is stored before every check has passed.

### 8. SDK delivery

- `HttpTransport` sends one batch with `urllib` from the standard library. It
  refuses plain HTTP to hosts other than loopback unless explicitly allowed,
  never follows redirects (they would carry the token elsewhere), and
  classifies failures: `unavailable` (network errors, `429`, `5xx`: retry
  later), `misconfigured` (`401`, `403`, `404`, `405`, `415`, redirects, or an
  unexpected response: keep the events, an operator must act), and `rejected`
  (other `4xx`: the batch can never succeed).
- `EventSender` buffers events in memory (bounded; when full, the oldest event
  is dropped and counted), sends batches within the API's limits, retries with
  exponential backoff and jitter that honors `Retry-After`, reuses event ids on
  retries, drops events the API rejects or reports as conflicting, and can
  flush from a background thread. It applies the default `Redactor` when an
  event is submitted unless the caller opts out.

### 9. Logging

Ingestion logs the device id and the number of stored, duplicate, rejected,
and conflicting events. Tokens, event content, and issue paths (which can
contain attribute names) are never logged; refused authentication is logged
without client addresses.

## Consequences

**Positive**

- Devices can deliver evidence end to end without new runtime dependencies,
  and retries can never create duplicates.
- A leaked or compromised device token can only add events under that
  device's id, and an operator can revoke it at once.
- Storage sits behind ports, so PostgreSQL can replace SQLite without
  touching the HTTP layer.

**Negative**

- SQLite is single-node and serializes writes (one durable commit per batch).
  This suits a gateway or workstation; larger installations wait for Phase 4.
- Tokens are bearer credentials. The API has no built-in TLS, so remote devices
  must reach it through a TLS-terminating reverse proxy; the SDK refuses plain
  HTTP to remote hosts by default.
- Rate-limit state is per process and starts empty after a restart.
- The SDK buffer lives in memory: it survives network outages, not restarts of
  the producing process.
- Stored events cannot be queried yet; operators see per-device counts with
  `debuglens-api devices list`. Tokens are handed to devices out of band.

## Alternatives considered

- **Reject the whole batch when one event is invalid.** Rejected: one bad
  event would block valid evidence, and retrying cannot fix it.
- **`207 Multi-Status`.** Rejected: WebDAV semantics for no benefit; `200`
  with a per-event report is simpler for clients.
- **One shared API key.** Rejected: no attribution to devices, and revoking it
  cuts off every device.
- **Mutual TLS or signed requests.** Stronger, but they need a PKI or clocks
  and nonces on constrained devices. They remain options for a later phase.
- **Slow password hashing (bcrypt, Argon2) for tokens.** Rejected: needless for
  256-bit random tokens, and it would add a dependency and per-request cost.
- **PostgreSQL right away.** Rejected for now: a separate server is heavy for a
  local-first first release; the storage ports keep it a drop-in change.
- **A persistent on-device buffer in the SDK.** Deferred: file handling on
  devices varies widely and needs its own design.
