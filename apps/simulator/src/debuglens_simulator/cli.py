"""The ``debuglens-simulator`` command: run, story, and register.

``run`` simulates devices until it is stopped (Ctrl+C), for a duration, or
for a number of intervals; ``story`` sends the events of one incident;
``register`` registers the simulated devices on the API host and writes their
token file. Defaults stay on this machine: the API at http://127.0.0.1:8000.
"""

import argparse
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Final

from debuglens import EventValidationError, Severity, Source
from debuglens_simulator import __version__
from debuglens_simulator.devices import ALL_SCENARIOS, Device, Scenario, device_ids
from debuglens_simulator.runner import ApiSink, Delivery, PrintSink, RunReport, Sink, run
from debuglens_simulator.story import STORY_DEVICE, incident_story
from debuglens_simulator.tokens import TokenFileError, read_tokens, write_tokens

DEFAULT_API_URL: Final = "http://127.0.0.1:8000"
DEFAULT_TOKENS_FILE: Final = Path("simulator-tokens.toml")
DEFAULT_PREFIX: Final = "sim-node"
MAX_DEVICES: Final = 1000
_USAGE_ERROR: Final = 2
_DELIVERY_PROBLEM: Final = 1


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line; return the exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return _run(args)
        if args.command == "story":
            return _story(args)
        return _register(args)
    except (TokenFileError, ValueError) as error:
        print(f"debuglens-simulator: {error}", file=sys.stderr)
        return _USAGE_ERROR


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="debuglens-simulator",
        description="Simulated IoT devices that send events to a DebugLens API.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    simulate = commands.add_parser("run", help="simulate devices until stopped (Ctrl+C)")
    _device_options(simulate)
    simulate.add_argument(
        "--interval", type=_positive, default=5.0, help="seconds between readings (default 5)"
    )
    simulate.add_argument("--duration", type=_positive, help="stop after this many seconds")
    simulate.add_argument("--ticks", type=_count, help="stop after this many intervals")
    simulate.add_argument(
        "--scenarios",
        type=_scenarios,
        default=ALL_SCENARIOS,
        help="comma-separated: " + ",".join(s.value for s in Scenario) + ", or all (default)",
    )
    simulate.add_argument("--seed", type=int, default=1, help="seed of the devices (default 1)")
    _delivery_options(simulate)
    simulate.add_argument("--quiet", action="store_true", help="print the summary only")

    story = commands.add_parser("story", help="send the events of one realistic incident")
    story.add_argument(
        "--device", default=STORY_DEVICE, help=f"the device that tells it (default {STORY_DEVICE})"
    )
    story.add_argument("--seed", type=int, default=1, help="seed of the story (default 1)")
    _delivery_options(story, tokens_optional=True)

    register = commands.add_parser(
        "register", help="register the simulated devices on the API host (debuglens-api)"
    )
    _device_options(register)
    register.add_argument(
        "--tokens-file",
        type=Path,
        default=DEFAULT_TOKENS_FILE,
        help=f"the token file to create (default {DEFAULT_TOKENS_FILE})",
    )
    return parser


def _device_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--devices", type=_device_count, default=3, help="number of devices (default 3)"
    )
    parser.add_argument(
        "--prefix",
        default=DEFAULT_PREFIX,
        help=f"device ids are <prefix>-01, <prefix>-02, ... (default {DEFAULT_PREFIX})",
    )


def _delivery_options(parser: argparse.ArgumentParser, *, tokens_optional: bool = False) -> None:
    parser.add_argument(
        "--api-url",
        default=os.environ.get("DEBUGLENS_API_URL", DEFAULT_API_URL),
        help=f"the API (default DEBUGLENS_API_URL or {DEFAULT_API_URL}); plain HTTP only to "
        "this machine",
    )
    default = "DEBUGLENS_TOKEN" if tokens_optional else str(DEFAULT_TOKENS_FILE)
    parser.add_argument(
        "--tokens-file",
        type=Path,
        default=None if tokens_optional else DEFAULT_TOKENS_FILE,
        help=f"the devices' token file (default {default})",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print the events as JSON lines; send nothing"
    )


# -- commands -----------------------------------------------------------------------


def _run(args: argparse.Namespace) -> int:
    ids = _checked_ids(args.devices, args.prefix)
    scenarios: frozenset[Scenario] = args.scenarios
    sink: Sink = (
        PrintSink() if args.dry_run else ApiSink(args.api_url, read_tokens(args.tokens_file, ids))
    )
    devices = [Device.create(device_id, args.seed) for device_id in ids]
    names = "all" if scenarios == ALL_SCENARIOS else ", ".join(sorted(s.value for s in scenarios))
    target = "standard output (dry run)" if args.dry_run else args.api_url
    _note(
        f"Simulating {_plural(len(ids), 'device')} ({ids[0]} to {ids[-1]}), scenarios: {names}, "
        f"every {args.interval:g} s, seed {args.seed}; events go to {target}. "
        "Stop with Ctrl+C."
    )
    quiet = args.quiet or args.dry_run
    with _stop_on_signals() as stop:
        report = run(
            devices,
            scenarios,
            sink,
            interval=args.interval,
            ticks=args.ticks,
            duration=args.duration,
            stop=stop,
            clock=lambda: datetime.now(UTC),
            report=(lambda _: None) if quiet else _note,
        )
    _note(_summary(report))
    return _exit_code(report)


