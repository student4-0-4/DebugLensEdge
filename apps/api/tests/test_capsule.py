"""Incident Capsules: assembling, writing, and exporting them (ADR-014)."""

import asyncio
import hashlib
import io
import json
import logging
import zipfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import debuglens_api.app as app_module
import debuglens_api.capsule.builder as builder_module
import debuglens_api.capsule.verify as verify_module
from debuglens import Correlation, Event, LogPayload, Severity, Source, TelemetryPayload
from debuglens_api.app import create_app
from debuglens_api.capsule.builder import CapsuleContent, assemble_capsule
from debuglens_api.capsule.report import (
    CONTENT_SECURITY_POLICY,
    describe_hypothesis,
    format_delay,
    join_words,
    render_report,
)
from debuglens_api.capsule.verify import verify_capsule
from debuglens_api.capsule.writer import capsule_files, write_capsule
from debuglens_api.cli import main as cli_main
from debuglens_api.config import Settings
from debuglens_api.correlation.engine import correlate_pending_evidence
from debuglens_api.correlation.hypotheses import Basis
from debuglens_api.devices import register_device
from debuglens_api.operators import register_operator
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.rules.model import Condition, HypothesisRule, Operator, Rule, RuleSet
from debuglens_api.storage.base import (
    AuditAction,
    AuditQuery,
    IncidentQuery,
    NewAuditEntry,
    Role,
    Store,
    StoreError,
)
from debuglens_api.storage.sqlite import SqliteStore

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
EXPORTED = LATER + timedelta(minutes=5)
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
OTHER_TRACE = "0af7651916cd43dd8448eb211c80319c"
HOSTILE = '<script>alert("x")</script> & <img src=x onerror=alert(1)>'

HEAT = Rule(
    rule_id="health.heat",
    title="Overheating",
    severity=Severity.WARNING,
    conditions=(
        Condition("metric", Operator.EQUALS, "temperature"),
        Condition("value", Operator.ABOVE, 85),
    ),
    window_seconds=60,
)
ERRORS = Rule(
    rule_id="app.errors",
    title="Application errors",
    severity=Severity.ERROR,
    conditions=(
        Condition("kind", Operator.EQUALS, "log"),
        Condition("severity", Operator.AT_LEAST, "error"),
    ),
    window_seconds=60,
)
HEAT_CAUSES_ERRORS = HypothesisRule(
    rule_id="heat-causes-errors",
    title="Overheating may cause application errors",
    cause="health.heat",
    effect="app.errors",
)
RULES = RuleSet(rules=(HEAT, ERRORS), hypotheses=(HEAT_CAUSES_ERRORS,))


def log(
    seconds: float,
    *,
    severity: Severity = Severity.ERROR,
    name: str = "app.io_error",
    message: str = "I/O error",
    device_id: str = "node-1",
    trace: str | None = TRACE,
) -> Event:
    return Event(
        name=name,
        source=Source(device_id=device_id),
        payload=LogPayload(message=message),
        severity=severity,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=None if trace is None else Correlation(trace_id=trace),
    )


def hot(seconds: float, *, device_id: str = "node-1", trace: str | None = TRACE) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=91.5, unit="Cel"),
        severity=Severity.WARNING,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=None if trace is None else Correlation(trace_id=trace),
    )


def story() -> list[Event]:
    """A stalled fan (matched by no rule), overheating, and two errors, in one trace."""
    return [
        log(-60, severity=Severity.WARNING, name="fan.stalled", message="Fan stalled"),
        hot(0),
        log(120),
        log(130),
    ]


def analyze(store: Store, rules: RuleSet = RULES) -> None:
    evaluate_pending_events(store, rules.active, LATER)
    correlate_pending_evidence(store, rules.hypotheses, LATER)


def only_incident(store: Store) -> str:
    [incident] = store.query_incidents(IncidentQuery(limit=10)).incidents
    return incident.incident_id


def assemble(store: Store, incident_id: str, rules: RuleSet = RULES) -> CapsuleContent:
    content = assemble_capsule(
        store, incident_id, rules, exported_by="alice", now=EXPORTED, window_seconds=1800
    )
    assert content is not None
    return content


@pytest.fixture
def backend(backend_store: Store) -> Store:
    """The assembly tests run against every storage backend."""
    for device_id in ("node-1", "node-2", "node-3"):
        backend_store.add_device(device_id, device_id.ljust(64, "x"), NOW)
    return backend_store


