"""The debuglens-simulator command: runs, stops, stories, and registration."""

import json
import os
import stat
import subprocess
import sys
import threading
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from debuglens import Event
from debuglens_simulator.cli import main
from debuglens_simulator.devices import ALL_SCENARIOS, Device
from debuglens_simulator.runner import Delivery, PrintSink, run
from debuglens_simulator.tokens import TokenFileError, read_tokens, write_tokens


class CountingSink:
    """Records what it is sent; delivers everything."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, int]] = []
        self.closed = False

    def send(self, device_id: str, events: Sequence[Event]) -> Delivery:
        self.sent.append((device_id, len(events)))
        return Delivery(delivered=len(events))

    def close(self) -> Delivery:
        self.closed = True
        return Delivery()


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.now += timedelta(seconds=seconds)
        return False


def devices(count: int = 2) -> list[Device]:
    return [Device.create(f"sim-node-0{index}", seed=1) for index in range(1, count + 1)]


def test_a_run_stops_after_its_ticks_and_closes_the_sink() -> None:
    sink = CountingSink()
    clock = FakeClock()
    lines: list[str] = []

    report = run(
        devices(),
        ALL_SCENARIOS,
        sink,
        interval=5.0,
        ticks=4,
        clock=clock,
        wait=clock.wait,
        report=lines.append,
    )

    assert report.ticks == 4
    assert report.events == sum(count for _, count in sink.sent)
    assert report.delivery.delivered == report.events
    assert sink.closed
    assert len([line for line in lines if "tick" in line]) == 4


def test_a_run_stops_after_its_duration() -> None:
    clock = FakeClock()

    report = run(
        devices(1),
        ALL_SCENARIOS,
        CountingSink(),
        interval=10.0,
        duration=60.0,
        clock=clock,
        wait=clock.wait,
    )

    assert report.ticks == 6


def test_a_stop_request_ends_the_run_after_the_current_tick() -> None:
    stop = threading.Event()
    clock = FakeClock()
    sink = CountingSink()

    def wait(seconds: float) -> bool:
        clock.wait(seconds)
        stop.set()  # as Ctrl+C or SIGTERM would
        return stop.is_set()

    report = run(devices(), ALL_SCENARIOS, sink, interval=5.0, stop=stop, clock=clock, wait=wait)

    assert report.ticks == 1
    assert sink.closed


def test_a_dry_run_prints_valid_events(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["run", "--devices", "2", "--ticks", "3", "--interval", "1", "--dry-run"])

    out, err = capsys.readouterr()
    assert code == 0
    events = [Event.from_json(line) for line in out.splitlines()]
    assert {event.source.device_id for event in events} == {"sim-node-01", "sim-node-02"}
    assert "Simulating 2 devices (sim-node-01 to sim-node-02)" in err
    assert err.splitlines()[-1].startswith("Stopped after 3 intervals: ")


def test_a_story_dry_run_prints_its_events(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["story", "--dry-run", "--device", "edge-07"])

    out, _ = capsys.readouterr()
    assert code == 0
    events = [Event.from_json(line) for line in out.splitlines()]
    assert len(events) == 66
    assert {event.source.device_id for event in events} == {"edge-07"}


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["run", "--devices", "0"], "must be at least 1"),
        (["run", "--devices", "1001"], "must be at most 1000"),
        (["run", "--interval", "0"], "must be above 0"),
        (["run", "--scenarios", "weather"], "unknown scenarios: weather"),
        (["run", "--ticks", "x"], "must be a whole number"),
    ],
)
def test_invalid_options_are_refused(
    arguments: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exited:
        main(arguments)

    assert exited.value.code == 2
    assert message in capsys.readouterr().err


def test_an_invalid_prefix_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["run", "--prefix", "bad name", "--dry-run", "--ticks", "1"])

    assert code == 2
    assert "is not a valid device id" in capsys.readouterr().err


def test_a_missing_token_file_is_explained(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["run", "--ticks", "1", "--tokens-file", str(tmp_path / "none.toml")])

    assert code == 2
    assert "create it with 'debuglens-simulator register'" in capsys.readouterr().err


def test_a_story_without_a_token_is_explained(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DEBUGLENS_TOKEN", raising=False)

    assert main(["story"]) == 2
    assert "set DEBUGLENS_TOKEN to the token of gateway-01" in capsys.readouterr().err


def test_plain_http_to_another_machine_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tokens = tmp_path / "tokens.toml"
    write_tokens(tokens, {"sim-node-01": "dlt_" + "a" * 43})

    code = main(
        [
            "run",
            "--devices",
            "1",
            "--ticks",
            "1",
            "--api-url",
            "http://192.0.2.10:8000",
            "--tokens-file",
            str(tokens),
        ]
    )

    assert code == 2
    err = capsys.readouterr().err
    assert "https" in err
    assert "a" * 43 not in err


# -- token files ------------------------------------------------------------------


def test_token_files_round_trip_and_are_private(tmp_path: Path) -> None:
    path = tmp_path / "tokens.toml"
    tokens = {"sim-node-01": "dlt_" + "a" * 43, "sim-node-02": "dlt_" + "b" * 43}

    write_tokens(path, tokens)

    assert read_tokens(path, ["sim-node-02"]) == {"sim-node-02": tokens["sim-node-02"]}
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with pytest.raises(TokenFileError, match="already exists"):
        write_tokens(path, tokens)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not toml [", "is not valid TOML"),
        ("[other]\n", r"exactly one table, \[tokens\]"),
        ('[tokens]\n"sim-node-02" = "dlt_x"\n', "has no token for sim-node-01"),
    ],
)
def test_unusable_token_files_are_refused_without_tokens(
    tmp_path: Path, content: str, message: str
) -> None:
    path = tmp_path / "tokens.toml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(TokenFileError, match=message) as refused:
        read_tokens(path, ["sim-node-01"])

    assert "dlt_x" not in str(refused.value)


# -- registration ----------------------------------------------------------------------


def test_register_writes_the_tokens_without_printing_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        token = f"dlt_{command[-1].replace('-', '_'):_<43}"[:47]
        return subprocess.CompletedProcess(command, 0, stdout=f"{token}\n", stderr="Registered")

    monkeypatch.setattr(subprocess, "run", fake_run)
    path = tmp_path / "tokens.toml"

    code = main(["register", "--devices", "2", "--tokens-file", str(path)])

    out, err = capsys.readouterr()
    assert code == 0
    assert [command[1:] for command in calls] == [
        ["-m", "debuglens_api", "devices", "add", "sim-node-01"],
        ["-m", "debuglens_api", "devices", "add", "sim-node-02"],
    ]
    assert calls[0][0] == sys.executable
    tokens = read_tokens(path, ["sim-node-01", "sim-node-02"])
    assert all(token.startswith("dlt_sim_node_0") for token in tokens.values())
    for token in tokens.values():
        assert token not in out + err
    assert "Registered 2 devices; their tokens are in" in err


def test_register_stops_at_the_first_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if command[-1] == "sim-node-02":
            return subprocess.CompletedProcess(
                command, 1, stdout="", stderr="error: device 'sim-node-02' is already registered"
            )
        return subprocess.CompletedProcess(command, 0, stdout="dlt_" + "c" * 43, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    path = tmp_path / "tokens.toml"

    code = main(["register", "--devices", "3", "--tokens-file", str(path)])

    err = capsys.readouterr().err
    assert code == 1
    assert (
        "registering sim-node-02 failed: error: device 'sim-node-02' is already registered" in err
    )
    assert list(read_tokens(path, ["sim-node-01"])) == ["sim-node-01"]
    assert "c" * 43 not in err


def test_print_sink_lines_are_json(tmp_path: Path) -> None:
    path = tmp_path / "out.jsonl"
    with path.open("w", encoding="utf-8") as stream:
        sink = PrintSink(stream)
        events = Device.create("sim-node-01", seed=1).tick(FakeClock()(), 5.0, ALL_SCENARIOS)
        assert sink.send("sim-node-01", events).delivered == len(events)
        sink.close()

    assert [json.loads(line)["kind"] for line in path.read_text(encoding="utf-8").splitlines()]
