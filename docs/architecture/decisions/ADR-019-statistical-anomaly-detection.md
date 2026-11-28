# ADR-019: Statistical anomaly detection on telemetry

- **Status:** Accepted (implemented in Phase 11)
- **Date:** 2026-11-28

## Context

Detection rules ([ADR-012](ADR-012-detection-rules.md)) find what an operator
can describe in advance: a temperature above 85 °C, five failed logins within
five minutes. Many faults show up first as a reading that is unusual *for this
device*: a sensor that normally reads 21 °C reports 29 °C, a gateway whose CPU
idles at 10 % sits at 60 %. A fixed threshold that suits one device is wrong
for the next, and writing one rule per device does not scale.

DebugLens is local-first and deterministic: findings cite their evidence,
hypotheses carry no numeric confidence ([ADR-013](ADR-013-correlation-and-hypotheses.md)),
and AI is optional and advisory ([ADR-005](ADR-005-optional-ai.md)). A detector
for unusual readings has to fit these principles: explainable with numbers,
reproducible, cheap, and never presented as a probability or as a security
verdict.

## Decision

### 1. Detectors are data in the rule files

An `[[anomalies]]` table in a rule file (rule format v1, an additive change)
declares a detector: the telemetry metric it watches (optionally also a unit,
an event name, and a source component), its method, its baseline, its
threshold, and the severity of its findings. Detectors share the namespace of
ids with rules and hypothesis rules, so hypothesis rules can name a detector
as a cause or an effect. `debuglens-api rules check` validates them, and
`enabled = false` lists a detector without evaluating it.

### 2. Per-device baselines and two robust methods

Each detector keeps a baseline per device: the `baseline_samples` latest
readings of its metric on that device that occurred before the new reading
(and within `max_age_seconds`, when set). A new reading is compared with it:

- `mad` (default): the center is the median and the scale is 1.4826 times the
  median absolute deviation (MAD), an estimate of the standard deviation that
  ignores outliers. When more than half of the readings are equal the MAD is
  zero; the scale is then 1.2533 times the mean absolute deviation.
- `ewma`: the center is the exponentially weighted moving average and the
  scale the exponentially weighted standard deviation, with smoothing factor
  `alpha` (default 0.1); it follows recent readings more closely.

The score is the deviation from the center in units of the scale. A reading is
anomalous when the score exceeds `threshold` (default 3.5) on a watched side
(`direction`: above, below, or both) and the deviation exceeds `min_deviation`.
When every baseline reading is equal the scale is zero: any deviation beyond
`min_deviation` is anomalous, and there is no score.

- **Cold start:** until a device has `min_samples` readings (default 20), its
  readings only build the baseline; no verdict is made.
- **Order:** readings are ordered by `occurred_at`, so a late reading is
  compared with the readings that occurred before it.
- **Adaptation:** anomalous readings stay in the baseline, so a lasting change
  becomes the new normal once it fills enough of the baseline (half of it for
  `mad`); the shift itself is reported.

### 3. Evaluated with the rules, stored next to them

Each step of rule evaluation also assesses the telemetry readings of the
events it takes from the queue (`debuglens_api/anomalies/`): the statistics
are pure functions, and the step records each reading and its assessment in
a `metric_samples` table, in the same transaction. Readings are deleted with
their events (retention, device deletion). Anomalous readings become findings
through the same grouping as rule matches, with a threshold of one: anomalies
of one device closer than `window_seconds` form one finding.

### 4. Findings say what they are, with numbers, and never more than a warning

- Findings have a `kind`: `rule` or `anomaly`. The API, the dashboard, and
  Incident Capsules label anomaly findings as statistical anomalies.
- Each evidence reading of an anomaly finding carries its assessment: the
  method, the reading, the center, the scale, the deviation, the score, the
  threshold, the number of baseline readings, and an explanation in words.
  Scores are deviations in units of the baseline's scale; no probability or
  percentage is ever stated.
- A detector's severity is `info`, `notice` (default), or `warning`. A
  deviation alone is never an `error` or `critical` finding, so anomalies
  never outrank rules that recognize failures or security events, and they
  are never presented as security detections.
- Anomaly findings take part in correlation like rule findings; a hypothesis
  rule can relate a detector to a rule.

## Consequences

**Positive**

- Unusual readings are found without a threshold per device, and every
  verdict can be checked by hand from the numbers shown with it.
- No new dependency, no model, no network: the same input always gives the
  same verdict.

**Negative**

- Every reading of a watched metric costs a bounded query of at most
  `baseline_samples` earlier readings and one more stored row.
- Statistical methods have false positives: noisy metrics need a higher
  `threshold` or a `min_deviation`, and a lasting change is reported before it
  becomes the new normal.
- Assessments are kept as they were made; a reading that arrives late does not
  change the verdicts of the readings after it.

## Alternatives considered

- **Machine-learned models.** Rejected: opaque verdicts, training data, and
  dependencies, against the deterministic, explainable design.
- **Mean and standard deviation (z-scores).** Rejected as the default: a single
  outlier inflates the standard deviation and hides the next one; the median
  and MAD resist that.
- **Probabilities or confidence percentages.** Rejected: they would suggest a
  precision the methods do not have (ADR-013 keeps hypotheses free of numeric
  confidence for the same reason).
- **Excluding anomalous readings from the baseline.** Rejected: a sensor moved
  to a warmer room would be anomalous forever.