# -- assembling ---------------------------------------------------------------------


def test_a_capsule_holds_the_incident_its_evidence_and_its_trace_context(backend: Store) -> None:
    events = story()
    backend.store_events("node-1", events, NOW)
    analyze(backend)

    content = assemble(backend, only_incident(backend))

    heat, errors = content.findings
    assert (heat.rule_id, errors.rule_id) == ("health.heat", "app.errors")
    assert [e.stored.position.event_id for e in content.events] == [
        str(event.event_id) for event in events
    ]
    assert [e.finding_ids for e in content.events] == [
        (),
        (heat.finding_id,),
        (errors.finding_id,),
        (errors.finding_id,),
    ]
    assert [e.stored.document for e in content.events] == [event.to_json() for event in events]
    assert (content.evidence_event_count, content.trace_ids) == (3, (TRACE,))
    assert [h.basis for h in content.hypotheses] == [Basis.DECLARED, Basis.TRACE]
    assert content.rules == (HEAT, ERRORS)
    assert (content.hypothesis_rules, content.missing_rule_ids) == ((HEAT_CAUSES_ERRORS,), ())
    assert content.complete
    assert (content.exported_by, content.exported_at) == ("alice", EXPORTED)


def test_an_unknown_incident_has_no_capsule(backend: Store) -> None:
    content = assemble_capsule(
        backend,
        "0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8",
        RULES,
        exported_by="alice",
        now=EXPORTED,
        window_seconds=1800,
    )

    assert content is None


def test_a_merged_incident_exports_as_the_incident_it_joined(backend: Store) -> None:
    backend.store_events("node-1", [log(0, trace=TRACE)], NOW)
    analyze(backend)
    backend.store_events("node-2", [log(0, device_id="node-2", trace=OTHER_TRACE)], NOW)
    analyze(backend)
    older, newer = sorted(
        i.incident_id for i in backend.query_incidents(IncidentQuery(limit=10)).incidents
    )
    backend.store_events(
        "node-3",
        [
            log(5000, device_id="node-3", trace=TRACE),
            log(5000, device_id="node-3", trace=OTHER_TRACE),
        ],
        NOW,
    )
    analyze(backend)

    content = assemble(backend, newer)

    assert content.incident.incident_id == older
    assert len(content.findings) == 3


