# ADR-012: Declarative detection rules and findings

- **Status:** Accepted
- **Date:** 2026-11-25

## Context

The installation stores evidence from devices (ADR-008, ADR-011) and shows it
to operators (ADR-010), but leaves every judgment to them. The evidence
pipeline ([ADR-006](ADR-006-data-flow.md)) puts deterministic rules after
storage: they turn events into findings, which later phases correlate into
incident hypotheses. Rules must stay data, never code
([security baseline](../../security/baseline.md)), and must run locally
without any external service. Phase 5 adds them.

## Decision

### 1. Rules are TOML files on the API host

- Rules live in `*.toml` files in the directory named by
  `DEBUGLENS_API_RULES_DIR`. Each file holds `format_version = 1` and one or
  more `[[rules]]` tables. The files are read with the standard library's
  `tomllib`: no new dependency, comments allowed, nothing executed.
- The rule format version 1 is a versioned contract like the event contract:
  `schemas/rules-v1.schema.json` describes it, the API's loader is the
  reference implementation, and contract tests keep the two in agreement.
- The API loads the files at startup and refuses to start if one is invalid,
  as with invalid settings. `debuglens-api rules check [DIRECTORY]` validates
  files beforehand and lists their rules. Changes apply when the API restarts.
- The repository ships example rules in `examples/rules/`; none is active by
  default. Nothing is detected until an operator chooses rules.

### 2. What a rule can express

- Conditions on a fixed set of event fields (kind, name, severity, device,
  component, the telemetry metric, value, and unit, the log message, logger,
  and exception type, the security category, action, outcome, actor, and
  target) and on attributes. An event matches when all conditions hold.
- Operators: `equals`, `one_of`, `none_of`, `contains`, `starts_with`, and,
  for numbers and severities, `above`, `at_least`, `below`, `at_most`. A
  condition on a value the event does not have never holds, and values of
  different types never compare equal.
- No regular expressions: rules match untrusted event text, and a backtracking
  pattern could make matching slow on purpose-built input.
- A `threshold` of matching events from one device within `window_seconds`
  (by `occurred_at`) turns repeated events, such as failed logins, into one
  finding.

### 3. Evaluation in the background

- Ingestion queues every newly stored event in the same transaction. A task in
  the API evaluates queued events in batches of 100, one transaction per batch,
  shortly after they arrive; ingestion never waits for rules, and a rule
  problem cannot make ingestion fail.
- Every match is recorded (rule, event, device, occurrence time). Thresholds
  are counted from these records, which makes them exact and independent of
  the order in which events arrive.
- A finding groups one rule's matches on one device: a match within the window
  of an existing finding joins it; otherwise, once the threshold is reached
  within one window, the matches become a new finding. Findings record the
  rule's title and severity at creation, so they stay readable if the rule
  changes.
- Only one evaluator works at a time: SQLite serializes writers, and on
  PostgreSQL an advisory lock does so across API processes. A failed batch is
  rolled back, stays queued, and is retried after a pause.
- Rules apply to events stored after they were loaded. Adding or changing a
  rule does not evaluate stored events again.

### 4. Findings are read-only and advisory

- Operators read rules and findings over the query API (`GET /api/v1/rules`,
  `GET /api/v1/findings`, `GET /api/v1/findings/{finding_id}`) and in the
  dashboard. Findings cannot be acknowledged, closed, or deleted over HTTP until
  operator roles and an audit log exist.
- Findings are advice for people. They trigger no action on devices and no
  remediation.
- Findings reference their evidence events. Deleting events (retention, or a
  device's deletion) removes them from the evidence; deleting a device also
  deletes its findings.

### 5. Storage

Schema version 3 (SQLite) and version 2 (PostgreSQL) add the evaluation
queue, the matches, and the findings, with cascading deletes from events.
Events stored before the upgrade are not evaluated.

## Consequences

**Positive**

- Operators get deterministic, explainable findings that cite their evidence,
  without sending data anywhere.
- Rules are reviewable text files that can be versioned with the
  installation's configuration and checked before they are deployed.
- Ingestion latency does not depend on the number or the cost of rules.

**Negative**

- Changing rules needs access to the API host and a restart.
- Findings appear a few seconds after their events, not at once.
- Rules without regular expressions cannot express some text patterns; text
  operators (`contains`, `starts_with`) cover common cases.
- Matches below a threshold are kept until their events are deleted, and
  findings have no retention of their own yet.
- New or changed rules do not look back at stored events.

## Alternatives considered

- **YAML rule files (for example Sigma).** Rejected for now: a YAML parser is a
  new dependency with known parsing pitfalls, and Sigma's field model is built
  for log sources rather than this event contract.
- **Rules as code (Python plugins).** Rejected: imported content and
  configuration must never be executed.
- **Regular expressions with timeouts.** Rejected: Python's `re` has no timeout,
  and safe engines would add a dependency.
- **Evaluating rules during ingestion.** Rejected: every batch would pay for
  every rule, and a rule problem could make ingestion fail.
- **Managing rules over HTTP.** Deferred until operator roles and an audit log
  exist.
