"""Writing an Incident Capsule: the ZIP file with its documents and checksums (ADR-014).

The ZIP holds one folder, ``debuglens-capsule-<incident-id>``, with the
manifest (``capsule.json``), ``incident.json``, ``events.jsonl``,
``rules.json``, ``report.html``, and ``SHA256SUMS``. The JSON documents follow
the capsule format version 1 (``schemas/capsule-v1.schema.json``); events are
written exactly as stored.
"""

import hashlib
import json
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import IO, Final

from debuglens_api.anomalies.model import Method
from debuglens_api.capsule.builder import (
    MAX_EVENT_BYTES,
    MAX_EVENTS,
    MAX_FINDINGS,
    CapsuleContent,
    CapsuleEvent,
)
from debuglens_api.capsule.report import NOTICE, render_report
from debuglens_api.correlation.hypotheses import Hypothesis
from debuglens_api.storage.base import EventSnapshot, Finding, FindingKind

FORMAT: Final = "debuglens-incident-capsule"
FORMAT_VERSION: Final = 1
PRODUCER: Final = "debuglens-api"
MEDIA_TYPE: Final = "application/zip"

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class CapsuleFile:
    """A file of a capsule's folder."""

    path: str
    data: bytes
    media_type: str

    @property
    def sha256(self) -> str:
        """The file's SHA-256 digest, as lowercase hex."""
        return hashlib.sha256(self.data).hexdigest()


def file_name(incident_id: str) -> str:
    """The capsule's file name (and folder name, without ``.zip``)."""
    return f"debuglens-capsule-{incident_id}.zip"


def _timestamp(value: datetime) -> str:
    """RFC 3339 in UTC, as the HTTP API writes times."""
    text = value.astimezone(UTC).isoformat()
    return text.removesuffix("+00:00") + "Z"


def _time(microseconds: int) -> str:
    return _timestamp(_EPOCH + timedelta(microseconds=microseconds))


def _json(document: object) -> bytes:
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _finding(finding: Finding, assessments: Mapping[str, str]) -> dict[str, object]:
    document: dict[str, object] = {
        "finding_id": finding.finding_id,
        "kind": finding.kind.value,
        "rule_id": finding.rule_id,
        "title": finding.title,
        "severity": finding.severity.value,
        "device_id": finding.device_id,
        "first_seen_at": _time(finding.first_seen_us),
        "last_seen_at": _time(finding.last_seen_us),
        "event_count": finding.event_count,
        "created_at": _timestamp(finding.created_at),
        "updated_at": _timestamp(finding.updated_at),
    }
    if finding.kind is FindingKind.ANOMALY:
        document["assessments"] = [
            {"event_id": event_id, **json.loads(stored)}
            for event_id, stored in sorted(assessments.items())
        ]
    return document


def _snapshot(event: EventSnapshot | None) -> dict[str, object] | None:
    if event is None:
        return None
    return {
        "event_id": event.event_id,
        "device_id": event.device_id,
        "kind": event.kind.value,
        "name": event.name,
        "severity": event.severity.value,
        "occurred_at": _time(event.occurred_at_us),
    }


def _hypothesis(rank: int, hypothesis: Hypothesis) -> dict[str, object]:
    relation = hypothesis.relation
    return {
        "rank": rank,
        "basis": hypothesis.basis.value,
        "relation": None
        if relation is None
        else {
            "rule_id": relation.rule_id,
            "title": relation.title,
            "description": relation.description,
        },
        "trace_id": hypothesis.trace_id,
        "cause_finding_id": hypothesis.cause_finding_id,
        "cause_event": _snapshot(hypothesis.cause_event),
        "effect_finding_ids": list(hypothesis.effect_finding_ids),
        "evidence_event_ids": list(hypothesis.evidence_event_ids),
    }


def incident_document(content: CapsuleContent) -> dict[str, object]:
    """``incident.json``: the incident, its findings, hypotheses, and trace ids."""
    incident = content.incident
    return {
        "incident": {
            "incident_id": incident.incident_id,
            "severity": incident.severity.value,
            "first_seen_at": _time(incident.first_seen_us),
            "last_seen_at": _time(incident.last_seen_us),
            "finding_count": incident.finding_count,
            "device_ids": list(incident.device_ids),
            "device_count": incident.device_count,
            "titles": list(incident.titles),
            "hypothesis_count": incident.hypothesis_count,
            "created_at": _timestamp(incident.created_at),
            "updated_at": _timestamp(incident.updated_at),
        },
        "findings": [
            _finding(finding, content.assessments.get(finding.finding_id, {}))
            for finding in content.findings
        ],
        "hypotheses": [
            _hypothesis(rank, hypothesis)
            for rank, hypothesis in enumerate(content.hypotheses, start=1)
        ],
        "trace_ids": list(content.trace_ids),
    }