def test_the_limits_leave_events_out_and_say_so(
    backend: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend.store_events("node-1", story(), NOW)
    analyze(backend)
    monkeypatch.setattr(builder_module, "MAX_EVENTS", 2)

    content = assemble(backend, only_incident(backend))

    assert len(content.events) == 2
    assert not content.complete
    assert content.omitted_evidence == 1  # the second error
    assert content.trace_events_cut  # the stalled fan did not fit
    assert content.omitted_findings == 0


def test_rules_that_are_no_longer_loaded_are_named(backend: Store) -> None:
    backend.store_events("node-1", story(), NOW)
    analyze(backend)

    content = assemble(backend, only_incident(backend), RuleSet(rules=(ERRORS,)))

    assert content.rules == (ERRORS,)
    assert content.hypothesis_rules == ()
    assert content.missing_rule_ids == ("health.heat", "heat-causes-errors")


# -- writing ---------------------------------------------------------------------------


def write(content: CapsuleContent) -> zipfile.ZipFile:
    buffer = io.BytesIO()
    write_capsule(content, buffer, producer_version="0.1.0")
    buffer.seek(0)
    return zipfile.ZipFile(buffer)


@pytest.fixture
def sqlite_content(tmp_path: Path) -> CapsuleContent:
    store = SqliteStore.open(tmp_path / "capsule.sqlite3")
    try:
        store.add_device("node-1", "a" * 64, NOW)
        events = story()
        events[2] = log(120, message=HOSTILE)
        store.store_events("node-1", events, NOW)
        analyze(store)
        return assemble(store, only_incident(store))
    finally:
        store.close()


def test_the_zip_holds_one_folder_with_the_documents_and_their_checksums(
    sqlite_content: CapsuleContent,
) -> None:
    archive = write(sqlite_content)
    folder = f"debuglens-capsule-{sqlite_content.incident.incident_id}"

    assert archive.namelist() == [
        f"{folder}/{name}"
        for name in (
            "capsule.json",
            "incident.json",
            "events.jsonl",
            "rules.json",
            "report.html",
            "SHA256SUMS",
        )
    ]
    files = {name.split("/", 1)[1]: archive.read(name) for name in archive.namelist()}
    sums = {}
    for line in files["SHA256SUMS"].decode("ascii").splitlines():
        digest, name = line.split("  ")
        sums[name] = digest
    assert sums == {
        name: hashlib.sha256(data).hexdigest()
        for name, data in files.items()
        if name != "SHA256SUMS"
    }
    manifest = json.loads(files["capsule.json"])
    assert {f["path"]: f["sha256"] for f in manifest["files"]} == {
        name: digest for name, digest in sums.items() if name != "capsule.json"
    }
    assert [f["bytes"] for f in manifest["files"]] == [
        len(files[f["path"]]) for f in manifest["files"]
    ]
    assert manifest["contents"] == {
        "findings": 2,
        "hypotheses": 2,
        "events": 4,
        "evidence_events": 3,
        "trace_events": 1,
    }
    assert (manifest["complete"], manifest["exported_by"]) == (True, "alice")
    assert manifest["exported_at"] == "2026-11-27T13:05:00Z"


def test_events_are_written_exactly_as_stored(sqlite_content: CapsuleContent) -> None:
    archive = write(sqlite_content)
    folder = f"debuglens-capsule-{sqlite_content.incident.incident_id}"

    lines = archive.read(f"{folder}/events.jsonl").decode("utf-8").splitlines()

    assert len(lines) == len(sqlite_content.events)
    for line, event in zip(lines, sqlite_content.events, strict=True):
        assert f'"event":{event.stored.document},' in line
        assert json.loads(line)["finding_ids"] == list(event.finding_ids)


ALLOWED_TAGS = {
    "html", "head", "meta", "title", "style", "body", "header", "main", "p", "h1", "h2",
    "h3", "strong", "span", "div", "table", "caption", "thead", "tbody", "tr", "th", "td",
    "code", "pre", "details", "summary", "ul", "li",
}  # fmt: skip


class _Tags(HTMLParser):
    """The tags and attribute names of a document."""

    def __init__(self) -> None:
        super().__init__()
        self.names: set[str] = set()
        self.attributes: set[str] = set()
        self.policy: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.names.add(tag)
        self.attributes.update(name for name, _ in attrs)
        values = dict(attrs)
        if tag == "meta" and values.get("http-equiv") == "Content-Security-Policy":
            self.policy = values.get("content")


def test_the_report_is_static_and_shows_event_content_as_text(
    sqlite_content: CapsuleContent,
) -> None:
    report = render_report(sqlite_content, producer_version="0.1.0")

    tags = _Tags()
    tags.feed(report)

    assert tags.names <= ALLOWED_TAGS
    assert tags.attributes <= {"lang", "charset", "http-equiv", "content", "name", "class"}
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in report
    assert "&lt;img src=x onerror=alert(1)&gt;" in report
    assert tags.policy == CONTENT_SECURITY_POLICY
    assert "Overheating may cause application errors" in report
    assert "fan.stalled on node-1 was the first event of severity warning or higher" in report
    assert "Exported 2026-11-27 13:05:00 UTC by operator alice" in report
    assert "The capsule is complete" in report


def test_the_report_says_when_the_capsule_is_incomplete(
    sqlite_content: CapsuleContent,
) -> None:
    import dataclasses  # noqa: PLC0415 (only this test needs it)

    cut = dataclasses.replace(sqlite_content, omitted_evidence=7, trace_events_cut=True)

    report = render_report(cut, producer_version="0.1.0")

    assert "Incomplete." in report
    assert "7 stored evidence events of its findings and possibly some stored events" in report
    assert json.loads(capsule_files(cut, producer_version="0.1.0")[0].data)["complete"] is False


# -- wording, as the dashboard words it -----------------------------------------------


@pytest.mark.parametrize(
    ("microseconds", "expected"),
    [
        (0, "0 seconds"),
        (1_000_000, "1 second"),
        (89_000_000, "89 seconds"),
        (90_000_000, "2 minutes"),
        (3_600_000_000, "60 minutes"),
        (3 * 3_600_000_000, "3 hours"),
        (72 * 3_600_000_000, "3 days"),
        (-5_000_000, "0 seconds"),
    ],
)
def test_delays_are_worded_like_the_dashboard(microseconds: int, expected: str) -> None:
    assert format_delay(microseconds) == expected


def test_words_are_joined_like_the_dashboard() -> None:
    assert [join_words(w) for w in ([], ["a"], ["a", "b"], ["a", "b", "c"])] == [
        "",
        "a",
        "a and b",
        "a, b, and c",
    ]


def test_hypotheses_are_worded_like_the_dashboard(sqlite_content: CapsuleContent) -> None:
    findings = {finding.finding_id: finding for finding in sqlite_content.findings}
    declared, traced = sqlite_content.hypotheses

    assert describe_hypothesis(declared, findings) == (
        "Overheating may cause application errors",
        "Overheating on node-1 came first; then Application errors on node-1 2 minutes later.",
    )
    assert describe_hypothesis(traced, findings) == (
        "First warning or worse in trace 4bf92f35…",
        "fan.stalled on node-1 was the first event of severity warning or higher in trace "
        "4bf92f35…; then Overheating on node-1 60 seconds later and Application errors on "
        "node-1 3 minutes later.",
    )


# -- exporting over HTTP ---------------------------------------------------------------


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """The application with test rules; tests evaluate and correlate when they choose."""

    async def idle(*_: object, **__: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(app_module, "run_rule_evaluation", idle)
    monkeypatch.setattr(app_module, "run_correlation", idle)
    directory = tmp_path / "rules"
    directory.mkdir()
    (directory / "rules.toml").write_text(
        """
format_version = 1

[[rules]]
id = "app.errors"
title = "Application errors"
severity = "error"
window_seconds = 60

[rules.match]
kind = "log"
severity = { at_least = "error" }
""",
        encoding="utf-8",
    )
    return create_app(Settings(rules_dir=directory))


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


def get(client: TestClient, path: str, token: str | None) -> httpx2.Response:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return client.get(path, headers=headers)


def test_exporting_needs_an_operator_token(api: TestClient, store: SqliteStore) -> None:
    device_token = register_device(store, "node-9")
    path = "/api/v1/incidents/0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8/capsule"

    assert (get(api, path, None).status_code, get(api, path, device_token).status_code) == (
        401,
        401,
    )


def test_a_capsule_downloads_as_a_zip_and_the_export_is_logged(
    api: TestClient, app: FastAPI, store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    token = register_operator(store, "alice", role=Role.RESPONDER)
    store.add_device("node-1", "a" * 64, NOW)
    store.store_events("node-1", [log(0, message=HOSTILE)], NOW)
    live: Store = app.state.store
    evaluate_pending_events(live, app.state.rules.active, LATER)
    correlate_pending_evidence(live, (), LATER)
    incident_id = only_incident(live)

    with caplog.at_level(logging.INFO, logger="debuglens_api.api.v1.incidents"):
        response = get(api, f"/api/v1/incidents/{incident_id}/capsule", token)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="debuglens-capsule-{incident_id}.zip"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert int(response.headers["content-length"]) == len(response.content)
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    manifest = json.loads(archive.read(f"debuglens-capsule-{incident_id}/capsule.json"))
    assert (manifest["incident_id"], manifest["exported_by"]) == (incident_id, "alice")
    [record] = [r for r in caplog.records if r.getMessage() == "capsule exported"]
    assert record.__dict__["operator"] == "alice"
    assert record.__dict__["incident_id"] == incident_id
    assert record.__dict__["events"] == 1
    assert "I/O" not in str(record.__dict__)
    assert "script" not in str(record.__dict__)
    [entry] = store.audit_entries(AuditQuery(limit=10, action=AuditAction.CAPSULE_EXPORT)).entries
    assert (entry.actor_kind, entry.actor, entry.outcome) == ("operator", "alice", "succeeded")
    assert (entry.target_kind, entry.target) == ("incident", incident_id)
    assert entry.details == {
        "findings": 1,
        "events": 1,
        "complete": True,
        "bytes": len(response.content),
    }


def test_no_capsule_leaves_without_its_audit_entry(
    api: TestClient, app: FastAPI, store: SqliteStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = register_operator(store, "alice", role=Role.RESPONDER)
    store.add_device("node-1", "a" * 64, NOW)
    store.store_events("node-1", [log(0)], NOW)
    live: Store = app.state.store
    evaluate_pending_events(live, app.state.rules.active, LATER)
    correlate_pending_evidence(live, (), LATER)
    incident_id = only_incident(live)

    def unavailable(_entry: NewAuditEntry) -> None:
        raise StoreError("database error: disk I/O error")

    monkeypatch.setattr(live, "record_audit", unavailable)
    response = get(api, f"/api/v1/incidents/{incident_id}/capsule", token)

    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    assert b"PK" not in response.content


@pytest.mark.parametrize("incident_id", ["0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8", "not-a-uuid"])
def test_unknown_incidents_cannot_be_exported(
    api: TestClient, store: SqliteStore, incident_id: str
) -> None:
    token = register_operator(store, "alice", role=Role.RESPONDER)

    response = get(api, f"/api/v1/incidents/{incident_id}/capsule", token)

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


# -- checking a capsule: debuglens-api capsule verify --------------------------------


def exported(content: CapsuleContent, path: Path) -> Path:
    """The capsule, saved as a browser saves an export."""
    with path.open("wb") as target:
        write_capsule(content, target, producer_version="0.1.0")
    return path


def unpacked(path: Path) -> tuple[str, dict[str, bytes]]:
    """The capsule's folder and its files by name."""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        folder = names[0].partition("/")[0]
        return folder, {name.partition("/")[2]: archive.read(name) for name in names}


def packed(path: Path, entries: dict[str, bytes]) -> Path:
    """A ZIP file with these entries, by full name."""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return path


def resealed(files: dict[str, bytes]) -> dict[str, bytes]:
    """The files, with the manifest's digests and SHA256SUMS made to match them."""
    manifest = json.loads(files["capsule.json"])
    manifest["files"] = [
        {
            **entry,
            "sha256": hashlib.sha256(files[entry["path"]]).hexdigest(),
            "bytes": len(files[entry["path"]]),
        }
        for entry in manifest["files"]
    ]
    files = {**files, "capsule.json": json.dumps(manifest).encode("utf-8")}
    sums = "".join(
        f"{hashlib.sha256(files[name]).hexdigest()}  {name}\n"
        for name in ("capsule.json", *verify_module.DOCUMENTS)
    )
    return {**files, "SHA256SUMS": sums.encode("ascii")}


def repacked(path: Path, folder: str, files: dict[str, bytes]) -> Path:
    """A capsule's files, packed into their folder again."""
    return packed(path, {f"{folder}/{name}": data for name, data in files.items()})


def verify(capsys: pytest.CaptureFixture[str], path: Path) -> tuple[int, str]:
    code = cli_main(["capsule", "verify", str(path)])
    return code, capsys.readouterr().out


def test_an_exported_capsule_is_intact(
    sqlite_content: CapsuleContent, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = exported(sqlite_content, tmp_path / "capsule.zip")

    check = verify_capsule(path)
    code, out = verify(capsys, path)

    assert (check.intact, check.problems) == (True, ())
    assert check.manifest is not None
    assert check.manifest["incident_id"] == sqlite_content.incident.incident_id
    assert code == 0
    assert f"incident: {sqlite_content.incident.incident_id}" in out
    contents = (len(sqlite_content.findings), len(sqlite_content.hypotheses))
    assert f"holds: {contents[0]} findings, {contents[1]} hypotheses, " in out
    assert "with debuglens-api 0.1.0" in out
    assert "Intact: every file matches SHA256SUMS and the manifest." in out
    assert "capsules are not signed" in out


def test_a_changed_file_is_named(
    sqlite_content: CapsuleContent, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, files = unpacked(exported(sqlite_content, tmp_path / "capsule.zip"))
    files["events.jsonl"] += b'{"forged": true}\n'
    path = repacked(tmp_path / "changed.zip", folder, files)

    code, out = verify(capsys, path)

    assert verify_capsule(path).problems == (
        "events.jsonl does not match its SHA-256 digest in SHA256SUMS",
        "the files do not match their digests and sizes in capsule.json",
    )
    assert code == 1
    assert "Not intact:" in out
    assert "Intact:" not in out


def test_files_changed_with_their_checksums_pass_because_capsules_are_not_signed(
    sqlite_content: CapsuleContent, tmp_path: Path
) -> None:
    folder, files = unpacked(exported(sqlite_content, tmp_path / "capsule.zip"))
    files["report.html"] = b"<p>rewritten</p>"
    path = repacked(tmp_path / "resealed.zip", folder, resealed(files))

    assert verify_capsule(path).intact


def report_moved(folder: str, entries: dict[str, bytes]) -> dict[str, bytes]:
    """The entries, with the report in the folder of another incident."""
    other = folder[:-1] + ("1" if folder[-1] == "0" else "0")
    report = f"{folder}/report.html"
    moved = {name: data for name, data in entries.items() if name != report}
    return {**moved, f"{other}/report.html": entries[report]}


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (
            lambda folder, entries: {**entries, f"{folder}/notes.txt": b"hello"},
            "the ZIP file holds an entry that is not part of a capsule",
        ),
        (
            lambda _folder, entries: {**entries, "../evil.txt": b"x"},
            "the ZIP file holds an entry that is not part of a capsule",
        ),
        (
            lambda folder, entries: {
                name: data for name, data in entries.items() if name != f"{folder}/rules.json"
            },
            "the capsule misses rules.json",
        ),
        (report_moved, "the ZIP file holds more than one folder"),
        (
            lambda folder, entries: {
                **entries,
                f"{folder}/SHA256SUMS": entries[f"{folder}/SHA256SUMS"] + b"0" * 64 + b"  notes\n",
            },
            "SHA256SUMS holds a line that is not a capsule file's checksum",
        ),
        (
            lambda folder, entries: {**entries, f"{folder}/capsule.json": b"{not json"},
            "capsule.json is not a JSON document",
        ),
    ],
)
def test_archives_not_shaped_like_a_capsule_are_refused(
    sqlite_content: CapsuleContent,
    tmp_path: Path,
    change: Callable[[str, dict[str, bytes]], dict[str, bytes]],
    problem: str,
) -> None:
    folder, files = unpacked(exported(sqlite_content, tmp_path / "capsule.zip"))
    entries = {f"{folder}/{name}": data for name, data in files.items()}

    check = verify_capsule(packed(tmp_path / "changed.zip", change(folder, entries)))

    assert check.problems == (problem,)
    assert check.manifest is None


def test_another_format_version_is_named(sqlite_content: CapsuleContent, tmp_path: Path) -> None:
    folder, files = unpacked(exported(sqlite_content, tmp_path / "capsule.zip"))
    manifest = json.loads(files["capsule.json"])
    manifest["format_version"] = 2
    files["capsule.json"] = json.dumps(manifest).encode("utf-8")
    path = repacked(tmp_path / "v2.zip", folder, resealed(files))

    assert verify_capsule(path).problems == (
        "the capsule has format version 2; this command checks version 1",
    )


def test_files_and_archives_beyond_the_limits_are_not_read(
    sqlite_content: CapsuleContent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = exported(sqlite_content, tmp_path / "capsule.zip")

    monkeypatch.setattr(verify_module, "MAX_FILE_BYTES", 100)
    too_large_file = verify_capsule(path)
    monkeypatch.setattr(verify_module, "MAX_ARCHIVE_BYTES", 10)
    too_large_archive = verify_capsule(path)

    assert too_large_file.problems[0].endswith("is larger than 100 bytes")
    assert too_large_archive.problems == ("the file is larger than 10 bytes",)


def test_what_is_not_a_zip_file_is_refused(tmp_path: Path) -> None:
    text = tmp_path / "capsule.zip"
    text.write_bytes(b"not a ZIP file")

    assert verify_capsule(text).problems == (
        "the file is not a readable ZIP file, or it is damaged",
    )
    assert verify_capsule(tmp_path).problems == ("the path is not a file",)
    assert verify_capsule(tmp_path / "missing.zip").problems == ("the path is not a file",)


RIGHT_TO_LEFT_OVERRIDE = chr(0x202E)


def test_text_from_the_capsule_is_shown_without_control_characters(
    sqlite_content: CapsuleContent, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, files = unpacked(exported(sqlite_content, tmp_path / "capsule.zip"))
    manifest = json.loads(files["capsule.json"])
    manifest["exported_by"] = "eve\x1b[2J\x07" + RIGHT_TO_LEFT_OVERRIDE
    files["capsule.json"] = json.dumps(manifest).encode("utf-8")
    path = repacked(tmp_path / "eve.zip", folder, resealed(files))

    code, out = verify(capsys, path)

    assert code == 0
    assert "by eve[2J" in out
    for control in ("\x1b", "\x07", RIGHT_TO_LEFT_OVERRIDE):
        assert control not in out


def test_the_check_needs_no_settings(
    sqlite_content: CapsuleContent,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = exported(sqlite_content, tmp_path / "capsule.zip")
    monkeypatch.setenv("DEBUGLENS_API_PORT", "not a port")

    code, _ = verify(capsys, path)

    assert code == 0
