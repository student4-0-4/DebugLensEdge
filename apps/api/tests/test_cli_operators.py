"""``debuglens-api operators``, and deleting devices with ``debuglens-api devices delete``."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from debuglens import Event, Severity, Source, TelemetryPayload
from debuglens_api.cli import main
from debuglens_api.devices import register_device
from debuglens_api.operators import authenticate_operator
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.rules.model import Condition, Operator, Rule
from debuglens_api.security.tokens import is_well_formed_operator_token
from debuglens_api.storage.sqlite import SqliteStore


def run(capsys: pytest.CaptureFixture[str], *arguments: str) -> tuple[int, str, str]:
    code = main(list(arguments))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def with_store(database: Path) -> SqliteStore:
    return SqliteStore.open(database)


# -- operators --------------------------------------------------------------


def test_add_prints_only_the_operator_token(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    code, out, err = run(capsys, "operators", "add", "alice")

    assert code == 0
    token = out.removesuffix("\n")
    assert is_well_formed_operator_token(token)
    assert "Registered operator 'alice'" in err
    assert "sign in to the dashboard" in err
    assert token not in err
    store = with_store(database)
    try:
        operator = authenticate_operator(store, token)
        assert operator is not None
        assert operator.name == "alice"
    finally:
        store.close()


def test_list_shows_operators_without_tokens(capsys: pytest.CaptureFixture[str]) -> None:
    _, token_out, _ = run(capsys, "operators", "add", "bob")
    run(capsys, "operators", "add", "alice")
    run(capsys, "operators", "revoke", "bob")

    code, out, err = run(capsys, "operators", "list")

    assert code == 0
    header, *rows = [line.split() for line in out.splitlines()]
    assert header == ["NAME", "ROLE", "STATUS", "REGISTERED", "TOKEN", "ISSUED"]
    assert [tuple(row[:3]) for row in rows] == [
        ("alice", "viewer", "active"),
        ("bob", "viewer", "revoked"),
    ]
    assert token_out.strip() not in out + err


def test_list_without_operators_explains_how_to_add_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, err = run(capsys, "operators", "list")

    assert (code, out) == (0, "")
    assert "debuglens-api operators add" in err


def test_rotate_prints_a_new_token(capsys: pytest.CaptureFixture[str], database: Path) -> None:
    old = run(capsys, "operators", "add", "alice")[1].strip()

    code, out, err = run(capsys, "operators", "rotate", "alice")

    new = out.strip()
    assert code == 0
    assert new != old
    assert "previous token no longer works" in err
    store = with_store(database)
    try:
        assert authenticate_operator(store, old) is None
        assert authenticate_operator(store, new) is not None
    finally:
        store.close()


def test_duplicate_and_unknown_operators_are_reported(capsys: pytest.CaptureFixture[str]) -> None:
    run(capsys, "operators", "add", "alice")

    duplicate = run(capsys, "operators", "add", "alice")
    unknown = run(capsys, "operators", "revoke", "nobody")

    assert duplicate[0] == 1
    assert duplicate[1] == ""
    assert "already registered" in duplicate[2]
    assert unknown[0] == 1
    assert "no operator 'nobody' is registered" in unknown[2]


def test_an_invalid_operator_name_is_a_usage_error(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["operators", "add", "two words"])

    assert excinfo.value.code == 2
    assert "invalid operator name" in capsys.readouterr().err
    assert not database.exists()


# -- deleting devices -------------------------------------------------------


def store_two_events(database: Path) -> None:
    store = with_store(database)
    try:
        register_device(store, "node-1")
        store.store_events(
            "node-1",
            [
                Event(
                    name="sensor.temperature",
                    source=Source(device_id="node-1"),
                    payload=TelemetryPayload(metric="temperature", value=value),
                )
                for value in (1.0, 2.0)
            ],
            datetime.now(UTC),
        )
    finally:
        store.close()


def test_deleting_a_device_needs_confirmation(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    store_two_events(database)

    code, out, err = run(capsys, "devices", "delete", "node-1")

    assert (code, out) == (1, "")
    assert (
        "permanently deletes device 'node-1', its token, its 2 stored events, and its 0 findings"
        in err
    )
    assert "--yes" in err
    store = with_store(database)
    try:
        assert store.count_events("node-1") == 2
    finally:
        store.close()


def test_a_confirmed_deletion_removes_the_device_its_events_and_findings(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    store_two_events(database)
    every_event = Rule(
        "every.event",
        "Every event",
        Severity.INFO,
        (Condition("kind", Operator.EQUALS, "telemetry"),),
    )
    store = with_store(database)
    try:
        evaluate_pending_events(store, [every_event], datetime.now(UTC))
    finally:
        store.close()

    code, _, err = run(capsys, "devices", "delete", "node-1", "--yes")

    assert code == 0
    assert "Deleted device 'node-1', its 2 stored events, and its 1 finding." in err
    store = with_store(database)
    try:
        assert store.list_devices() == []
        assert store.count_events() == 0
        assert store.count_findings() == 0
    finally:
        store.close()


@pytest.mark.parametrize("confirm", [[], ["--yes"]])
def test_deleting_an_unknown_device_is_reported(
    capsys: pytest.CaptureFixture[str], confirm: list[str]
) -> None:
    code, _, err = run(capsys, "devices", "delete", "node-9", *confirm)

    assert code == 1
    assert "no device 'node-9' is registered" in err
