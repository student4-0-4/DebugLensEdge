"""The capsule format version 1: the JSON Schema and the API's writer must agree (ADR-014)."""

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from debuglens import Correlation, Event, EventKind, LogPayload, Severity, Source
from debuglens_api.capsule import writer
from debuglens_api.capsule.builder import CapsuleContent, CapsuleEvent
from debuglens_api.correlation.hypotheses import Basis, Hypothesis, Relation
from debuglens_api.rules.model import Condition, HypothesisRule, Operator, Rule
from debuglens_api.storage.base import (
    EventPosition,
    EventSnapshot,
    Finding,
    Incident,
    StoredEvent,
    microseconds_since_epoch,
)

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
SCHEMA: dict[str, Any] = json.loads(
    (REPOSITORY_ROOT / "schemas" / "capsule-v1.schema.json").read_text(encoding="utf-8")
)
EVENT_SCHEMA: dict[str, Any] = json.loads(
    (REPOSITORY_ROOT / "schemas" / "event-v1.schema.json").read_text(encoding="utf-8")
)
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
INCIDENT_ID = "01a21de8-9f1d-7b3f-a72f-355f20345cad"
FINDING_ID = "01a21de8-9f1a-7f34-9a97-0e46cfd24ccb"


def validator(definition: str | None = None) -> Draft202012Validator:
    """A validator for the manifest, or for one of the schema's definitions."""
    if definition is None:
        return Draft202012Validator(SCHEMA)
    return Draft202012Validator(
        {"$schema": SCHEMA["$schema"], "$defs": SCHEMA["$defs"], "$ref": f"#/$defs/{definition}"}
    )


def content() -> CapsuleContent:
    """A capsule's content with one finding, one hypothesis, and two events."""
    events = [
        Event(
            name=name,
            source=Source(device_id="gateway-01"),
            payload=LogPayload(message=message),
            severity=severity,
            occurred_at=NOW + timedelta(seconds=seconds),
            correlation=Correlation(trace_id=TRACE),
        )
        for name, message, severity, seconds in (
            ("fan.stalled", "Fan stalled", Severity.WARNING, 0),
            ("app.io_error", "I/O error", Severity.ERROR, 60.25),
        )
    ]
    stored = [
        StoredEvent(
            document=event.to_json(),
            received_at=NOW + timedelta(minutes=5),
            position=EventPosition(
                microseconds_since_epoch(event.occurred_at), str(event.event_id)
            ),
        )
        for event in events
    ]
    first, second = stored
    finding = Finding(
        finding_id=FINDING_ID,
        rule_id="app.errors",
        title="Application errors",
        severity=Severity.ERROR,
        device_id="gateway-01",
        first_seen_us=second.position.occurred_at_us,
        last_seen_us=second.position.occurred_at_us,
        event_count=1,
        created_at=NOW + timedelta(minutes=6),
        updated_at=NOW + timedelta(minutes=6),
    )
    hypothesis = Hypothesis(
        basis=Basis.TRACE,
        cause_finding_id=None,
        cause_event=EventSnapshot(
            event_id=first.position.event_id,
            device_id="gateway-01",
            kind=EventKind.LOG,
            name="fan.stalled",
            severity=Severity.WARNING,
            occurred_at_us=first.position.occurred_at_us,
        ),
        effect_finding_ids=(FINDING_ID,),
        evidence_event_ids=(first.position.event_id, second.position.event_id),
        trace_id=TRACE,
    )
    declared = Hypothesis(
        basis=Basis.DECLARED,
        cause_finding_id=FINDING_ID,
        cause_event=None,
        effect_finding_ids=(),
        evidence_event_ids=(),
        relation=Relation("x.relation", "A relation", None),
    )
    return CapsuleContent(
        incident=Incident(
            incident_id=INCIDENT_ID,
            severity=Severity.ERROR,
            first_seen_us=finding.first_seen_us,
            last_seen_us=finding.last_seen_us,
            finding_count=1,
            device_ids=("gateway-01",),
            device_count=1,
            titles=("Application errors",),
            hypothesis_count=2,
            created_at=NOW + timedelta(minutes=6),
            updated_at=NOW + timedelta(minutes=6),
        ),
        findings=(finding,),
        hypotheses=(hypothesis, declared),
        events=(CapsuleEvent(first, ()), CapsuleEvent(second, (FINDING_ID,))),
        trace_ids=(TRACE,),
        rules=(
            Rule(
                rule_id="app.errors",
                title="Application errors",
                severity=Severity.ERROR,
                conditions=(
                    Condition("kind", Operator.EQUALS, "log"),
                    Condition("name", Operator.ONE_OF, ("app.io_error", "app.crash")),
                ),
                source="rules.toml",
            ),
        ),
        hypothesis_rules=(
            HypothesisRule(
                "x.relation", "A relation", "app.errors", "other.rule", same_device=False
            ),
        ),
        missing_rule_ids=("other.rule",),
        omitted_findings=0,
        omitted_evidence=0,
        trace_events_cut=False,
        exported_at=NOW + timedelta(hours=1),
        exported_by="alice",
    )


