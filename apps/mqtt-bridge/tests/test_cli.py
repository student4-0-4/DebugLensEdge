"""The ``debuglens-mqtt-bridge`` command: startup checks before connecting anywhere."""

import subprocess
import sys
from pathlib import Path

import pytest

import debuglens_mqtt_bridge
from debuglens_mqtt_bridge.cli import main

TOKEN = "dlt_" + "B" * 43


def test_the_version_is_reported(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])

    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == (
        f"debuglens-mqtt-bridge {debuglens_mqtt_bridge.__version__}"
    )


def test_a_missing_token_file_setting_stops_the_bridge(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2

    assert "DEBUGLENS_BRIDGE_TOKENS_FILE" in capsys.readouterr().err


def test_an_unusable_token_file_stops_the_bridge(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setenv("DEBUGLENS_BRIDGE_TOKENS_FILE", str(tmp_path / "missing.toml"))

    assert main([]) == 2

    assert "does not exist" in capsys.readouterr().err


def test_plain_http_to_a_remote_api_stops_the_bridge(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    tokens = tmp_path / "tokens.toml"
    tokens.write_text(f'[tokens]\n"node-1" = "{TOKEN}"\n', encoding="utf-8")
    monkeypatch.setenv("DEBUGLENS_BRIDGE_TOKENS_FILE", str(tokens))
    monkeypatch.setenv("DEBUGLENS_BRIDGE_API_URL", "http://gateway.example:8000")

    assert main([]) == 2

    error = capsys.readouterr().err
    assert "DEBUGLENS_BRIDGE_API_ALLOW_INSECURE_HTTP" in error
    assert TOKEN not in error


def test_the_module_entry_point_reports_the_version() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "debuglens_mqtt_bridge", "--version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == f"debuglens-mqtt-bridge {debuglens_mqtt_bridge.__version__}"