def _story(args: argparse.Namespace) -> int:
    (device_id,) = _checked_ids(1, args.device, exact=True)
    events = incident_story(datetime.now(UTC), device_id=device_id, seed=args.seed)
    sink: Sink
    if args.dry_run:
        sink = PrintSink()
    else:
        sink = ApiSink(args.api_url, {device_id: _story_token(args, device_id)})
    delivery = sink.send(device_id, events)
    final = sink.close()
    report = RunReport(
        ticks=1,
        events=len(events),
        delivery=Delivery(
            delivered=delivery.delivered + final.delivered,
            dropped=delivery.dropped + final.dropped,
            waiting=final.waiting,
            problem=final.problem or delivery.problem,
        ),
        severities={},
    )
    if args.dry_run:
        return 0
    _note(
        f"Sent the story of {device_id}: {_plural(len(events), 'event')} over the last 30 "
        f"minutes; delivered {report.delivery.delivered}."
    )
    if report.delivery.delivered == len(events):
        _note(
            "With the example rules (DEBUGLENS_API_RULES_DIR=examples/rules), the API turns them "
            "into one incident within a few seconds: see the Incidents page of the dashboard."
        )
    return _exit_code(report)


def _story_token(args: argparse.Namespace, device_id: str) -> str:
    if args.tokens_file is not None:
        return read_tokens(args.tokens_file, [device_id])[device_id]
    token = os.environ.get("DEBUGLENS_TOKEN", "")
    if not token:
        raise TokenFileError(
            f"set DEBUGLENS_TOKEN to the token of {device_id} (printed by 'debuglens-api devices "
            f"add {device_id}'), or pass --tokens-file"
        )
    return token


def _register(args: argparse.Namespace) -> int:
    ids = _checked_ids(args.devices, args.prefix)
    path: Path = args.tokens_file
    if path.exists():
        raise TokenFileError(
            f"the token file {path} already exists; delete it, or choose another --tokens-file"
        )
    tokens: dict[str, str] = {}
    for device_id in ids:
        completed = subprocess.run(  # noqa: S603 - a fixed command, no shell
            [sys.executable, "-m", "debuglens_api", "devices", "add", device_id],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        if completed.returncode != 0:
            reason = (completed.stderr.strip().splitlines() or ["no message"])[-1]
            print(
                f"debuglens-simulator: registering {device_id} failed: {reason}",
                file=sys.stderr,
            )
            if "No module named" in completed.stderr:
                print(
                    "debuglens-simulator: 'register' runs 'debuglens-api devices add' and needs "
                    "debuglens-api installed on this host, the API host.",
                    file=sys.stderr,
                )
            break
        tokens[device_id] = completed.stdout.strip()
    if tokens:
        write_tokens(path, tokens)
        _note(
            f"Registered {_plural(len(tokens), 'device')}; their tokens are in {path} (keep it "
            "private)."
        )
    return 0 if len(tokens) == len(ids) else _DELIVERY_PROBLEM


# -- helpers ------------------------------------------------------------------------


@contextmanager
def _stop_on_signals() -> Iterator[threading.Event]:
    """An event set by Ctrl+C or SIGTERM, so that a run ends after its current interval."""
    stop = threading.Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop.set()

    previous = {sig: signal.signal(sig, request_stop) for sig in _stop_signals()}
    try:
        yield stop
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _stop_signals() -> list[signal.Signals]:
    signals = [signal.SIGINT]
    if hasattr(signal, "SIGTERM"):
        signals.append(signal.SIGTERM)
    return signals


def _checked_ids(count: int, prefix: str, *, exact: bool = False) -> list[str]:
    ids = [prefix] if exact else device_ids(count, prefix)
    for device_id in ids:
        try:
            Source(device_id=device_id)
        except EventValidationError:
            raise ValueError(
                f"{device_id!r} is not a valid device id: letters, digits, and . _ : @ / -, "
                "starting with a letter or digit, at most 128 characters"
            ) from None
    return ids


def _summary(report: RunReport) -> str:
    delivery = report.delivery
    warnings = sum(
        count
        for severity, count in report.severities.items()
        if severity in (Severity.WARNING, Severity.ERROR, Severity.CRITICAL)
    )
    text = (
        f"Stopped after {_plural(report.ticks, 'interval')}: "
        f"{_plural(report.events, 'event')} ({warnings} warnings or worse), "
        f"{delivery.delivered} delivered"
    )
    if delivery.dropped:
        text += f", {delivery.dropped} not accepted"
    if delivery.waiting:
        text += f", {delivery.waiting} still waiting (not delivered)"
    if delivery.problem:
        text += f"; last problem: {delivery.problem}"
    return text + "."


def _exit_code(report: RunReport) -> int:
    delivery = report.delivery
    return _DELIVERY_PROBLEM if delivery.dropped or delivery.waiting else 0


def _note(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _positive(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number") from None
    if not 0 < value <= 86_400:  # noqa: PLR2004
        raise argparse.ArgumentTypeError("must be above 0 and at most 86400")
    return value


def _count(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _device_count(text: str) -> int:
    value = _count(text)
    if value > MAX_DEVICES:
        raise argparse.ArgumentTypeError(f"must be at most {MAX_DEVICES}")
    return value


def _scenarios(text: str) -> frozenset[Scenario]:
    names = {name.strip() for name in text.split(",") if name.strip()}
    if names == {"all"}:
        return ALL_SCENARIOS
    known = {scenario.value: scenario for scenario in Scenario}
    unknown = sorted(names - set(known))
    if unknown or not names:
        raise argparse.ArgumentTypeError(
            f"unknown scenarios: {', '.join(unknown) or '(none given)'}; use "
            + ", ".join(known)
            + ", or all"
        )
    return frozenset(known[name] for name in names)
