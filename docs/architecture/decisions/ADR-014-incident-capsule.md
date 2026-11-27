# ADR-014: Incident Capsule, an exportable evidence bundle

- **Status:** Accepted
- **Date:** 2026-11-27

## Context

Incidents group related findings and propose hypotheses that cite their
evidence ([ADR-013](ADR-013-correlation-and-hypotheses.md)). Operators read
them in the dashboard, but an investigation often involves people who cannot
reach the installation: a device vendor, a colleague on call, an auditor, or a
ticket that must keep the evidence after retention deletes it. They need a
self-contained copy of one incident that can be checked for accidental changes
and read without DebugLens. Everything must stay local unless an operator
chooses to share the file ([ADR-004](ADR-004-local-first.md)). Phase 7 adds
this export.

## Decision

### 1. A capsule is a ZIP file of one incident

`debuglens-capsule-<incident-id>.zip` holds one folder of the same name with:

| File           | Content                                                                    |
| -------------- | -------------------------------------------------------------------------- |
| `capsule.json` | The manifest: format and version, when and by which operator it was exported, the producing software, counts, limits, whether anything was left out, and the SHA-256 digest and size of every other file. |
| `incident.json` | The incident, its findings, its hypotheses, and its trace ids, in the shapes of the HTTP API. |
| `events.jsonl` | The events, one JSON object per line: each stored event as accepted (`received_at` and `event`), plus the capsule's findings it is evidence of. |
| `rules.json`   | The definitions of the rules and hypothesis rules that the findings and hypotheses refer to, as loaded when the capsule was exported, and the ids of those no longer loaded. |
| `report.html`  | A readable report for offline review: summary, hypotheses in words with their cited events, findings, and a timeline of the events. |
| `SHA256SUMS`   | The SHA-256 digest of every other file, in the format of `sha256sum -c`.    |

- The JSON documents follow the capsule format version 1, described by
  `schemas/capsule-v1.schema.json` and versioned like the other contracts
  ([versioning rules](../../api/contracts.md#versioning-rules)): new optional
  members and files are compatible; anything else is format version 2.
- The report is a single static page: no scripts, no external resources, all
  content escaped as text, and a Content Security Policy that allows nothing
  but its own inline styles. It opens in any browser without a network.

### 2. Contents and limits

- A capsule holds every stored evidence event of the incident's findings, and
  the stored events of the incident's traces from one correlation window
  before it to one after it, including events that no rule matched. Each
  event appears once.
- It is bounded so that one export cannot exhaust the API host: at most 1,000
  findings, 10,000 events, and 50 MiB of event documents. Evidence comes first,
  finding by finding from the earliest; trace context fills what is left. When
  a limit cuts something, the manifest says so (`complete: false`) and how much
  was left out where it is known, and so does the report.
- Events deleted by retention are no longer stored and cannot be exported;
  hypotheses keep their snapshots ([ADR-013](ADR-013-correlation-and-hypotheses.md)),
  so the capsule stays readable.

### 3. Content as stored, with checksums

- Events are exported exactly as they were stored. Devices redact secrets and
  personal data before sending ([ADR-003](ADR-003-event-model.md)); the export
  does not pseudonymize or remove anything else, so that the evidence stays
  verifiable against the installation.
- Checksums show whether a file was changed or damaged after the export: the
  manifest lists the digest of every file, and `SHA256SUMS` covers the
  manifest too. They are not signatures: whoever can change the files can
  recompute them. Signed capsules would need a new dependency and key
  management and are deferred.
- The export is an explicit operator action. The dashboard and the
  documentation say that a capsule contains event content as stored and must
  be shared only with people who may see it.

### 4. Export over the API and in the dashboard

- `GET /api/v1/incidents/{incident_id}/capsule` returns the ZIP to signed-in
  operators (operator token), who can already read everything a capsule
  holds ([ADR-010](ADR-010-operator-access-and-retention.md)). An incident that
  was merged into another one exports as that one. Every export is logged with
  the operator's name, the incident id, and the counts, never content.
- The incident page of the dashboard has an "Export capsule" button that
  downloads the file.
- The capsule is assembled from several reads of the store. If correlation
  changes the incident during the export, the capsule may show part of the
  change; the manifest records when the export happened.

## Consequences

**Positive**

- Evidence can be shared and kept outside the installation in an open,
  documented format that tools can read and people can review offline.
- Recipients can check that the files are unchanged with standard tools.
- No new dependency: the standard library writes the ZIP, the digests, and the
  report.

**Negative**

- A capsule copies event content out of the installation's access control;
  once shared, it is governed only by how the recipient handles it.
- Checksums detect changes but do not prove who exported a capsule.
- Very large incidents are cut at the limits; the rest stays in the
  installation.
- The report's wording of hypotheses is a second implementation of the
  dashboard's, kept consistent by tests rather than shared code.

## Alternatives considered

- **One JSON file.** Rejected: machine-readable, but there would be no readable
  report for offline review.
- **An HTML report alone.** Rejected: easy to read, but the data could not be
  processed by tools.
- **Pseudonymized device ids.** Deferred: the event content may still identify
  devices, so the protection would be partial and misleading.
- **Signed capsules (Ed25519).** Deferred: needs a cryptography dependency and
  key management (an ADR of its own).
- **Export only on the API host (command line).** Rejected: operators already
  read the same data over the API; the export is logged.
