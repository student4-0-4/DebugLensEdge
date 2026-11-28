"""The SDK must import on a bare interpreter: no backend modules, no network.

The development environment has FastAPI and friends installed (they belong to
the API project in the same workspace), so these tests run ``import debuglens``
in a fresh interpreter and inspect what actually got imported.
"""

import json
import subprocess
import sys

import pytest

FORBIDDEN_TOP_LEVEL_MODULES = frozenset(
    {
        "anthropic",
        "asyncpg",
        "debuglens_api",
        "fastapi",
        "httpx",
        "psycopg",
        "psycopg2",
        "psycopg_pool",
        "pydantic",
        "pydantic_core",
        "pydantic_settings",
        "sqlalchemy",
        "starlette",
        "uvicorn",
    }
)

# Runs in a child interpreter. Every outbound socket operation raises, so the
# import fails loudly if the SDK ever tries to reach the network at import time.
_PROBE = """
import json
import socket
import sys


def _blocked(*args, **kwargs):
    raise RuntimeError("network access attempted while importing debuglens")


socket.socket.connect = _blocked
socket.socket.connect_ex = _blocked
socket.socket.sendto = _blocked
socket.create_connection = _blocked
socket.getaddrinfo = _blocked

import debuglens

print(json.dumps(sorted(sys.modules)))
"""


@pytest.fixture(scope="module")
def modules_loaded_by_import() -> frozenset[str]:
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _PROBE],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    loaded: list[str] = json.loads(completed.stdout)
    return frozenset(name.partition(".")[0] for name in loaded)


def test_import_succeeds_without_network_access(modules_loaded_by_import: frozenset[str]) -> None:
    assert "debuglens" in modules_loaded_by_import


def test_import_does_not_load_backend_modules(modules_loaded_by_import: frozenset[str]) -> None:
    assert modules_loaded_by_import.isdisjoint(FORBIDDEN_TOP_LEVEL_MODULES)


def test_import_does_not_load_sqlite(modules_loaded_by_import: frozenset[str]) -> None:
    # Only a FileBuffer needs sqlite3 (ADR-017), so Python builds without it
    # can still import and use the SDK.
    assert "sqlite3" not in modules_loaded_by_import
