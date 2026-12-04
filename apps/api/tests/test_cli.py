"""The ``debuglens-api`` command-line entry point."""

import logging
import socket
import subprocess
import sys
from typing import Any

import pytest
import uvicorn
from uvicorn.importer import import_from_string

import debuglens_api
from debuglens_api import cli
from debuglens_api.app import create_app
from debuglens_api.cli import APP_FACTORY, main


@pytest.fixture
def uvicorn_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_run(app: str, **kwargs: Any) -> None:
        calls.append((app, kwargs))

    monkeypatch.setattr(uvicorn, "run", fake_run)
    # The server is not started, so its port need not be free on this machine;
    # test_port_check.py and the tests below check the port check itself.
    monkeypatch.setattr(cli, "listen_problem", lambda *_: None)
    return calls


def test_serves_the_app_factory_with_safe_defaults(
    uvicorn_calls: list[tuple[str, dict[str, Any]]],
) -> None:
    assert main([]) == 0

    [(app, options)] = uvicorn_calls
    assert app == APP_FACTORY
    assert options["factory"] is True
    assert options["host"] == "127.0.0.1"
    assert options["port"] == 8000
    assert options["reload"] is False
    assert options["log_config"] is None
    assert options["access_log"] is False
    assert options["server_header"] is False


def test_command_line_options_override_settings(
    uvicorn_calls: list[tuple[str, dict[str, Any]]],
) -> None:
    assert main(["--host", "127.0.0.2", "--port", "9001", "--reload"]) == 0

    [(_, options)] = uvicorn_calls
    assert options["host"] == "127.0.0.2"
    assert options["port"] == 9001
    assert options["reload"] is True
    assert options["reload_dirs"]


def test_invalid_configuration_exits_with_a_helpful_message(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    uvicorn_calls: list[tuple[str, dict[str, Any]]],
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_PORT", "eighty")

    assert main([]) == 2

    assert "DEBUGLENS_API_PORT" in capsys.readouterr().err
    assert uvicorn_calls == []


def test_reload_is_refused_outside_development(
    monkeypatch: pytest.MonkeyPatch, uvicorn_calls: list[tuple[str, dict[str, Any]]]
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_ENVIRONMENT", "production")

    with pytest.raises(SystemExit) as excinfo:
        main(["--reload"])

    assert excinfo.value.code == 2
    assert uvicorn_calls == []


def test_out_of_range_ports_are_refused(uvicorn_calls: list[tuple[str, dict[str, Any]]]) -> None:
    with pytest.raises(SystemExit):
        main(["--port", "70000"])

    assert uvicorn_calls == []


def test_a_port_in_use_stops_the_server_before_it_starts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    started: list[str] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: started.append(app))

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = int(listener.getsockname()[1])
        code = main(["--port", str(port)])

    assert code == 1
    assert started == []
    err = capsys.readouterr().err
    assert err.startswith(
        f"error: the API cannot start: port {port} on 127.0.0.1 is already in use"
    )
    assert "--port or DEBUGLENS_API_PORT" in err


def test_a_free_port_lets_the_server_start(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[str] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: started.append(app))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])

    assert main(["--port", str(port)]) == 0
    assert started == [APP_FACTORY]


def test_app_factory_import_string_resolves() -> None:
    assert import_from_string(APP_FACTORY) is create_app


def test_module_entry_point_reports_the_version() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "debuglens_api", "--version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == f"debuglens-api {debuglens_api.__version__}"


def test_unknown_variables_are_logged_at_startup_by_name_only(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    uvicorn_calls: list[tuple[str, dict[str, Any]]],
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_RULES_IR", "examples/rules")
    monkeypatch.setenv("DEBUGLENS_API_AI_ANTHROPIC_KEY", "secret-looking-value")

    with caplog.at_level(logging.WARNING, logger="debuglens_api.cli"):
        assert main([]) == 0

    [warning] = [r for r in caplog.records if r.name == "debuglens_api.cli"]
    assert warning.getMessage() == (
        "unknown DEBUGLENS_API_* variables are ignored; check their spelling"
    )
    assert warning.__dict__["variables"] == [
        "DEBUGLENS_API_AI_ANTHROPIC_KEY",
        "DEBUGLENS_API_RULES_IR",
    ]
    assert "secret-looking-value" not in str([r.__dict__ for r in caplog.records])
    assert len(uvicorn_calls) == 1


@pytest.mark.usefixtures("uvicorn_calls")
def test_no_warning_without_unknown_variables(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="debuglens_api.cli"):
        assert main([]) == 0

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_commands_warn_about_unknown_variables_on_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_DATA_DIRECTORY", "elsewhere")

    assert main(["devices", "list"]) == 0

    err = capsys.readouterr().err
    assert (
        "warning: unknown variables are ignored; check their spelling (.env.example lists "
        "every setting): DEBUGLENS_API_DATA_DIRECTORY\n"
    ) in err
    assert "elsewhere" not in err


def test_a_misspelled_name_is_named_next_to_the_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    uvicorn_calls: list[tuple[str, dict[str, Any]]],
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_AI_MODEL", "llama3.2")
    monkeypatch.setenv("DEBUGLENS_API_AI_PROVIDR", "ollama")

    assert main([]) == 2

    err = capsys.readouterr().err
    assert "Invalid DebugLens API configuration:" in err
    assert "check their spelling" in err
    assert err.rstrip().endswith("DEBUGLENS_API_AI_PROVIDR")
    assert uvicorn_calls == []
