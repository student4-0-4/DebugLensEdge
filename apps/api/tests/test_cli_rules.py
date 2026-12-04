"""``debuglens-api rules check``, and refusing to serve with invalid rule files (ADR-012)."""

import logging
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from debuglens_api.app import create_app
from debuglens_api.cli import main
from debuglens_api.config import Settings

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
EXAMPLE_RULES = REPOSITORY_ROOT / "examples" / "rules"


def run(capsys: pytest.CaptureFixture[str], *arguments: str) -> tuple[int, str, str]:
    code = main(list(arguments))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_the_example_rules_are_valid(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run(capsys, "rules", "check", str(EXAMPLE_RULES))

    assert code == 0
    lines = out.splitlines()
    assert lines[0].split() == ["RULE", "ID", "SEVERITY", "THRESHOLD", "WINDOW", "ENABLED", "FILE"]
    assert lines[1].split() == [
        "auth.repeated-failures",
        "warning",
        "5",
        "300",
        "s",
        "yes",
        "authentication.toml",
    ]
    # The rules, a blank line, the hypothesis rules, a blank line, and the detectors.
    assert len(lines) == 9 + 1 + 4 + 1 + 3
    assert lines[9] == ""
    assert lines[10].split() == [
        "HYPOTHESIS",
        "ID",
        "CAUSE",
        "EFFECT",
        "MAX",
        "DELAY",
        "SAME",
        "DEVICE",
        "FILE",
    ]
    assert lines[11].split() == [
        "health.heat-causes-errors",
        "health.overheating",
        "health.error-burst",
        "1800",
        "s",
        "yes",
        "hypotheses.toml",
    ]
    assert lines[14] == ""
    assert lines[15].split() == [
        "DETECTOR",
        "ID",
        "METRIC",
        "METHOD",
        "BASELINE",
        "THRESHOLD",
        "ENABLED",
        "FILE",
    ]
    assert lines[16].split() == [
        "health.temperature-anomaly",
        "temperature",
        "mad",
        "20-60",
        "readings",
        "3.5",
        "yes",
        "anomalies.toml",
    ]
    assert f"Rules directory: {EXAMPLE_RULES}" in err
    assert (
        "8 rules, 3 hypotheses, and 2 anomaly detectors in 5 files are valid; 7 rules and "
        "2 anomaly detectors are enabled."
    ) in err


def test_without_hypothesis_rules_only_rules_are_listed(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    (tmp_path / "auth.toml").write_bytes((EXAMPLE_RULES / "authentication.toml").read_bytes())

    code, out, err = run(capsys, "rules", "check", str(tmp_path))

    assert code == 0
    assert len(out.splitlines()) == 3
    assert "2 rules in 1 file are valid; 1 is enabled." in err


def test_the_configured_directory_is_checked_by_default(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_RULES_DIR", str(EXAMPLE_RULES))

    code, out, _ = run(capsys, "rules", "check")

    assert code == 0
    assert "auth.repeated-failures" in out


def test_without_a_rules_directory_there_is_nothing_to_check(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, err = run(capsys, "rules", "check")

    assert (code, out) == (0, "")
    assert "No rules directory is configured (DEBUGLENS_API_RULES_DIR)" in err
    assert "for example examples/rules" in err


def test_an_empty_directory_has_no_rules(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code, out, err = run(capsys, "rules", "check", str(tmp_path))

    assert (code, out) == (0, "")
    assert "holds no rule files" in err


def test_problems_are_listed_and_fail_the_check(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    (tmp_path / "bad.toml").write_text(
        'format_version = 1\n[[rules]]\nid = "x"\ntitle = "X"\nseverity = "fatal"\n'
        '[rules.match]\nkind = "log"\n',
        encoding="utf-8",
    )
    (tmp_path / "broken.toml").write_text("[[rules", encoding="utf-8")

    code, out, err = run(capsys, "rules", "check", str(tmp_path))

    assert (code, out) == (1, "")
    assert "error: bad.toml: rules[0] (x).severity: is required; use one of" in err
    assert "error: broken.toml: is not valid TOML" in err
    assert "Found 2 problems: the API does not start with these rule files." in err


def test_the_server_refuses_to_start_with_invalid_rules(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "bad.toml").write_text("format_version = 1\n", encoding="utf-8")
    monkeypatch.setenv("DEBUGLENS_API_RULES_DIR", str(tmp_path))

    def must_not_run(*_: object, **__: object) -> None:
        pytest.fail("the server was started")

    monkeypatch.setattr(uvicorn, "run", must_not_run)

    code, _, err = run(capsys)

    assert code == 2
    assert "Invalid detection rules (DEBUGLENS_API_RULES_DIR):" in err
    assert (
        "bad.toml: rules: must hold at least one [[rules]], [[hypotheses]], or [[anomalies]] table"
        in err
    )


def test_the_api_says_how_to_load_rules_when_none_are_configured(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        caplog.at_level(logging.INFO, logger="debuglens_api.app"),
        TestClient(create_app(Settings())),
    ):
        pass

    [record] = [r for r in caplog.records if "detection rules not configured" in r.getMessage()]
    assert record.getMessage() == (
        "detection rules not configured; no rules are evaluated. Set DEBUGLENS_API_RULES_DIR "
        "to a directory of rule files, for example examples/rules"
    )
