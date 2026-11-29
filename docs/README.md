# Documentation

| Document                                                       | Purpose                                                         |
| -------------------------------------------------------------- | --------------------------------------------------------------- |
| [User guide](user-guide.md)                                    | Start here to use DebugLens Edge: quick start, operators, devices, events, incidents, capsules. |
| [Windows guide](windows.md)                                    | Installing and running on Windows: tools, PowerShell, antivirus, ports. |
| [Troubleshooting](troubleshooting.md)                          | Common problems and their causes. |
| [Architecture overview](architecture/overview.md)              | Start here: principles, component map, implementation status.   |
| [System design](architecture/system-design.md)                 | Responsibilities, module boundaries, security boundaries.       |
| [Data flow](architecture/data-flow.md)                         | Today's flows and the evidence pipeline.                        |
| [Architecture decisions](architecture/decisions/)              | ADR-001 to ADR-019: why the system is shaped this way.          |
| [API and event contracts](api/contracts.md)                    | HTTP API v1, event contract v1.0, SDK public API.               |
| [Security baseline](security/baseline.md)                      | Implemented controls, known gaps, rules for contributors.       |
| [Release security review](security/release-review.md)          | Checks before the first release, and the accepted risks. |
| [OpenTelemetry guide](opentelemetry.md)                        | Sending OpenTelemetry logs to DebugLens over OTLP/HTTP.         |
| [Docker guide](docker.md)                                      | Running the API, dashboard, and MQTT bridge with Docker Compose. |
| [Development guide](development.md)                            | Setup, commands, and tests (PowerShell and POSIX shells). |
| [Releasing](releasing.md)                                      | Versions, release checks, packages, SBOMs, and publishing. |
| [Release notes 0.1.0](releases/0.1.0.md)                       | What 0.1.0 contains and how it was verified (draft). |

Architecture decision records:

1. [ADR-001: Monorepo with independently buildable packages](architecture/decisions/ADR-001-monorepo.md)
2. [ADR-002: A standalone, dependency-free core SDK](architecture/decisions/ADR-002-core-sdk.md)
3. [ADR-003: A versioned event envelope as the core contract](architecture/decisions/ADR-003-event-model.md)
4. [ADR-004: Local-first architecture](architecture/decisions/ADR-004-local-first.md)
5. [ADR-005: AI is optional, isolated, and advisory](architecture/decisions/ADR-005-optional-ai.md)
6. [ADR-006: One-way, validated, idempotent evidence flow](architecture/decisions/ADR-006-data-flow.md)
7. [ADR-007: Event contract v1.0 and its SDK reference implementation](architecture/decisions/ADR-007-event-contract-v1-implementation.md)
8. [ADR-008: Authenticated batch ingestion with local storage](architecture/decisions/ADR-008-authenticated-ingestion.md)
9. [ADR-009: MQTT bridge as a separate, at-least-once HTTP client](architecture/decisions/ADR-009-mqtt-bridge.md)
10. [ADR-010: Operator tokens, a read-only query API, and retention](architecture/decisions/ADR-010-operator-access-and-retention.md)
11. [ADR-011: PostgreSQL storage adapter](architecture/decisions/ADR-011-postgresql-storage.md)
12. [ADR-012: Declarative detection rules and findings](architecture/decisions/ADR-012-detection-rules.md)
13. [ADR-013: Incidents, correlation, and root-cause hypotheses](architecture/decisions/ADR-013-correlation-and-hypotheses.md)
14. [ADR-014: Incident Capsule, an exportable evidence bundle](architecture/decisions/ADR-014-incident-capsule.md)
15. [ADR-015: Optional AI analysis of incidents](architecture/decisions/ADR-015-ai-incident-analysis.md)
16. [ADR-016: Operator roles and the audit log](architecture/decisions/ADR-016-operator-roles-and-audit-log.md)
17. [ADR-017: A restart-safe delivery buffer in the SDK](architecture/decisions/ADR-017-restart-safe-sdk-buffer.md)
18. [ADR-018: OpenTelemetry log ingestion over OTLP/HTTP](architecture/decisions/ADR-018-opentelemetry-log-ingestion.md)
19. [ADR-019: Statistical anomaly detection on telemetry](architecture/decisions/ADR-019-statistical-anomaly-detection.md)
