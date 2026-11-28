"""Statistical anomaly detection on telemetry readings (ADR-019).

Anomaly detectors are data in the rule files (``[[anomalies]]`` tables). Each
one watches one metric and keeps a baseline per device: the device's most
recent readings of that metric. A new reading is compared with the baseline
by a robust method (rolling median and median absolute deviation) or an
exponentially weighted one (EWMA), and is anomalous when it deviates by more
than the detector's threshold. Anomalous readings become findings of kind
``anomaly``, with the numbers that led to the verdict.

- :mod:`debuglens_api.anomalies.model`: detectors as loaded from rule files;
- :mod:`debuglens_api.anomalies.statistics`: the methods, as pure functions;
- :mod:`debuglens_api.anomalies.engine`: evaluating stored readings, as part
  of each step of rule evaluation.

Detection is deterministic and explains every verdict with numbers; it never
states probabilities and involves no AI.
"""
