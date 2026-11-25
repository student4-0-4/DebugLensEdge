# ADR-011: PostgreSQL storage adapter

- **Status:** Accepted
- **Date:** 2026-11-25

## Context

The API stores devices, operators, and events in a SQLite file on its own host
([ADR-008](ADR-008-authenticated-ingestion.md),
[ADR-010](ADR-010-operator-access-and-retention.md)). That keeps a local-first
installation simple, but writes are serialized by one process, and the data
lives on the API host's disk. Installations with many devices, or with a
PostgreSQL service that is already backed up and monitored, want to keep their
evidence there. Storage sits behind ports since Phase 3 so that a second
adapter can be added without touching the rest of the service. Phase 4b adds a
PostgreSQL adapter; SQLite stays the default.

## Decision

### 1. Optional, and selected by one setting

- SQLite remains the default. Setting `DEBUGLENS_API_POSTGRESQL_URL` makes the
  API server and the `debuglens-api devices` and `operators` commands use
  PostgreSQL instead. Nothing else changes: the HTTP contract, the commands,
  tokens, retention, and deletion behave the same on both backends.
- The driver is psycopg 3 with its bundled libpq (`psycopg[binary]`) and
  `psycopg-pool`, in the optional extra `debuglens-api[postgresql]`.
  Installations that keep SQLite do not install them: the adapter module is
  imported only when PostgreSQL is selected, and selecting it without the extra
  stops the API at startup with an installation hint.
- A new PostgreSQL database starts empty. There is no tool to copy an existing
  SQLite database; devices and operators are registered again there, with new
  tokens.

### 2. The same model, in PostgreSQL types

- The tables (`devices`, `operators`, `events`) and indexes mirror the SQLite
  schema. Times are `TIMESTAMPTZ` and come back in UTC whatever the session
  time zone; occurrence times stay `BIGINT` microseconds for the query cursor.
- The canonical event document is stored as `TEXT`, exactly as the SDK
  serialized it, not as `JSONB`, which would normalize it and break the
  comparison that tells a duplicate from a conflict. The event contract already
  excludes the NUL character, the one character PostgreSQL text cannot hold.
- Device ids, operator names, and event ids use `COLLATE "C"`, so listings and
  query pages are in byte order on both backends, whatever the database's
  locale.

### 3. Schema management

- The schema version is a one-row `debuglens_schema` table. Every process that
  opens the store migrates the schema forward in one transaction under a
  PostgreSQL advisory lock, so a server and a command may start at the same
  time. A database written by a newer version is refused, as with SQLite. The
  two backends keep separate migration histories.
- The tables are created in the connection's default schema. A dedicated
  database (or a dedicated schema through the role's `search_path`) is
  expected, and the role needs the right to create tables there.

### 4. Connections

- A store opens with one direct connection, which reports libpq's reason when
  the server cannot be used (a refused connection, a wrong password, a missing
  CA certificate) and runs the migrations. A pool of up to 10 connections then
  serves the requests. Connections are checked before use, so a restarted
  server or a killed connection costs a reconnect, not a failed request.
- Waiting for a connection times out after 5 seconds (2 seconds for the
  readiness probe); like every storage failure, it is answered with `503`.
- Server-side prepared statements are not used, so every query is planned for
  its own filter values.

### 5. Credentials and TLS

- The URL must name the server's host and must not contain a password. The
  password comes from `DEBUGLENS_API_POSTGRESQL_PASSWORD`, which is never
  logged, or from a PostgreSQL password file. The URL can therefore be shown by
  the commands and logged when the store opens.
- A server that is not on this machine (by `host`, or by `hostaddr` where
  given) is reached over TLS that verifies its certificate and host name:
  `sslmode` defaults to `verify-full`, `verify-ca` is accepted, and weaker modes
  are refused unless `DEBUGLENS_API_POSTGRESQL_ALLOW_INSECURE=true`. A server
  on this machine keeps libpq's defaults. This mirrors the MQTT bridge's rule
  for remote brokers ([ADR-009](ADR-009-mqtt-bridge.md)).

### 6. Tests

- The storage behavior tests run against both backends; PostgreSQL-only tests
  cover the connection rules, the schema version, concurrent migrations, time
  zones, and replaced connections, and an end-to-end test runs the real server
  and commands on PostgreSQL.
- The PostgreSQL tests use a throwaway cluster that they start from a local
  PostgreSQL installation (`DEBUGLENS_TEST_POSTGRESQL_BIN`), or an existing
  server (`DEBUGLENS_TEST_POSTGRESQL_URL`), always in a database created for
  the test session. Without either they are skipped. CI runs them against
  PostgreSQL 15 and 19 in service containers and fails if the server is
  missing.

## Consequences

**Positive**

- Installations can keep their evidence in a PostgreSQL server that is backed
  up, monitored, and shared by several API processes.
- SQLite installations are unchanged and gain no dependencies.
- Shared tests keep both backends' behavior identical.

**Negative**

- Two adapters and two migration histories must be maintained; every storage
  change needs both.
- There is no way yet to move an existing SQLite installation to PostgreSQL.
- The PostgreSQL role must be allowed to create tables for the migrations;
  there is no separate migration role yet.
- PostgreSQL words its error messages in the server's language, so storage
  errors in logs and command output may not be in English.

## Alternatives considered

- **SQLAlchemy with Alembic.** Rejected: a large dependency and a second
  abstraction over two small adapters, when the storage ports already isolate
  the rest of the service.
- **asyncpg.** Rejected: the storage ports and the commands are synchronous,
  and asyncpg is asynchronous only.
- **pg8000 (pure Python).** Rejected: it does not use libpq, so it ignores the
  settings that PostgreSQL tools share (password files, `sslmode`, service
  files).
- **PostgreSQL support always installed.** Rejected: most edge installations
  keep SQLite and should not carry a database driver they never use.
- **The password inside the URL.** Rejected: URLs end up in logs, shells, and
  process lists; keeping the password separate keeps the URL printable.
- **Copying SQLite data into PostgreSQL.** Deferred until an installation
  needs it.
