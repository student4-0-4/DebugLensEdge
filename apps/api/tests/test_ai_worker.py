"""The background worker that sends approved analysis requests (ADR-015)."""

import asyncio
import json
import logging
import threading
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta

import pytest
from ai_testing import answer

from debuglens import Event, LogPayload, Severity, Source, new_event_id
from debuglens_api.ai.provider import Location, ProviderError, ProviderReply
from debuglens_api.ai.worker import (
    CONFIGURATION_CHANGED,
    INTERRUPTED,
    UNEXPECTED,
    UNREADABLE,
    analyze_next,
    run_analyses,
    stale_before,
)
from debuglens_api.correlation.engine import correlate_pending_evidence
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.rules.model import Condition, Operator, Rule
from debuglens_api.storage.base import (
    AnalysisDetail,
    AnalysisStatus,
    IncidentQuery,
    NewAnalysis,
    Store,
)

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
FINDING_ID = "0193f0c2-8e21-7f40-a1b2-000000000001"
URL = "http://127.0.0.1:11434/api/chat"
LABELS = {
    "F1": {"kind": "finding", "id": FINDING_ID, "title": "Errors", "rule_id": "r", "device_id": "d"}
}
ERRORS = Rule(
    rule_id="app.errors",
    title="Application errors",
    severity=Severity.ERROR,
    conditions=(Condition("severity", Operator.AT_LEAST, "error"),),
)


class FakeProvider:
    """A provider that answers with what the test decides, and records what it was sent."""

    name = "ollama"
    location = Location.LOCAL

    def __init__(
        self, reply: Callable[[Mapping[str, object]], ProviderReply], *, model: str = "llama3.2"
    ) -> None:
        self.reply = reply
        self.model = model
        self.url = URL
        self.sent: list[Mapping[str, object]] = []

    def headers(self) -> dict[str, str]:
        return {}

    def build_body(
        self,
        instructions: str,
        brief: str,
        schema: Mapping[str, object],  # noqa: ARG002 (the port's signature)
    ) -> dict[str, object]:
        return {"model": self.model, "instructions": instructions, "brief": brief}

    def send(
        self,
        body: Mapping[str, object],
        timeout: float,  # noqa: ARG002 (the port's signature)
    ) -> ProviderReply:
        self.sent.append(body)
        return self.reply(body)

    def close(self) -> None:
        pass


def answering(text: str) -> Callable[[Mapping[str, object]], ProviderReply]:
    return lambda _body: ProviderReply(text=text, model="llama3.2:latest")


def failing(error: Exception) -> Callable[[Mapping[str, object]], ProviderReply]:
    def fail(_body: Mapping[str, object]) -> ProviderReply:
        raise error

    return fail


@pytest.fixture
def store(backend_store: Store) -> Store:
    backend_store.add_device("node-1", "a" * 64, NOW)
    event = Event(
        name="app.io_error",
        source=Source(device_id="node-1"),
        payload=LogPayload(message="I/O error"),
        severity=Severity.ERROR,
        occurred_at=NOW,
    )
    backend_store.store_events("node-1", [event], NOW)
    evaluate_pending_events(backend_store, (ERRORS,), LATER)
    correlate_pending_evidence(backend_store, (), LATER)
    return backend_store


def request(store: Store, *, body: str = '{"model":"llama3.2"}', model: str = "llama3.2") -> str:
    [incident] = store.query_incidents(IncidentQuery(limit=1)).incidents
    analysis_id = str(new_event_id())
    store.add_analysis(
        NewAnalysis(
            analysis_id=analysis_id,
            incident_id=incident.incident_id,
            provider="ollama",
            model=model,
            url=URL,
            requested_by="alice",
            requested_at=NOW,
            incident_updated_at=incident.updated_at,
            request=body,
            request_sha256="a" * 64,
            labels=json.dumps(LABELS),
            event_ids=(),
        )
    )
    return analysis_id


def outcome(store: Store, analysis_id: str) -> AnalysisDetail:
    detail = store.get_analysis(analysis_id)
    assert detail is not None
    return detail


def run(store: Store, provider: FakeProvider) -> bool:
    return asyncio.run(analyze_next(store, provider, timeout_seconds=30, clock=lambda: LATER))


def test_a_pending_analysis_is_sent_checked_and_recorded(store: Store) -> None:
    provider = FakeProvider(answering(answer([("Errors on node-1.", ["F1"])])))
    analysis_id = request(store)

    assert run(store, provider)

    assert provider.sent == [{"model": "llama3.2"}]
    detail = outcome(store, analysis_id)
    done = detail.analysis
    assert (done.status, done.answered_by, done.error) == (
        AnalysisStatus.COMPLETED,
        "llama3.2:latest",
        None,
    )
    assert done.result is not None
    assert json.loads(done.result)["summary"] == [
        {"text": "Errors on node-1.", "finding_ids": [FINDING_ID], "event_ids": []}
    ]
    assert detail.output == answer([("Errors on node-1.", ["F1"])])
    assert not run(store, provider)  # nothing else is pending


