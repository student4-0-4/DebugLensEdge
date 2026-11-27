"""Detection rules: declarative rule files that turn stored events into findings (ADR-012).

:mod:`debuglens_api.rules.model` defines rules and how they match events, and
the hypothesis rules that declare which findings can cause others (ADR-013);
:mod:`debuglens_api.rules.loader` reads rule files, and
:mod:`debuglens_api.rules.engine` evaluates newly stored events and records
findings through the storage ports.
"""
