# ADR-010: Operator tokens, a read-only query API, and retention

- **Status:** Accepted. Phase 9 adds operator roles and an audit log, which
  also records deletions and retention runs (see
  [ADR-016](ADR-016-operator-roles-and-audit-log.md)).
- **Date:** 2026-11-25

## Context

Since Phase 3 the API stores events from authenticated devices
([ADR-008](ADR-008-authenticated-ingestion.md)), but nobody can read them over
HTTP, and nothing is ever deleted. Phase 4 makes stored devices and events
visible to operators in the dashboard, adds a readiness probe, and adds
retention and deletion. Reading stored evidence over HTTP is the first
capability that must not be open to anyone who can reach the API, so operators
need to authenticate. SQLite stays the store; a PostgreSQL adapter follows in
Phase 4b behind the same storage ports.

## Decision

### 1. Operator tokens

- Operators are managed on the API host like devices:
  `debuglens-api operators add|list|rotate|revoke <name>`. `add` and `rotate`
  print a new token once; only its SHA-256 hash is stored, in a new
  `operators` table.
- Operator tokens are `dlo_` followed by 256 random bits; device tokens keep
  `dlt_`. The two are stored in different tables and never accepted in place
  of each other: a device token cannot read events, and an operator token
  cannot ingest them.
- Clients send `Authorization: Bearer <token>`. Missing or invalid tokens get
  `401` with `WWW-Authenticate: Bearer realm="debuglens-operators"`.
- All operators may read everything; there are no roles yet.

### 2. A read-only query API

- `GET /api/v1/operators/me` names the signed-in operator (the dashboard's
  sign-in check).
- `GET /api/v1/devices` lists devices with their status, event count, and the
  time of the last received event.
- `GET /api/v1/events` lists events newest first by `occurred_at`, filtered by
  device, kind, minimum severity, and time range, at most 100 per page. Each
  item is the stored v1 event document plus the time it was received.
- Pagination uses an opaque cursor that encodes the position of the last item
  (occurrence time, then event id), so pages stay stable while new events
  arrive. Malformed cursors are answered with `422`.
- Nothing can be changed or deleted over HTTP yet.

### 3. Readiness

`GET /api/v1/health/ready` checks the database and answers `200` or `503`
(problem details). Like liveness it needs no token and reveals nothing but
up or down.

### 4. Retention, off by default

- `DEBUGLENS_API_RETENTION_DAYS_TELEMETRY`, `..._LOG`, and `..._SECURITY` set
  how long events of each kind are kept. Unset means "keep", so upgrading never
  deletes data by surprise.
- Age counts from when the installation received an event, not from its
  `occurred_at`, so a device with a wrong clock cannot get its evidence deleted
  early, or kept forever.
- The API purges expired events at startup and then every hour, in small
  transactions so that ingestion is never blocked for long, and logs how many
  events of each kind it deleted.

### 5. Deleting a device's data

`debuglens-api devices delete <device-id> --yes` deletes a device and all its
events in one transaction. Without `--yes` it only says what would be
deleted. Deletion is a CLI operation on the API host until operator roles and
an audit log exist.

### 6. Dashboard sign-in

- The dashboard asks for an operator token on a sign-in page, checks it with
  `GET /api/v1/operators/me`, and keeps it in the browser tab's session storage
  only: it is gone when the tab closes, and it is never stored in cookies or
  local storage. It is sent as a bearer header, so cross-site requests cannot
  use it (no CSRF exposure).
- Any `401` signs the operator out of the tab.
- The CORS policy additionally allows the `Authorization` header for the
  allowlisted origins (still `GET` only, still without credentials), so the
  development dashboard on another port can send the token.
- Event content is rendered as text, never as HTML.

### 7. Schema version 2

The database gains the `operators` table and two indexes (events by
occurrence time, and by kind and receipt time). The migration runs
automatically at startup; existing data is kept.

## Consequences

**Positive**

- Operators see real devices and events, and only operators can.
- Data can be kept for a defined time and removed per device.
- Orchestrators and proxies can check readiness, including the database.

**Negative**

- Operators paste a token instead of a password; losing it means rotating it on
  the API host.
- A script injected into the dashboard could read the token from session
  storage. The dashboard loads no third-party code and renders event content
  as text; a Content Security Policy at the reverse proxy is recommended.
- Every operator can read every device's evidence.
- Deletion and retention are not yet recorded in an audit log beyond the API's
  own log.

## Alternatives considered

- **Passwords with session cookies.** Deferred: it needs session storage on the
  server, CSRF protection, and cookie handling across the development origins,
  for little gain over tokens on a local-first installation.
- **Keeping the token in local storage.** Rejected: it would outlive the tab
  and stay on shared computers.
- **Offset pagination.** Rejected: pages shift while new events arrive.
- **Retention by `occurred_at`.** Rejected: device clocks are untrusted
  evidence, and deletion must not depend on them.
- **Deletion over HTTP.** Deferred until operators have roles and deletions
  are audited.