def documents() -> dict[str, bytes]:
    buffer = io.BytesIO()
    writer.write_capsule(content(), buffer, producer_version="0.1.0")
    buffer.seek(0)
    archive = zipfile.ZipFile(buffer)
    return {name.split("/", 1)[1]: archive.read(name) for name in archive.namelist()}


def test_the_schema_is_a_valid_draft_2020_12_schema() -> None:
    Draft202012Validator.check_schema(SCHEMA)


def test_the_manifest_conforms() -> None:
    manifest = json.loads(documents()["capsule.json"])

    assert list(validator().iter_errors(manifest)) == []


@pytest.mark.parametrize(
    ("name", "definition"), [("incident.json", "incident"), ("rules.json", "rules")]
)
def test_the_documents_conform(name: str, definition: str) -> None:
    document = json.loads(documents()[name])

    assert list(validator(definition).iter_errors(document)) == []


def test_every_event_line_conforms_and_holds_a_v1_event() -> None:
    lines = documents()["events.jsonl"].decode("utf-8").splitlines()

    assert len(lines) == 2
    for line in lines:
        record = json.loads(line)
        assert list(validator("eventLine").iter_errors(record)) == []
        assert list(Draft202012Validator(EVENT_SCHEMA).iter_errors(record["event"])) == []


def test_the_format_and_files_are_the_same() -> None:
    manifest_schema = SCHEMA["properties"]

    assert manifest_schema["format"]["const"] == writer.FORMAT
    assert manifest_schema["format_version"]["const"] == writer.FORMAT_VERSION
    assert manifest_schema["producer"]["properties"]["name"]["const"] == writer.PRODUCER
    files = writer.capsule_files(content(), producer_version="0.1.0")
    item = manifest_schema["files"]["items"]["properties"]
    listed = [file for file in files if file.path not in {"capsule.json", "SHA256SUMS"}]
    assert sorted(item["path"]["enum"]) == sorted(file.path for file in listed)
    assert set(item["media_type"]["enum"]) == {file.media_type for file in listed}
    assert manifest_schema["files"]["minItems"] == len(listed)


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.update(format_version=2),
        lambda m: m.update(extra=True),
        lambda m: m.pop("notice"),
        lambda m: m["files"][0].update(sha256="ABC"),
        lambda m: m["files"][0].update(path="../escape.json"),
        lambda m: m["contents"].update(events=-1),
        lambda m: m.update(exported_at="2026-11-27 13:00:00"),
        lambda m: m.update(incident_id="not-a-uuid"),
    ],
)
def test_the_schema_refuses_other_manifests(change: Any) -> None:
    manifest = json.loads(documents()["capsule.json"])
    change(manifest)

    assert not validator().is_valid(manifest)
