"""Running simulated devices: where their events go, and the run loop.

Events go to a :class:`Sink`: :class:`ApiSink` delivers them to a DebugLens
API with one SDK :class:`~debuglens.EventSender` per device (buffered,
redacted, retried), and :class:`PrintSink` writes them as JSON lines instead
(``--dry-run``). :func:`run` advances every device once per interval until
the run's end or until it is stopped, and closes the sink so that buffered
events get a final delivery attempt.
"""

import sys
import threading
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol, TextIO

from debuglens import Event, EventSender, HttpTransport, Severity
from debuglens_simulator import __version__
from debuglens_simulator.devices import Device, Scenario

_SEVERITY_ORDER: Final = tuple(Severity)


@dataclass(frozen=True, slots=True)
class Delivery:
    """What a sink did with events: delivered, given up on, or still waiting."""

    delivered: int = 0
    dropped: int = 0
    waiting: int = 0
    problem: str | None = None


class Sink(Protocol):
    """Where the events of simulated devices go."""

    def send(self, device_id: str, events: Sequence[Event]) -> Delivery:
        """Deliver (or queue) one device's events."""
        ...

    def close(self) -> Delivery:
        """Make a final delivery attempt and release resources."""
        ...


class ApiSink:
    """Delivers each device's events with its own SDK sender and token."""

    def __init__(self, base_url: str, tokens: Mapping[str, str], *, timeout: float = 10.0) -> None:
        """Create one sender per device.

        Raises:
            ValueError: If ``base_url`` is not a URL the SDK accepts (plain
                HTTP only to this machine).
        """
        self._senders = {
            device_id: EventSender(
                HttpTransport(
                    base_url,
                    token,
                    timeout=timeout,
                    user_agent=f"debuglens-simulator/{__version__}",
                )
            )
            for device_id, token in tokens.items()
        }

    def send(self, device_id: str, events: Sequence[Event]) -> Delivery:
        """Submit the events, then flush the device's sender."""
        sender = self._senders[device_id]
        for event in events:
            sender.submit(event)
        report = sender.flush()
        return Delivery(
            delivered=report.delivered,
            dropped=len(report.dropped),
            waiting=report.remaining,
            problem=None if report.error is None else str(report.error),
        )

    def close(self) -> Delivery:
        """Close every sender: a final delivery attempt each."""
        delivered = dropped = waiting = 0
        problem: str | None = None
        for sender in self._senders.values():
            report = sender.close()
            delivered += report.delivered
            dropped += len(report.dropped)
            waiting += report.remaining
            if report.error is not None:
                problem = str(report.error)
        return Delivery(delivered, dropped, waiting, problem)


class PrintSink:
    """Writes events as JSON lines instead of sending them (``--dry-run``)."""

    def __init__(self, stream: TextIO | None = None) -> None:
        """Write to ``stream``, standard output by default."""
        self._stream = sys.stdout if stream is None else stream

    def send(self, device_id: str, events: Sequence[Event]) -> Delivery:  # noqa: ARG002
        """Write one line per event."""
        for event in events:
            self._stream.write(event.to_json() + "\n")
        return Delivery(delivered=len(events))

    def close(self) -> Delivery:
        """Flush the stream."""
        self._stream.flush()
        return Delivery()


@dataclass(frozen=True, slots=True)
class RunReport:
    """What a run did."""

    ticks: int
    events: int
    delivery: Delivery
    severities: Mapping[Severity, int]


def run(  # noqa: PLR0913 - the options of a run, all keyword-only
    devices: Sequence[Device],
    scenarios: Collection[Scenario],
    sink: Sink,
    *,
    interval: float,
    ticks: int | None = None,
    duration: float | None = None,
    stop: threading.Event | None = None,
    clock: Callable[[], datetime],
    wait: Callable[[float], bool] | None = None,
    report: Callable[[str], None] = lambda _: None,
) -> RunReport:
    """Advance every device once per interval; return what happened.

    Args:
        devices: The simulated devices.
        scenarios: What they report.
        sink: Where their events go; closed at the end.
        interval: Seconds between ticks.
        ticks: Stop after this many ticks; None for no limit.
        duration: Stop after this many seconds; None for no limit.
        stop: Set it to stop at the next tick (Ctrl+C, SIGTERM).
        clock: The current time (timezone-aware).
        wait: Waits between ticks and returns True when the run should stop;
            ``stop.wait`` by default.
        report: Receives one readable line per tick and notable event.
    """
    stop = threading.Event() if stop is None else stop
    wait = stop.wait if wait is None else wait
    started = clock()
    done = 0
    events = 0
    severities: Counter[Severity] = Counter()
    tally = _Tally()
    try:
        while not stop.is_set():
            if ticks is not None and done >= ticks:
                break
            now = clock()
            if duration is not None and (now - started).total_seconds() >= duration:
                break
            done += 1
            produced = 0
            notable: list[str] = []
            for device in devices:
                batch = device.tick(now, interval, scenarios)
                if not batch:
                    continue
                produced += len(batch)
                severities.update(event.severity for event in batch)
                notable.extend(
                    _describe(event)
                    for event in batch
                    if _SEVERITY_ORDER.index(event.severity)
                    >= _SEVERITY_ORDER.index(Severity.WARNING)
                )
                tally.add(device.device_id, sink.send(device.device_id, batch))
            events += produced
            report(_tick_line(now, done, produced, tally.total()))
            for line in notable[:5]:
                report(f"          {line}")
            if len(notable) > 5:  # noqa: PLR2004
                report(f"          ... and {len(notable) - 5} more warnings and errors")
            if wait(interval):
                break
    finally:
        final = sink.close()
    sent = tally.total()
    delivery = Delivery(
        delivered=sent.delivered + final.delivered,
        dropped=sent.dropped + final.dropped,
        waiting=final.waiting,
        problem=final.problem or sent.problem,
    )
    return RunReport(ticks=done, events=events, delivery=delivery, severities=dict(severities))


class _Tally:
    """Delivery counts across devices: totals, and what still waits per device."""

    def __init__(self) -> None:
        self.delivered = 0
        self.dropped = 0
        self.waiting: dict[str, int] = {}
        self.problem: str | None = None

    def add(self, device_id: str, delivery: Delivery) -> None:
        self.delivered += delivery.delivered
        self.dropped += delivery.dropped
        self.waiting[device_id] = delivery.waiting
        if delivery.problem is not None:
            self.problem = delivery.problem

    def total(self) -> Delivery:
        return Delivery(self.delivered, self.dropped, sum(self.waiting.values()), self.problem)


def _tick_line(now: datetime, tick: int, produced: int, delivery: Delivery) -> str:
    line = (
        f"{now.astimezone().strftime('%H:%M:%S')}  tick {tick:<4} {produced:>3} events  "
        f"delivered {delivery.delivered}"
    )
    if delivery.dropped:
        line += f", not accepted {delivery.dropped}"
    if delivery.waiting:
        line += f", waiting {delivery.waiting}"
    if delivery.problem:
        line += f"  ({delivery.problem})"
    return line


def _describe(event: Event) -> str:
    return f"{event.source.device_id}  {event.severity.value:<8} {event.name}"
