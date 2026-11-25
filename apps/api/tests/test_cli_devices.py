"""``debuglens-api devices``: registering and managing the devices allowed to send events."""

import socket
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from postgresql_testing import PostgresqlDatabase

from debuglens import Event, Source, TelemetryPayload
from debuglens_api.cli import main
from debuglens_api.devices import authenticate_device
from debuglens_api.security.tokens import is_well_formed_token
from debuglens_api.storage.postgresql import PostgresqlStore
from debuglens_api.storage.sqlite import SqliteStore


def devices(capsys: pytest.CaptureFixture[str], *arguments: str) -> tuple[int, str, str]:
    """Run ``debuglens-api devices <arguments>``; return exit code, stdout, and stderr."""
    code = main(["devices", *arguments])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def token_from(output: str) -> str:
    token = output.removesuffix("\n")
    assert is_well_formed_token(token), output
    return token


def open_store(database: Path) -> SqliteStore:
    return SqliteStore.open(database)


def test_add_prints_only_the_token_on_standard_output(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    code, out, err = devices(capsys, "add", "node-1")

    assert code == 0
    token = token_from(out)
    assert "Registered device 'node-1'" in err
    assert "shown only once" in err
    assert str(database.resolve()) in err
    assert token not in err
    store = open_store(database)
    try:
        device = authenticate_device(store, token)
        assert device is not None
        assert device.device_id == "node-1"
    finally:
        store.close()


def test_adding_a_registered_device_fails_and_keeps_its_token(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    _, out, _ = devices(capsys, "add", "node-1")
    token = token_from(out)

    code, out, err = devices(capsys, "add", "node-1")

    assert code == 1
    assert out == ""
    assert "already registered" in err
    assert "devices rotate node-1" in err
    store = open_store(database)
    try:
        assert authenticate_device(store, token) is not None
    finally:
        store.close()


def test_an_invalid_device_id_is_a_usage_error(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["devices", "add", "not a valid id"])

    assert excinfo.value.code == 2
    assert "invalid device id" in capsys.readouterr().err
    assert not database.exists()


def test_list_shows_status_token_age_and_event_counts(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    tokens = [
        token_from(devices(capsys, "add", device_id)[1]) for device_id in ("node-b", "node-a")
    ]
    devices(capsys, "revoke", "node-b")
    store = open_store(database)
    try:
        store.store_events(
            "node-a",
            [
                Event(
                    name="sensor.temperature",
                    source=Source(device_id="node-a"),
                    payload=TelemetryPayload(metric="temperature", value=value, unit="Cel"),
                )
                for value in (20.0, 21.0)
            ],
            datetime.now(UTC),
        )
    finally:
        store.close()

    code, out, err = devices(capsys, "list")

    assert code == 0
    header, *rows = [line.split() for line in out.splitlines()]
    assert header == [
        "DEVICE",
        "ID",
        "STATUS",
        "REGISTERED",
        "TOKEN",
        "ISSUED",
        "LAST",
        "RECEIVED",
        "EVENTS",
    ]
    assert [(row[0], row[1], row[5]) for row in rows] == [
        ("node-a", "active", "2"),
        ("node-b", "revoked", "0"),
    ]
    for row in rows:
        datetime.strptime(row[2], "%Y-%m-%dT%H:%M:%SZ")  # noqa: DTZ007 - format check only
    datetime.strptime(rows[0][4], "%Y-%m-%dT%H:%M:%SZ")  # noqa: DTZ007 - node-a received events
    assert rows[1][4] == "-"  # node-b received none
    assert all(token not in out + err for token in tokens)


def test_list_without_devices_explains_how_to_register_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, err = devices(capsys, "list")

    assert code == 0
    assert out == ""
    assert "debuglens-api devices add" in err


def test_rotate_prints_a_new_token_and_disables_the_previous_one(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    old_token = token_from(devices(capsys, "add", "node-1")[1])

    code, out, err = devices(capsys, "rotate", "node-1")

    assert code == 0
    new_token = token_from(out)
    assert new_token != old_token
    assert "previous token no longer works" in err
    store = open_store(database)
    try:
        assert authenticate_device(store, old_token) is None
        assert authenticate_device(store, new_token) is not None
    finally:
        store.close()


def test_revoke_disables_the_token(capsys: pytest.CaptureFixture[str], database: Path) -> None:
    token = token_from(devices(capsys, "add", "node-1")[1])

    code, out, err = devices(capsys, "revoke", "node-1")

    assert code == 0
    assert out == ""
    assert "Revoked device 'node-1'" in err
    store = open_store(database)
    try:
        assert authenticate_device(store, token) is None
    finally:
        store.close()


@pytest.mark.parametrize("action", ["rotate", "revoke"])
def test_unknown_devices_are_reported(capsys: pytest.CaptureFixture[str], action: str) -> None:
    code, out, err = devices(capsys, action, "node-9")

    assert code == 1
    assert out == ""
    assert "no device 'node-9' is registered" in err


@pytest.mark.parametrize("option", [["--port", "9000"], ["--host", "127.0.0.2"], ["--reload"]])
def test_server_options_are_refused_with_device_commands(
    capsys: pytest.CaptureFixture[str], option: list[str]
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main([*option, "devices", "list"])

    assert excinfo.value.code == 2
    assert "only apply when running the server" in capsys.readouterr().err


def test_the_configured_data_directory_is_used(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_DATA_DIR", str(tmp_path / "custom"))

    code, _, err = devices(capsys, "add", "node-1")

    assert code == 0
    assert (tmp_path / "custom" / "debuglens.sqlite3").is_file()
    assert not (tmp_path / "data").exists()
    assert str((tmp_path / "custom").resolve()) in err


def test_an_unusable_data_directory_is_reported(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    blocker = tmp_path / "occupied"
    blocker.write_text("a file where the data directory should be")
    monkeypatch.setenv("DEBUGLENS_API_DATA_DIR", str(blocker))

    code, out, err = devices(capsys, "list")

    assert code == 1
    assert out == ""
    assert "cannot open the database" in err


def test_invalid_configuration_is_reported_before_touching_the_database(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, database: Path
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE", "0")

    code, out, err = devices(capsys, "add", "node-1")

    assert code == 2
    assert out == ""
    assert "DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE" in err
    assert not database.exists()


def test_the_token_can_be_captured_from_the_module_entry_point(tmp_path: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "debuglens_api", "devices", "add", "node-1"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        cwd=tmp_path,
    )

    assert completed.returncode == 0, completed.stderr
    token = token_from(completed.stdout)
    assert token not in completed.stderr
    assert (tmp_path / "data" / "debuglens.sqlite3").is_file()


# -- PostgreSQL (ADR-011) -----------------------------------------------------


def test_commands_use_postgresql_when_it_is_configured(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    postgresql: PostgresqlDatabase,
    database: Path,
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_POSTGRESQL_URL", postgresql.url)
    if postgresql.password is not None:
        monkeypatch.setenv("DEBUGLENS_API_POSTGRESQL_PASSWORD", postgresql.password)

    code, out, err = devices(capsys, "add", "node-1")
    token = token_from(out)
    list_code, listing, list_err = devices(capsys, "list")

    assert (code, list_code) == (0, 0)
    assert f"Database: {postgresql.url}\n" in err
    assert listing.splitlines()[1].startswith("node-1 ")
    assert not database.exists()  # nothing went to SQLite
    if postgresql.password is not None:
        assert postgresql.password not in err + listing + list_err
    store = PostgresqlStore.open(postgresql.url, password=postgresql.password)
    try:
        device = authenticate_device(store, token)
        assert device is not None
        assert device.device_id == "node-1"
    finally:
        store.close()


def test_an_unreachable_postgresql_server_is_reported(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"postgresql://debuglens@127.0.0.1:{port}/debuglens"
    monkeypatch.setenv("DEBUGLENS_API_POSTGRESQL_URL", url)

    code, out, err = devices(capsys, "list")

    assert code == 1
    assert out == ""
    assert f"Database: {url}\n" in err
    assert "error: cannot use the PostgreSQL database" in err


def test_a_password_in_the_postgresql_url_is_refused_without_echoing_it(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "DEBUGLENS_API_POSTGRESQL_URL", "postgresql://debuglens:password-canary@127.0.0.1/x"
    )

    code, out, err = devices(capsys, "list")

    assert code == 2
    assert "DEBUGLENS_API_POSTGRESQL_URL: Value error, must not contain a password" in err
    assert "password-canary" not in out + err
