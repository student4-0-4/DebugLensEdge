"""The offline report of an Incident Capsule: one static HTML page (ADR-014).

The report opens in any browser without a network. It contains no scripts and
loads nothing, all content is escaped as text, and its Content Security Policy
allows nothing but its own inline styles. Times are shown in UTC, so that
readers in different time zones see the same times.
"""

import html
import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

from debuglens_api.anomalies.statistics import parse_assessment
from debuglens_api.capsule.builder import (
    MAX_EVENT_BYTES,
    MAX_EVENTS,
    MAX_FINDINGS,
    CapsuleContent,
    CapsuleEvent,
)
from debuglens_api.correlation.hypotheses import Basis, Hypothesis
from debuglens_api.storage.base import Finding, FindingKind

MAX_REPORT_EVENTS: Final = 1_000
"""Events listed in the report's timeline at most; events.jsonl holds all of them."""

CONTENT_SECURITY_POLICY: Final = (
    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
)

NOTICE: Final = (
    "This capsule contains event content as stored by the installation. Share it only "
    "with people who may see that content."
)

BASIS_LABELS: Final = {
    Basis.DECLARED: "Declared relation",
    Basis.TRACE: "Trace order",
    Basis.TIME: "Time order",
}

BASIS_EXPLANATIONS: Final = {
    Basis.DECLARED: (
        "A hypothesis rule in the rule files says that findings of the first rule can cause "
        "findings of the second, and they occurred in that order."
    ),
    Basis.TRACE: (
        "Events of one trace belong to one operation, so its first warning or worse is a "
        "likely place to start looking."
    ),
    Basis.TIME: (
        "Only the order in time suggests this: a starting point for an investigation, not a "
        "conclusion."
    ),
}

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_SUMMARY_LENGTH: Final = 160

_STYLE: Final = """
body { font: 15px/1.5 system-ui, sans-serif; margin: 0 auto; max-width: 70rem;
       padding: 1.5rem; color: #1a1d24; background: #fff; }
h1 { font-size: 1.6rem; margin-bottom: 0.2rem; }
h2 { font-size: 1.2rem; margin-top: 2rem; border-bottom: 1px solid #d0d4dc; }
h3 { font-size: 1rem; margin: 0.2rem 0; }
table { border-collapse: collapse; width: 100%; font-size: 0.9rem; }
th, td { text-align: left; vertical-align: top; padding: 0.3rem 0.5rem;
         border-bottom: 1px solid #e4e7ec; }
th { background: #f3f5f8; }
code, pre, .id { font-family: ui-monospace, monospace; font-size: 0.85rem; }
pre { background: #f3f5f8; padding: 0.6rem; overflow-x: auto; white-space: pre-wrap;
      word-break: break-word; }
.notice { border: 1px solid #c98a00; background: #fff7e0; padding: 0.6rem 0.8rem; }
.incomplete { border: 1px solid #b42318; background: #fdecea; padding: 0.6rem 0.8rem; }
.muted { color: #5b6270; }
.hypothesis { border: 1px solid #d0d4dc; border-radius: 6px; padding: 0.6rem 0.8rem;
              margin: 0.8rem 0; }
.badge { display: inline-block; border: 1px solid #8a93a3; border-radius: 1rem;
         padding: 0 0.5rem; font-size: 0.8rem; }
"""


def _text(value: object) -> str:
    """Escape a value for HTML text and attributes."""
    return html.escape(str(value), quote=True)


def _time(microseconds: int) -> str:
    return (_EPOCH + timedelta(microseconds=microseconds)).strftime("%Y-%m-%d %H:%M:%S UTC")


