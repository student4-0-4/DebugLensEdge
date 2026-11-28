# ADR-005: AI is optional, isolated, and advisory

- **Status:** Accepted. Phase 8 implements it as optional AI analysis of
  incidents ([ADR-015](ADR-015-ai-incident-analysis.md)).
- **Date:** 2026-11-24

## Context

Language models can help summarize incidents and suggest likely causes, but
they are non-deterministic, can be wrong with confidence, may require sending
data to third parties, and add heavy dependencies. Basic diagnostics must be
trustworthy, reproducible, and available offline.

## Decision

1. **Never required.** Every diagnostic capability (rules, correlation,
   hypotheses) works without AI. AI can only add to results.
2. **Isolated behind an adapter.** The API will define a provider interface (a
   port, see [system design](../system-design.md)). Implementations live in
   optional modules; core packages have no AI dependencies, and the SDK never
   contains AI code.
3. **Disabled by default; explicit opt-in.** An operator must enable a provider
   in configuration. Local model providers are preferred; remote providers are a
   separate trust zone ([ADR-004](ADR-004-local-first.md)).
4. **Data minimization.** Only the evidence needed for the task is sent, after
   redaction. Operators can inspect exactly what a provider receives.
5. **Advisory only.** AI output is labeled as AI-generated, must cite the
   evidence (event and finding identifiers) it is based on, and never triggers
   actions, changes configuration, or alters stored evidence.
6. **Deterministic results remain primary.** Rule findings and correlation
   output are always shown independently of any AI interpretation.

## Consequences

**Positive**

- Diagnostics stay reproducible, auditable, and available offline.
- Providers can be swapped or removed without touching the core.
- No privacy surprise: no data reaches a model unless an operator decides so.

**Negative**

- AI features require extra configuration and, for local models, capable
  hardware.
- Maintaining a provider interface costs more than calling one vendor directly.

## Alternatives considered

- **AI-first diagnosis.** Rejected: unverifiable results and an external
  dependency for core functionality.
- **No AI integration at all.** Rejected as a permanent stance: summaries and
  ranking can help operators, provided the safeguards above are kept.
