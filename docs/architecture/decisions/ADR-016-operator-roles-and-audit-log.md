# ADR-016: Operator roles and the audit log

- **Status:** Accepted (implemented in Phase 9)
- **Date:** 2026-11-28

## Context

Operators sign in with tokens ([ADR-010](ADR-010-operator-access-and-retention.md)),
and so far every operator may do everything over HTTP. Since Phases 7 and 8 that
includes the two ways data leaves the installation on an operator's request:
exporting an Incident Capsule ([ADR-014](ADR-014-incident-capsule.md)) and
requesting an AI analysis, which can send a redacted brief to a remote provider
([ADR-015](ADR-015-ai-incident-analysis.md)). Administration (devices,
operators, deletion) happens only on the API host. Nothing records who did what
beyond the application log and the registration, rotation, and revocation
times of devices and operators. The [security baseline](../../security/baseline.md)
lists both gaps: operator roles, and a dedicated audit log of administration
and deletions.

## Decision

### 1. Three fixed roles

Each operator has exactly one role. Each role can do what the one before it can:

| Role        | Permissions                                                                                   |
| ----------- | --------------------------------------------------------------------------------------------- |
| `viewer`    | `read_data`: devices, events, rules, findings, incidents, hypotheses, and stored AI analyses. |
| `responder` | Also `export_capsules` and `request_ai_analyses` (reviewing and requesting an analysis): the two ways data leaves the installation. |
| `admin`     | Also `read_audit_log`.                                                                        |

- New operators are viewers unless `debuglens-api operators add <name> --role <role>`
  says otherwise. Operators registered before this version become admins, so
  nothing they did before stops working; review their roles after upgrading.
- Roles change on the API host only, with
  `debuglens-api operators set-role <name> <role>`. A change applies to the
  operator's next request; their token stays valid.
- The API checks the permission of every gated endpoint. A signed-in operator
  whose role lacks it gets `403` with `"reason": "insufficient_role"` and the
  missing `permission`. `GET /api/v1/operators/me` reports the operator's
  `role` and `permissions`, and the dashboard shows only the actions they
  permit. Over HTTP, operators still only read and request: devices,
  operators, and deletions stay managed on the API host.
- Roles apply to the whole installation: an operator cannot be limited to some
  devices.

### 2. The audit log records changes and outflows

| Action                           | Actor    | Target   | Details                                                       |
| -------------------------------- | -------- | -------- | ------------------------------------------------------------- |
| `device.register`                | host     | device   |                                                               |
| `device.rotate_token`            | host     | device   |                                                               |
| `device.revoke`                  | host     | device   |                                                               |
| `device.delete`                  | host     | device   | `events`, `findings`, `incidents` deleted with it             |
| `operator.register`              | host     | operator | `role`                                                        |
| `operator.rotate_token`          | host     | operator |                                                               |
| `operator.revoke`                | host     | operator |                                                               |
| `operator.set_role`              | host     | operator | `previous_role`, `role`                                       |
| `capsule.export`                 | operator | incident | `findings`, `events`, `complete`, `bytes`                     |
| `ai_analysis.request`            | operator | incident | `analysis_id`, `provider`, `location`, `model`, `url`, `request_sha256`, `bytes` |
| `retention.delete_events`        | system   | events   | events deleted per kind                                       |
| `retention.delete_audit_entries` | system   | audit log | `entries` deleted, `retention_days`                          |

- Every entry has a sequence number, the time, the actor, the action, the
  target, the outcome, and details. Details hold only counts, roles, and the
  facts above: never tokens or their hashes, event content, briefs, or AI
  answers.
- The actor is the signed-in operator; for commands on the API host, the
  operating system account that ran the command, as the operating system
  reports it (`host`); and DebugLens itself for retention (`system`).
- The outcome is `succeeded`, or `denied` for a request refused because the
  operator's role lacks the permission. Every such refusal is recorded, also
  for reviewing an AI analysis request (`ai_analysis.review`) and reading the
  audit log (`audit_log.read`). Requests with a missing or invalid token are
  not recorded, because anyone who can reach the API could fill the log with
  them; they stay in the application log.
- An administrative change and its entry are written in the same transaction,
  and so are a queued AI analysis and its entry. A capsule is handed out only
  after its entry is written: if it cannot be written, the export fails.
  Retention records one entry per run that deleted something, after deleting.
- Reads are not recorded (the dashboard reads every few seconds); the
  application log already names the operator of every query.

### 3. Append-only

- The storage port can add entries and list them, but not change or delete
  single entries, and no command or endpoint does. The database refuses to
  update entries (a trigger), so a programming error cannot change them
  either.
- Retention is the only deletion: with `DEBUGLENS_API_AUDIT_RETENTION_DAYS`
  (off by default), the hourly retention run deletes older entries and records
  how many in the same transaction.
- Entries stay when the device, operator, or incident they name is deleted.
- Sequence numbers increase and are never reused. Gaps do not by themselves
  mean tampering: retention removes old entries, and PostgreSQL can skip
  numbers when a transaction rolls back.
- The audit log holds operators accountable; it cannot hold the host's
  administrators accountable. Whoever can write the database or its files can
  still change or delete entries (or drop the trigger). Where that matters,
  copy the log off the host regularly with `debuglens-api audit list --json`.

### 4. Reading the audit log

- `GET /api/v1/audit-log` (permission `read_audit_log`): newest first,
  filtered by action, actor, target, and outcome, with cursor paging.
- `debuglens-api audit list` on the API host: the same filters, as a table or
  as JSON lines (`--json`).
- An "Audit log" page in the dashboard, for operators who may read it.

## Consequences

**Positive**

- Exporting capsules and sending briefs to an AI provider are restricted to
  operators whose role allows them, and every attempt is recorded.
- Administrators can review who registered, rotated, revoked, or deleted what,
  who changed roles, what retention deleted, and what left the installation.
- The administration model of ADR-010 is unchanged: no new HTTP write paths.

**Negative**

- Upgrading makes every existing operator an admin; roles must be reviewed.
- The dashboard learns an operator's role at sign-in: after a role change, it
  shows the new actions once the operator signs in again (refusals are
  explained in the meantime).
- Audit entries hold operator names and host account names, which are
  personal data, until retention removes them.
- Without a copy elsewhere, the log does not protect against someone with
  access to the database.

## Alternatives considered

- **Permission flags per operator.** Rejected for now: three roles cover the
  actions that exist, and fixed roles are easier to review.
- **Limiting operators to devices.** Deferred: incidents, capsules, and AI
  briefs span devices, so every query and export would have to be scoped.
- **Hash-chained entries.** Deferred: without a copy of the latest hash
  elsewhere, whoever can write the database can recompute the chain, so the
  chain alone would promise more than it delivers.
- **Recording every read.** Rejected: the dashboard polls, so the log would
  grow quickly, and reads are already in the application log.
- **Administration over HTTP.** Deferred: it would let a stolen admin token
  manage devices and operators remotely.
- **Recording failed sign-ins.** Rejected: unauthenticated requests must not
  be able to write to the database.
