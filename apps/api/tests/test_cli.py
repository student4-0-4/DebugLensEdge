"""The ``debuglens-api`` command-line entry point."""

import subprocess
import sys
from typing import Any

import pytest
import uvicorn
from uvicorn.importer import import_from_string

import debuglens_api
from debuglens_api.app import create_app
from debuglens_api.cli import APP_FACTORY, main


@pytest.fixture
def uvicorn_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_run(app: str, **kwargs: Any) -> None:
        calls.append((app, kwargs))

    monkeypatch.setattr(uvicorn, "run", fake_run)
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
