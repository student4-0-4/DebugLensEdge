"""The background worker that sends approved analysis requests (ADR-015).

Analyses are worked one at a time: the oldest pending one is claimed, its
stored request is sent to the provider exactly as an operator approved it,
and the answer is checked and recorded. A request whose provider, model, or
URL no longer matches the configuration is not sent.
"""

import asyncio
import contextlib
import functools
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol, TypeVar

from fastapi.concurrency import run_in_threadpool

from debuglens_api.ai.answer import AnswerError, check_answer
from debuglens_api.ai.provider import AnalysisProvider, ProviderError
from debuglens_api.storage.base import AnalysisOutcome, AnalysisStatus, ClaimedAnalysis

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS: Final = 5.0
"""How long the worker waits for new requests when none is pending (other processes')."""

FAILURE_BACKOFF_SECONDS: Final = 30.0
"""How long the worker waits after an unexpected failure (a storage outage)."""

STALE_FACTOR: Final = 3
STALE_MARGIN_SECONDS: Final = 60

INTERRUPTED: Final = "The analysis was interrupted: the API stopped before the provider answered."
CONFIGURATION_CHANGED: Final = (
    "The AI provider configuration changed after this analysis was requested, so it was not "
    "sent; request a new analysis."
)
SWITCHED_OFF: Final = "AI analysis was switched off before this analysis was sent."
UNREADABLE: Final = "The stored request could not be read, so it was not sent."
UNEXPECTED: Final = "The provider call failed unexpectedly; the API's log has the details."

_T = TypeVar("_T")


class AnalysisQueue(Protocol):
    """The part of a store that the worker uses."""

    def fail_stale_analyses(self, started_before: datetime, error: str, now: datetime) -> int:
        """Mark analyses running since before ``started_before`` as failed."""
        ...

    def claim_analysis(self, now: datetime) -> ClaimedAnalysis | None:
        """Start the oldest pending analysis, if any."""
        ...

    def finish_analysis(
        self, analysis_id: str, started_at: datetime, outcome: AnalysisOutcome
    ) -> bool:
        """Record how a running analysis ended."""
        ...


def stale_before(now: datetime, timeout_seconds: float) -> datetime:
    """Analyses running since before this time have lost their worker.

    A provider call ends within the timeout (the Anthropic SDK retries once),
    so an analysis still running after three times as long, plus a minute,
    belongs to a process that stopped.
    """
    return now - timedelta(seconds=STALE_FACTOR * timeout_seconds + STALE_MARGIN_SECONDS)