def test_the_worker_logs_what_it_does_but_never_the_content(
    store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    text = answer([("Secret-looking content.", ["F1"])])
    analysis_id = request(store)

    with caplog.at_level(logging.INFO, logger="debuglens_api.ai.worker"):
        run(store, FakeProvider(answering(text)))

    started, completed = (r for r in caplog.records if r.name == "debuglens_api.ai.worker")
    assert (started.getMessage(), completed.getMessage()) == (
        "AI analysis started",
        "AI analysis completed",
    )
    assert completed.__dict__["analysis_id"] == analysis_id
    assert (completed.__dict__["provider"], completed.__dict__["model"]) == ("ollama", "llama3.2")
    assert (completed.__dict__["statements"], completed.__dict__["rejected"]) == (1, 0)
    assert "seconds" in completed.__dict__
    assert "Secret-looking" not in str([r.__dict__ for r in caplog.records])


def test_a_provider_failure_is_recorded(store: Store) -> None:
    analysis_id = request(store)

    run(store, FakeProvider(failing(ProviderError("Ollama could not be reached."))))

    done = outcome(store, analysis_id).analysis
    assert (done.status, done.error) == (AnalysisStatus.FAILED, "Ollama could not be reached.")


def test_an_answer_that_fails_the_checks_is_kept_for_review(store: Store) -> None:
    analysis_id = request(store)

    run(store, FakeProvider(answering("not json")))

    detail = outcome(store, analysis_id)
    assert (detail.analysis.status, detail.analysis.error) == (
        AnalysisStatus.FAILED,
        "The answer is not JSON.",
    )
    assert (detail.output, detail.analysis.answered_by) == ("not json", "llama3.2:latest")


def test_an_unexpected_failure_is_logged_and_recorded(
    store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    analysis_id = request(store)

    with caplog.at_level(logging.ERROR, logger="debuglens_api.ai.worker"):
        run(store, FakeProvider(failing(RuntimeError("boom"))))

    assert outcome(store, analysis_id).analysis.error == UNEXPECTED
    assert any(r.getMessage() == "AI provider call failed unexpectedly" for r in caplog.records)


def test_a_request_for_another_configuration_is_not_sent(store: Store) -> None:
    analysis_id = request(store, model="llama3.1")
    provider = FakeProvider(answering(answer([("x", ["F1"])])))

    run(store, provider)

    assert provider.sent == []
    assert outcome(store, analysis_id).analysis.error == CONFIGURATION_CHANGED


def test_an_unreadable_request_is_not_sent(store: Store) -> None:
    analysis_id = request(store, body="[1, 2]")
    provider = FakeProvider(answering(answer([("x", ["F1"])])))

    run(store, provider)

    assert provider.sent == []
    assert outcome(store, analysis_id).analysis.error == UNREADABLE


def test_analyses_whose_worker_stopped_are_marked_failed(
    store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    analysis_id = request(store)
    assert store.claim_analysis(NOW) is not None  # a worker that then stopped
    long_after = NOW + timedelta(seconds=3 * 30 + 61)

    with caplog.at_level(logging.WARNING, logger="debuglens_api.ai.worker"):
        asyncio.run(
            analyze_next(
                store,
                FakeProvider(answering("{}")),
                timeout_seconds=30,
                clock=lambda: long_after,
            )
        )

    assert outcome(store, analysis_id).analysis.error == INTERRUPTED
    [record] = [r for r in caplog.records if r.getMessage() == "AI analyses interrupted"]
    assert record.__dict__["analyses"] == 1


def test_stale_means_three_timeouts_and_a_minute() -> None:
    assert stale_before(NOW, 300) == NOW - timedelta(seconds=960)


@pytest.fixture
def released() -> Iterator[threading.Event]:
    event = threading.Event()
    yield event
    event.set()  # lets an abandoned provider call end


def test_cancelling_the_worker_marks_its_analysis_interrupted(
    store: Store, released: threading.Event
) -> None:
    started = threading.Event()

    def block(_body: Mapping[str, object]) -> ProviderReply:
        started.set()
        released.wait(10)
        return ProviderReply(text="{}", model=None)

    analysis_id = request(store)

    async def scenario() -> None:
        task = asyncio.create_task(
            analyze_next(store, FakeProvider(block), timeout_seconds=30, clock=lambda: LATER)
        )
        assert await asyncio.to_thread(started.wait, 5)  # the provider call is running
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    done = outcome(store, analysis_id).analysis
    assert (done.status, done.error) == (AnalysisStatus.FAILED, INTERRUPTED)


def test_the_worker_wakes_up_when_an_analysis_is_requested(store: Store) -> None:
    provider = FakeProvider(answering(answer([("Woken.", ["F1"])])))

    async def scenario() -> str:
        wake = asyncio.Event()
        worker = asyncio.create_task(
            run_analyses(store, provider, timeout_seconds=30, wake=wake, interval=60)
        )
        await asyncio.sleep(0.05)  # the worker found nothing and waits
        analysis_id = request(store)
        wake.set()
        for _ in range(200):
            if outcome(store, analysis_id).analysis.status is AnalysisStatus.COMPLETED:
                break
            await asyncio.sleep(0.01)
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker
        return analysis_id

    analysis_id = asyncio.run(scenario())

    assert outcome(store, analysis_id).analysis.status is AnalysisStatus.COMPLETED
