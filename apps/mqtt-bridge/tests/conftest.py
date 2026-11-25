"""Shared fixtures for the MQTT bridge test suite."""

import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from mqtt_testing import FakeBroker

from debuglens_mqtt_bridge.config import ENV_PREFIX, get_settings
from debuglens_mqtt_bridge.logging_config import HANDLER_NAME


@pytest.fixture(autouse=True)
def isolated_configuration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Make tests independent of the developer's environment and ``.env`` file."""
    for name in list(os.environ):
        if name.startswith((ENV_PREFIX, "DEBUGLENS_API_")):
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
def broker() -> Iterator[FakeBroker]:
    """A running minimal MQTT broker on a free loopback port."""
    running = FakeBroker()
    running.start()
    yield running
    running.stop()