def rules_document(content: CapsuleContent) -> dict[str, object]:
    """``rules.json``: the definitions of the rules and hypothesis rules involved."""
    return {
        "rules": [
            {
                "rule_id": rule.rule_id,
                "title": rule.title,
                "description": rule.description,
                "severity": rule.severity.value,
                "enabled": rule.enabled,
                "threshold": rule.threshold,
                "window_seconds": rule.window_seconds,
                "source": rule.source,
                "conditions": [
                    {
                        "field": condition.field,
                        "operator": condition.operator.value,
                        "value": list(condition.value)
                        if isinstance(condition.value, tuple)
                        else condition.value,
                    }
                    for condition in rule.conditions
                ],
            }
            for rule in content.rules
        ],
        "hypothesis_rules": [
            {
                "rule_id": relation.rule_id,
                "title": relation.title,
                "description": relation.description,
                "cause_rule_id": relation.cause,
                "effect_rule_id": relation.effect,
                "max_delay_seconds": relation.max_delay_seconds,
                "same_device": relation.same_device,
                "source": relation.source,
            }
            for relation in content.hypothesis_rules
        ],
        "missing_rule_ids": list(content.missing_rule_ids),
        "anomaly_detectors": [
            {
                "rule_id": detector.rule_id,
                "title": detector.title,
                "description": detector.description,
                "severity": detector.severity.value,
                "enabled": detector.enabled,
                "metric": detector.metric,
                "unit": detector.unit,
                "name": detector.name,
                "component": detector.component,
                "method": detector.method.value,
                "baseline_samples": detector.baseline_samples,
                "min_samples": detector.min_samples,
                "threshold": detector.threshold,
                "direction": detector.direction.value,
                "min_deviation": detector.min_deviation,
                "alpha": detector.alpha if detector.method is Method.EWMA else None,
                "max_age_seconds": detector.max_age_seconds,
                "window_seconds": detector.window_seconds,
                "source": detector.source,
            }
            for detector in content.anomaly_detectors
        ],
    }


def _event_line(event: CapsuleEvent) -> bytes:
    """One line of ``events.jsonl``; the stored document is embedded byte for byte."""
    received = json.dumps(_timestamp(event.stored.received_at))
    finding_ids = json.dumps(list(event.finding_ids))
    line = (
        f'{{"received_at":{received},"event":{event.stored.document},"finding_ids":{finding_ids}}}'
    )
    return (line + "\n").encode("utf-8")


def manifest_document(
    content: CapsuleContent, files: list[CapsuleFile], producer_version: str
) -> dict[str, object]:
    """``capsule.json``: what the capsule holds, its limits, and its files' digests."""
    evidence = content.evidence_event_count
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "incident_id": content.incident.incident_id,
        "exported_at": _timestamp(content.exported_at),
        "exported_by": content.exported_by,
        "producer": {"name": PRODUCER, "version": producer_version},
        "complete": content.complete,
        "contents": {
            "findings": len(content.findings),
            "hypotheses": len(content.hypotheses),
            "events": len(content.events),
            "evidence_events": evidence,
            "trace_events": len(content.events) - evidence,
        },
        "omitted": {
            "findings": content.omitted_findings,
            "evidence_events": content.omitted_evidence,
            "trace_events": content.trace_events_cut,
        },
        "limits": {
            "findings": MAX_FINDINGS,
            "events": MAX_EVENTS,
            "event_bytes": MAX_EVENT_BYTES,
        },
        "files": [
            {
                "path": file.path,
                "sha256": file.sha256,
                "bytes": len(file.data),
                "media_type": file.media_type,
            }
            for file in files
        ],
        "notice": NOTICE,
    }


def capsule_files(content: CapsuleContent, *, producer_version: str) -> list[CapsuleFile]:
    """Every file of the capsule's folder, the manifest first and the checksums last."""
    documents = [
        CapsuleFile("incident.json", _json(incident_document(content)), "application/json"),
        CapsuleFile(
            "events.jsonl",
            b"".join(_event_line(event) for event in content.events),
            "application/x-ndjson",
        ),
        CapsuleFile("rules.json", _json(rules_document(content)), "application/json"),
        CapsuleFile(
            "report.html",
            render_report(content, producer_version=producer_version).encode("utf-8"),
            "text/html",
        ),
    ]
    manifest = CapsuleFile(
        "capsule.json",
        _json(manifest_document(content, documents, producer_version)),
        "application/json",
    )
    sums = "".join(f"{file.sha256}  {file.path}\n" for file in [manifest, *documents])
    return [manifest, *documents, CapsuleFile("SHA256SUMS", sums.encode("ascii"), "text/plain")]


def write_capsule(content: CapsuleContent, target: IO[bytes], *, producer_version: str) -> None:
    """Write the capsule as a ZIP file to ``target``."""
    folder = file_name(content.incident.incident_id).removesuffix(".zip")
    stamp = content.exported_at.astimezone(UTC)
    date_time = (stamp.year, stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file in capsule_files(content, producer_version=producer_version):
            info = zipfile.ZipInfo(f"{folder}/{file.path}", date_time=date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, file.data)