async def analyze_next(
    store: AnalysisQueue,
    provider: AnalysisProvider,
    *,
    timeout_seconds: float,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> bool:
    """Send the oldest pending analysis to the provider, and record how it ended.

    Returns:
        False if no analysis was pending.
    """
    now = clock()
    stale = await run_in_threadpool(
        store.fail_stale_analyses, stale_before(now, timeout_seconds), INTERRUPTED, now
    )
    if stale:
        logger.warning("AI analyses interrupted", extra={"analyses": stale})
    claimed = await run_in_threadpool(store.claim_analysis, now)
    if claimed is None:
        return False
    context: dict[str, object] = {
        "analysis_id": claimed.analysis_id,
        "provider": claimed.provider,
        "model": claimed.model,
    }
    if (claimed.provider, claimed.model, claimed.url) != (
        provider.name,
        provider.model,
        provider.url,
    ):
        await _finish(store, claimed, _failure(clock, CONFIGURATION_CHANGED), context)
        return True
    request = _read(claimed)
    if request is None:
        await _finish(store, claimed, _failure(clock, UNREADABLE), context)
        return True
    body, labels = request
    logger.info("AI analysis started", extra=context)
    started = time.monotonic()
    try:
        reply = await _in_daemon_thread(
            functools.partial(provider.send, body, float(timeout_seconds))
        )
    except asyncio.CancelledError:
        await run_in_threadpool(
            store.finish_analysis,
            claimed.analysis_id,
            claimed.started_at,
            _failure(clock, INTERRUPTED),
        )
        raise
    except ProviderError as error:
        outcome = _failure(clock, str(error))
    except Exception:
        logger.exception("AI provider call failed unexpectedly", extra=context)
        outcome = _failure(clock, UNEXPECTED)
    else:
        try:
            checked = check_answer(reply.text, labels)
        except AnswerError as error:
            outcome = AnalysisOutcome(
                status=AnalysisStatus.FAILED,
                completed_at=clock(),
                answered_by=reply.model,
                output=reply.text,
                error=str(error),
            )
        else:
            outcome = AnalysisOutcome(
                status=AnalysisStatus.COMPLETED,
                completed_at=clock(),
                answered_by=reply.model,
                output=reply.text,
                result=checked.to_json(),
            )
            context.update(
                statements=len(checked.summary),
                ranked=len(checked.ranking),
                rejected=len(checked.rejected),
            )
    context["seconds"] = round(time.monotonic() - started, 3)
    await _finish(store, claimed, outcome, context)
    return True


async def run_analyses(
    store: AnalysisQueue,
    provider: AnalysisProvider,
    *,
    timeout_seconds: float,
    wake: asyncio.Event,
    interval: float = POLL_INTERVAL_SECONDS,
    backoff: float = FAILURE_BACKOFF_SECONDS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Send approved analyses to the provider one at a time, until cancelled.

    When nothing is pending, the worker waits for ``wake`` (set when an
    operator requests an analysis) or ``interval`` seconds, whichever comes
    first. An unexpected failure is logged and retried after ``backoff``
    seconds, so a persistent problem cannot flood the log.
    """
    while True:
        try:
            worked = await analyze_next(
                store, provider, timeout_seconds=timeout_seconds, clock=clock
            )
        except Exception:
            logger.exception("AI analysis worker failed; retrying later")
            await asyncio.sleep(backoff)
            continue
        if not worked:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), timeout=interval)
            wake.clear()


def _failure(clock: Callable[[], datetime], error: str) -> AnalysisOutcome:
    return AnalysisOutcome(status=AnalysisStatus.FAILED, completed_at=clock(), error=error)


def _read(
    claimed: ClaimedAnalysis,
) -> tuple[Mapping[str, object], Mapping[str, Mapping[str, object]]] | None:
    """The stored request body and labels; None if they cannot be read."""
    try:
        body: object = json.loads(claimed.request)
        labels: object = json.loads(claimed.labels)
    except ValueError:
        return None
    if not isinstance(body, dict) or not isinstance(labels, dict):
        return None
    if not all(isinstance(key, str) and isinstance(value, dict) for key, value in labels.items()):
        return None
    return body, labels


async def _finish(
    store: AnalysisQueue,
    claimed: ClaimedAnalysis,
    outcome: AnalysisOutcome,
    context: Mapping[str, object],
) -> None:
    finished = await run_in_threadpool(
        store.finish_analysis, claimed.analysis_id, claimed.started_at, outcome
    )
    if not finished:
        logger.warning(
            "AI analysis result discarded: the analysis was no longer running", extra=context
        )
    elif outcome.status is AnalysisStatus.COMPLETED:
        logger.info("AI analysis completed", extra=context)
    else:
        logger.warning("AI analysis failed", extra={**context, "reason": outcome.error})


async def _in_daemon_thread(function: Callable[[], _T]) -> _T:
    """Run a blocking call in a daemon thread of its own; cancelling the wait abandons it.

    A provider may take minutes to answer. Unlike the thread pool's workers, a
    daemon thread does not keep the process alive when the API stops, and the
    result of an abandoned call is dropped.
    """
    loop = asyncio.get_running_loop()
    future: asyncio.Future[_T] = loop.create_future()

    def deliver(settle: Callable[[], object]) -> None:
        if not future.done():
            settle()

    def run() -> None:
        try:
            result = function()
        except BaseException as error:  # noqa: BLE001 (handed to the waiting task)
            settle: Callable[[], object] = functools.partial(future.set_exception, error)
        else:
            settle = functools.partial(future.set_result, result)
        with contextlib.suppress(RuntimeError):  # the event loop closed: nobody waits
            loop.call_soon_threadsafe(deliver, settle)

    threading.Thread(target=run, name="debuglens-ai-provider", daemon=True).start()
    return await future
