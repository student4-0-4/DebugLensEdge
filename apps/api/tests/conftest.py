"""Shared fixtures for the API test suite."""

import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from debuglens_api.app import create_app
from debuglens_api.config import ENV_PREFIX, Settings, get_settings
from debuglens_api.logging_config import HANDLER_NAME
from debuglens_api.storage.sqlite import SqliteStore


@pytest.fixture(autouse=True)
def isolated_configuration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Make tests independent of the developer's environment and ``.env`` file."""
    for name in list(os.environ):
        if name.startswith(ENV_PREFIX):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)  # no stray .env file is picked up
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def restore_root_logger() -> Iterator[None]:
    """Undo the global logging changes made by ``configure_logging``."""
    root = logging.getLogger()
    level = root.level
    yield
    for handler in list(root.handlers):
        if handler.get_name() == HANDLER_NAME:
            root.removeHandler(handler)
    root.setLevel(level)


@pytest.fixture
def client() -> Iterator[TestClient]:
    """A test client for an application with default development settings."""
    with TestClient(create_app(Settings())) as test_client:
        yield test_client


@pytest.fixture
def database(tmp_path: Path) -> Path:
    """The database file that default settings use in the test's working directory."""
    return tmp_path / "data" / "debuglens.sqlite3"


@pytest.fixture
def store(database: Path) -> Iterator[SqliteStore]:
    """An open store on :func:`database`, as the ``devices`` commands would use it."""
    opened = SqliteStore.open(database)
    yield opened
    opened.close()
