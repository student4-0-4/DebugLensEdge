# ADR-004: Local-first architecture

- **Status:** Accepted
- **Date:** 2026-11-24

## Context

IoT diagnostics and security data is sensitive: it reveals how devices behave,
how networks are built, and sometimes how people live and work. Many IoT
deployments also run with limited or intermittent connectivity. A platform that
needs a cloud service to function would leak data by design and stop working
offline.

## Decision

1. **Everything runs on infrastructure the operator controls**: a gateway, an
   on-premises server, or a workstation. No component requires an external
   service, account, or Internet connection for its core functionality.
2. **No external telemetry.** The platform does not phone home: no analytics,
   crash reporting, or update checks. FastAPI's built-in OpenTelemetry support
   is disabled explicitly, and no telemetry exporter is installed (tested).
3. **No external assets at runtime.** The dashboard bundles everything it needs
   and uses local system fonts. (Exception: the development-only Swagger UI at
   `/api/docs` loads assets from a CDN when opened; it is disabled in production
   by default.)
4. **Safe network defaults.** The API binds to the loopback interface unless
   configured otherwise.
5. **Data stays local by default.** Any integration that sends data elsewhere
   (for example a remote AI provider, [ADR-005](ADR-005-optional-ai.md)) is
   opt-in, configured explicitly by the operator, and documented with exactly
   what it sends.
6. **Offline-tolerant producers.** The SDK buffers events locally and
   delivers them when connectivity returns ([ADR-006](ADR-006-data-flow.md)).
   Since Phase 3 the buffer is bounded and held in memory
   ([ADR-008](ADR-008-authenticated-ingestion.md)).

## Consequences

**Positive**

- Privacy by default; the platform is usable in air-gapped environments.
- No dependency on third-party availability, pricing, or terms.
- Operators keep full control over retention and deletion.

**Negative**

- Operators run and update the installation themselves; there is no managed
  offering.
- Features must fit modest hardware budgets (for example gateways), which
  constrains storage and analysis choices.
- Cross-installation insights (for example fleet-wide threat intelligence) are
  out of scope unless an operator opts in to an integration.

## Alternatives considered

- **Cloud-hosted SaaS backend.** Rejected: conflicts with privacy goals and
  offline operation.
- **Hybrid with mandatory cloud analysis.** Rejected for the same reasons; a
  remote component may only ever be optional.
