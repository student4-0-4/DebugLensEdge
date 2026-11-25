"""Choosing the storage backend from the settings (ADR-011)."""

import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from postgresql_testing import PostgresqlDatabase
from pydantic import SecretStr

from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.storage.base import StoreError
from debuglens_api.storage.factory import describe_store, open_store
from debuglens_api.storage.postgresql import PostgresqlStore
from debuglens_api.storage.sqlite import SqliteStore


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def postgresql_settings(database: PostgresqlDatabase) -> Settings:
    password = None if database.password is None else SecretStr(database.password)
    return Settings(postgresql_url=database.url, postgresql_password=password)


def test_default_settings_open_sqlite_in_the_data_directory(tmp_path: Path) -> None:
    settings = Settings()

    store = open_store(settings)
    try:
        assert isinstance(store, SqliteStore)
    finally:
        store.close()

    assert settings.storage_backend == "sqlite"
    assert describe_store(settings) == str(tmp_path / "data" / "debuglens.sqlite3")
    assert (tmp_path / "data" / "debuglens.sqlite3").is_file()


def test_a_postgresql_url_opens_postgresql(postgresql: PostgresqlDatabase, tmp_path: Path) -> None:
    settings = postgresql_settings(postgresql)

    store = open_store(settings)
    try:
        assert isinstance(store, PostgresqlStore)
        store.check()
    finally:
        store.close()

    assert settings.storage_backend == "postgresql"
    assert describe_store(settings) == postgresql.url
    assert not (tmp_path / "data").exists()  # nothing goes to SQLite


_SQLITE_ONLY_PROBE = """
import json
import sys

from debuglens_api.app import create_app
from debuglens_api.cli import main
from debuglens_api.config import Settings
from debuglens_api.storage.factory import open_store

open_store(Settings()).close()
print(json.dumps(sorted(sys.modules)))
"""


def test_sqlite_installations_never_import_the_postgresql_driver(tmp_path: Path) -> None:
    # A fresh interpreter: this test process has imported psycopg already.
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _SQLITE_ONLY_PROBE],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    loaded = {name.partition(".")[0] for name in json.loads(completed.stdout)}
    assert loaded.isdisjoint({"psycopg", "psycopg_pool", "psycopg_binary"})
    assert "debuglens_api" in loaded
    assert (tmp_path / "data" / "debuglens.sqlite3").is_file()


def test_postgresql_needs_the_optional_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    # As if psycopg were not installed: the adapter module cannot be imported.
    monkeypatch.setitem(sys.modules, "debuglens_api.storage.postgresql", None)
    settings = Settings(postgresql_url="postgresql://debuglens@127.0.0.1/debuglens")

    with pytest.raises(StoreError, match=r"install debuglens-api\[postgresql\]"):
        open_store(settings)


def test_unverified_tls_to_another_machine_is_refused_before_connecting() -> None:
    settings = Settings(
        postgresql_url="postgresql://debuglens@db.example.invalid/debuglens?sslmode=require"
    )

    with pytest.raises(StoreError, match="does not verify its certificate"):
        open_store(settings)


def test_an_unusable_postgresql_database_stops_the_application_at_startup() -> None:
    settings = Settings(postgresql_url=f"postgresql://debuglens@127.0.0.1:{closed_port()}/x")

    with (
        pytest.raises(StoreError, match="cannot use the PostgreSQL database"),
        TestClient(create_app(settings)),
    ):
        pass  # startup fails before the block runs


def test_the_application_reports_ready_on_postgresql(postgresql: PostgresqlDatabase) -> None:
    with TestClient(create_app(postgresql_settings(postgresql))) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok"}}