def _datetime(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def format_delay(microseconds: int) -> str:
    """A delay in words, rounded to its largest sensible unit, as the dashboard words it."""
    seconds = max(0, round(microseconds / 1_000_000))
    if seconds < 90:  # noqa: PLR2004 (the dashboard's thresholds)
        return _plural(seconds, "second")
    minutes = round(seconds / 60)
    if minutes < 90:  # noqa: PLR2004
        return _plural(minutes, "minute")
    hours = round(minutes / 60)
    if hours < 48:  # noqa: PLR2004
        return _plural(hours, "hour")
    return _plural(round(hours / 24), "day")


def _plural(count: int, unit: str) -> str:
    return f"{count} {unit}" if count == 1 else f"{count} {unit}s"


def join_words(words: Sequence[str]) -> str:
    """`A`, `A and B`, `A, B, and C`."""
    if len(words) <= 2:  # noqa: PLR2004
        return " and ".join(words)
    return f"{', '.join(words[:-1])}, and {words[-1]}"


def describe_hypothesis(hypothesis: Hypothesis, findings: Mapping[str, Finding]) -> tuple[str, str]:
    """A hypothesis's title and statement, worded as the dashboard words them."""
    cause_finding = (
        None if hypothesis.cause_finding_id is None else findings.get(hypothesis.cause_finding_id)
    )
    cause_event = hypothesis.cause_event
    if cause_event is not None:
        cause_at: int | None = cause_event.occurred_at_us
    else:
        cause_at = None if cause_finding is None else cause_finding.first_seen_us
    effects: list[str] = []
    for finding_id in hypothesis.effect_finding_ids:
        effect = findings.get(finding_id)
        if effect is None:
            effects.append("another finding")
            continue
        words = f"{effect.title} on {effect.device_id}"
        if cause_at is not None:
            delay = effect.first_seen_us - cause_at
            words += " at the same time" if delay <= 0 else f" {format_delay(delay)} later"
        effects.append(words)
    then = f"; then {join_words(effects)}" if effects else ""
    if hypothesis.basis is Basis.TRACE:
        trace = "its trace" if hypothesis.trace_id is None else f"trace {hypothesis.trace_id[:8]}…"
        first = (
            "An event" if cause_event is None else f"{cause_event.name} on {cause_event.device_id}"
        )
        evidence = "" if cause_finding is None else f", evidence of {cause_finding.title},"
        return (
            f"First warning or worse in {trace}",
            f"{first}{evidence} was the first event of severity warning or higher in "
            f"{trace}{then}.",
        )
    if cause_finding is not None:
        cause = f"{cause_finding.title} on {cause_finding.device_id}"
    elif cause_event is not None:
        cause = f"{cause_event.name} on {cause_event.device_id}"
    else:
        cause = "A finding"
    statement = f"{cause} came first{then}."
    if hypothesis.basis is Basis.DECLARED:
        relation = hypothesis.relation
        return ("Declared relation" if relation is None else relation.title, statement)
    title = "A finding" if cause_finding is None else cause_finding.title
    return (f"{title} started first", statement)


def summarize(event: Mapping[str, object]) -> str:
    """One line about an event's payload, as the dashboard's event lists show it."""
    payload = event.get("payload")
    data = payload if isinstance(payload, dict) else {}
    kind = event.get("kind")
    if kind == "telemetry":
        metric = data.get("metric") or "value"
        value = data.get("value")
        unit = data.get("unit")
        shown = "?" if isinstance(value, bool) or not isinstance(value, int | float) else value
        return f"{metric} = {shown}" + (f" {unit}" if unit else "")
    if kind == "log":
        message = data.get("message")
        line = message.split("\n", 1)[0] if isinstance(message, str) else ""
        if len(line) > _MAX_SUMMARY_LENGTH:
            return line[: _MAX_SUMMARY_LENGTH - 1] + "…"
        return line
    if kind == "security":
        category = data.get("category") or "security"
        action = data.get("action") or "action"
        outcome = data.get("outcome") or "unknown"
        return f"{category}: {action} ({outcome})"
    return ""


def _document(event: CapsuleEvent) -> dict[str, object]:
    data: object = json.loads(event.stored.document)
    return data if isinstance(data, dict) else {}


def _event_row(event: CapsuleEvent, titles: Mapping[str, str]) -> str:
    document = _document(event)
    source = document.get("source")
    device = source.get("device_id", "") if isinstance(source, dict) else ""
    evidence = join_words([titles.get(finding_id, "a finding") for finding_id in event.finding_ids])
    return (
        "<tr>"
        f"<td>{_text(_time(event.stored.position.occurred_at_us))}</td>"
        f'<td class="id">{_text(device)}</td>'
        f"<td>{_text(document.get('kind', ''))}</td>"
        f"<td>{_text(document.get('severity', ''))}</td>"
        f'<td class="id">{_text(document.get("name", ""))}</td>'
        f"<td>{_text(summarize(document))}</td>"
        f"<td>{_text(evidence)}</td>"
        "</tr>"
    )


def _events_table(rows: Iterable[str], caption: str) -> str:
    return (
        f'<table><caption class="muted">{_text(caption)}</caption>'
        "<thead><tr><th>Occurred</th><th>Device</th><th>Kind</th><th>Severity</th>"
        "<th>Event</th><th>Summary</th><th>Evidence of</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _completeness(content: CapsuleContent) -> str:
    if content.complete:
        return (
            "<p>The capsule is complete: it holds every finding of the incident, every stored "
            "evidence event of them, and the stored events of its traces around it.</p>"
        )
    parts: list[str] = []
    if content.omitted_findings:
        parts.append(f"{content.omitted_findings} findings of the incident")
    if content.omitted_evidence:
        parts.append(f"{content.omitted_evidence} stored evidence events of its findings")
    if content.trace_events_cut:
        parts.append("possibly some stored events of its traces")
    limits = (
        f"at most {MAX_FINDINGS:,} findings, {MAX_EVENTS:,} events, and "
        f"{MAX_EVENT_BYTES // (1024 * 1024)} MiB of event documents"
    )
    return (
        f'<p class="incomplete"><strong>Incomplete.</strong> The limits ({_text(limits)}) left '
        f"out {_text(join_words(parts))}. They are still in the installation unless they have "
        "been deleted since.</p>"
    )


def _hypothesis_section(
    content: CapsuleContent, findings: Mapping[str, Finding], titles: Mapping[str, str]
) -> str:
    if not content.hypotheses:
        return (
            "<p>No hypotheses: nothing relates these findings by a declared relation, a trace, "
            "or their order in time.</p>"
        )
    by_id = {event.stored.position.event_id: event for event in content.events}
    items: list[str] = []
    for rank, hypothesis in enumerate(content.hypotheses, start=1):
        title, statement = describe_hypothesis(hypothesis, findings)
        relation = hypothesis.relation
        cited = [by_id[event_id] for event_id in hypothesis.evidence_event_ids if event_id in by_id]
        missing = len(hypothesis.evidence_event_ids) - len(cited)
        parts = [
            f'<div class="hypothesis"><p><span class="badge">{_text(rank)}. '
            f"{_text(BASIS_LABELS[hypothesis.basis])}</span></p>",
            f"<h3>{_text(title)}</h3>",
            f"<p>{_text(statement)}</p>",
        ]
        if relation is not None and relation.description:
            parts.append(f'<p class="muted">{_text(relation.description)}</p>')
        explanation = BASIS_EXPLANATIONS[hypothesis.basis]
        if relation is not None:
            explanation += f" Hypothesis rule {relation.rule_id}."
        parts.append(f'<p class="muted">{_text(explanation)}</p>')
        if cited:
            parts.append(_events_table((_event_row(e, titles) for e in cited), "Cited events"))
            parts.extend(
                f"<details><summary>JSON of {_text(event.stored.position.event_id)}</summary>"
                f"<pre>{_text(json.dumps(_document(event), indent=2, ensure_ascii=False))}</pre>"
                "</details>"
                for event in cited
            )
        if missing:
            parts.append(
                f'<p class="muted">{_text(missing)} cited events are not in the capsule '
                "(no longer stored, or left out by the limits).</p>"
            )
        parts.append("</div>")
        items.append("".join(parts))
    return "".join(items)


def _findings_table(content: CapsuleContent) -> str:
    in_capsule: dict[str, int] = {}
    for event in content.events:
        for finding_id in event.finding_ids:
            in_capsule[finding_id] = in_capsule.get(finding_id, 0) + 1
    rows = "".join(
        "<tr>"
        f"<td>{_text(finding.title)}{_kind_note(finding)}</td>"
        f'<td class="id">{_text(finding.rule_id)}</td>'
        f"<td>{_text(finding.severity.value)}</td>"
        f'<td class="id">{_text(finding.device_id)}</td>'
        f"<td>{_text(_time(finding.first_seen_us))}</td>"
        f"<td>{_text(_time(finding.last_seen_us))}</td>"
        f"<td>{_text(in_capsule.get(finding.finding_id, 0))} of {_text(finding.event_count)}</td>"
        "</tr>"
        for finding in content.findings
    )
    return (
        "<table><thead><tr><th>Finding</th><th>Rule</th><th>Severity</th><th>Device</th>"
        "<th>First evidence</th><th>Latest evidence</th><th>Evidence in the capsule</th>"
        f"</tr></thead><tbody>{rows}</tbody></table>"
    )


def _kind_note(finding: Finding) -> str:
    if finding.kind is FindingKind.ANOMALY:
        return ' <span class="muted">(statistical anomaly)</span>'
    return ""


def _anomaly_section(content: CapsuleContent) -> str:
    """Why each anomaly finding's readings are anomalous, with their numbers."""
    parts: list[str] = []
    units = {event.stored.position.event_id: _unit(_document(event)) for event in content.events}
    for finding in content.findings:
        stored = content.assessments.get(finding.finding_id)
        if finding.kind is not FindingKind.ANOMALY or not stored:
            continue
        items = []
        for event_id, document in sorted(stored.items()):
            assessment = parse_assessment(document)
            if assessment is not None:
                explanation = assessment.explanation(units.get(event_id))
                items.append(
                    f'<li><span class="id">{_text(event_id)}</span>: {_text(explanation)}</li>'
                )
        parts.append(
            f"<h3>{_text(finding.title)} on {_text(finding.device_id)}</h3>"
            f"<ul>{''.join(items)}</ul>"
        )
    if not parts:
        return ""
    return (
        "<h2>Anomalous readings</h2>"
        '<p class="muted">Statistical deviations from each device\'s own baseline: evidence to '
        "examine, not a security detection on their own.</p>" + "".join(parts)
    )


def _unit(document: Mapping[str, object]) -> str | None:
    payload = document.get("payload")
    unit = payload.get("unit") if isinstance(payload, dict) else None
    return unit if isinstance(unit, str) else None


def _rules_section(content: CapsuleContent) -> str:
    parts: list[str] = []
    for rule in content.rules:
        conditions = "".join(
            f"<li><code>{_text(condition.field)} {_text(condition.operator.value)} "
            f"{_text(json.dumps(condition.value, ensure_ascii=False))}</code></li>"
            for condition in rule.conditions
        )
        trigger = (
            "every matching event"
            if rule.threshold == 1
            else f"{rule.threshold} matching events of one device"
        )
        parts.append(
            f'<h3>{_text(rule.title)} <span class="id muted">{_text(rule.rule_id)}</span></h3>'
            f"<p>Severity {_text(rule.severity.value)}; {_text(trigger)} within "
            f"{_text(rule.window_seconds)} seconds; from {_text(rule.source)}"
            f"{'' if rule.enabled else '; disabled'}.</p>"
            f"<ul>{conditions}</ul>"
        )
    parts.extend(
        f'<h3>{_text(relation.title)} <span class="id muted">{_text(relation.rule_id)}'
        "</span></h3>"
        f"<p>Cause <code>{_text(relation.cause)}</code>, effect "
        f"<code>{_text(relation.effect)}</code>, at most {_text(relation.max_delay_seconds)}"
        f" seconds later{'' if relation.same_device else ', on any device'}; from "
        f"{_text(relation.source)}.</p>"
        for relation in content.hypothesis_rules
    )
    parts.extend(
        f'<h3>{_text(detector.title)} <span class="id muted">{_text(detector.rule_id)}'
        "</span></h3>"
        f"<p>Anomaly detector, severity {_text(detector.severity.value)}: metric "
        f"<code>{_text(detector.metric)}</code>, method {_text(detector.method.value)}, "
        f"baseline of {_text(detector.baseline_samples)} readings per device (at least "
        f"{_text(detector.min_samples)}), threshold {_text(f'{detector.threshold:g}')}; from "
        f"{_text(detector.source)}{'' if detector.enabled else '; disabled'}.</p>"
        for detector in content.anomaly_detectors
    )
    if content.missing_rule_ids:
        parts.append(
            f'<p class="muted">No longer loaded when the capsule was exported: '
            f"{_text(', '.join(content.missing_rule_ids))}.</p>"
        )
    return "".join(parts) or "<p>No rule definitions.</p>"


def headline(content: CapsuleContent) -> str:
    """The incident's name: its findings' titles, earliest first."""
    titles = list(content.incident.titles)
    shown = join_words(titles) or "Incident"
    if titles and content.incident.finding_count > len(titles):
        return f"{shown}, {content.incident.finding_count} findings in all"
    return shown


def render_report(content: CapsuleContent, *, producer_version: str) -> str:
    """The capsule's report.html."""
    incident = content.incident
    findings = {finding.finding_id: finding for finding in content.findings}
    titles = {finding.finding_id: finding.title for finding in content.findings}
    shown_events = content.events[:MAX_REPORT_EVENTS]
    more = len(content.events) - len(shown_events)
    timeline_caption = (
        f"{len(content.events)} events, oldest first"
        if not more
        else f"The first {len(shown_events)} of {len(content.events)} events, oldest first; "
        "events.jsonl holds all of them"
    )
    devices = ", ".join(incident.device_ids)
    if incident.device_count > len(incident.device_ids):
        devices += f", and {incident.device_count - len(incident.device_ids)} more"
    summary = (
        "<table><tbody>"
        f'<tr><th>Incident</th><td class="id">{_text(incident.incident_id)}</td></tr>'
        f"<tr><th>Severity</th><td>{_text(incident.severity.value)}</td></tr>"
        f'<tr><th>Devices</th><td class="id">{_text(devices)}</td></tr>'
        f"<tr><th>First evidence</th><td>{_text(_time(incident.first_seen_us))}</td></tr>"
        f"<tr><th>Latest evidence</th><td>{_text(_time(incident.last_seen_us))}</td></tr>"
        f"<tr><th>Findings</th><td>{_text(incident.finding_count)}</td></tr>"
        f'<tr><th>Traces</th><td class="id">{_text(", ".join(content.trace_ids) or "none")}'
        "</td></tr>"
        "</tbody></table>"
    )
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{_text(CONTENT_SECURITY_POLICY)}">'
        '<meta name="referrer" content="no-referrer">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Incident Capsule: {_text(headline(content))}</title>"
        f"<style>{_STYLE}</style></head><body>"
        f'<header><p class="muted">DebugLens Edge Incident Capsule</p>'
        f"<h1>{_text(headline(content))}</h1>"
        f'<p class="muted">Exported {_text(_datetime(content.exported_at))} by operator '
        f"{_text(content.exported_by)} with debuglens-api {_text(producer_version)}.</p>"
        f'<p class="notice">{_text(NOTICE)}</p>'
        f"{_completeness(content)}</header>"
        f"<main><h2>Summary</h2>{summary}"
        '<h2>Hypotheses</h2><p class="muted">Where the incident may have started, strongest '
        "first. Each one cites the events it rests on; none is a verdict.</p>"
        f"{_hypothesis_section(content, findings, titles)}"
        f"<h2>Findings</h2>{_findings_table(content)}"
        f"{_anomaly_section(content)}"
        '<h2>Events</h2><p class="muted">Evidence events and the stored events of the '
        "incident's traces, as stored. The full events are in events.jsonl.</p>"
        f"{_events_table((_event_row(e, titles) for e in shown_events), timeline_caption)}"
        f"<h2>Rules</h2>{_rules_section(content)}"
        "<h2>About this capsule</h2><p>The files of this capsule are capsule.json (the "
        "manifest), incident.json, events.jsonl, rules.json, this report, and SHA256SUMS. To "
        "check that none was changed, run <code>sha256sum -c SHA256SUMS</code> in the "
        "capsule's folder, or compare <code>Get-FileHash</code> with SHA256SUMS in PowerShell. "
        "Matching checksums show that the files are as exported; they do not prove who "
        "exported them.</p></main></body></html>\n"
    )
