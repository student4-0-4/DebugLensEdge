# Roadmap

This roadmap describes the intended order of work. It is a plan, not a
commitment: scope and order may change as the project learns. Each phase ends
only when its acceptance criteria are met and documented.

**Legend:** Done · In progress · Planned

## Phase 1: Architecture and repository foundation (Done)

- Monorepo with uv and pnpm workspaces, lockfiles, CI, Dependabot, pre-commit.
- Architecture documentation and ADR-001 to ADR-006.
- Standalone SDK package (`debuglens`) with enforced independence.
- API service skeleton with configuration, structured logging, CORS, and a
  liveness endpoint.
- Dashboard shell with navigation, live API connection state, and honest empty
  states.
- Draft event contract v1 with validated examples.

## Phase 2: Core library and event model (Planned, next)

- Finalize event contract v1 (review the draft, lock field semantics and
  limits).
- Implement the event model in the SDK with standard-library dataclasses:
  construction, validation, serialization, and deterministic redaction helpers.
- Contract tests that keep the SDK implementation and the JSON Schema in sync.
- The API declares its dependency on the SDK and reuses the event model.
- Documentation and examples for creating events with the SDK.

## Phase 3: Ingestion (Planned)

- Versioned HTTP batch ingestion endpoint with schema validation, size limits,
  idempotency by `event_id`, and RFC 9457 error responses.
- Device authentication for ingestion.
- SDK transport with a bounded local buffer and retries.
- MQTT bridge that converts broker messages into v1 events.

## Phase 4: Persistence (Planned)

- PostgreSQL storage with migrations, configurable retention, and deletion.
- Readiness probe covering the database.
- Query API and the first real data in the Devices and Events pages.

## Phase 5: Detection rules (Planned)

- Declarative, versioned rule format evaluated locally (rules are data, never
  executable code).
- Findings with references to the events that triggered them.
- Rule management views in the dashboard.

## Phase 6: Correlation and incident hypotheses (Planned)

- Correlation by device, time window, and trace context.
- Root-cause hypotheses that cite their supporting evidence.
- Incident views in the dashboard.

## Phase 7: Incident Capsule (Planned)

- A self-contained, exportable bundle of the evidence, findings, and hypotheses
  for one incident, for sharing and offline review.

## Phase 8: Optional AI adapters (Planned)

- Provider interface with a local model provider first; remote providers as an
  explicit opt-in.
- Redaction and data minimization before any data reaches a provider.
- AI output labeled, evidence-citing, and advisory only.

## Cross-cutting work

- Operator authentication and authorization for the API and dashboard.
- Packaging for deployment (container images, gateway-friendly builds).
- Release process: versioning, signed artifacts, SBOM, PyPI publication of the
  SDK.

## Non-goals

DebugLens Edge will not:

- scan networks or actively probe devices,
- send commands to devices or remediate automatically,
- require a cloud service or send telemetry about its users,
- require AI for any core capability.
