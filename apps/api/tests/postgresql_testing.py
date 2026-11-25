"""A PostgreSQL server for the API tests (ADR-011).

Tests that need PostgreSQL use the server that one of these environment
variables names, read once per test session:

``DEBUGLENS_TEST_POSTGRESQL_BIN``
    The ``bin`` directory of a PostgreSQL installation. The tests create a
    throwaway cluster in a temporary directory, start it on 127.0.0.1 with a
    random password, and stop it at the end of the session.

``DEBUGLENS_TEST_POSTGRESQL_URL``
    An existing server, as a URL whose user may create databases (for example
    a CI service container). The tests work in a database of their own,
    created for the session and dropped at its end; nothing else is touched.

Without either variable the PostgreSQL tests are skipped, unless
``DEBUGLENS_TEST_POSTGRESQL_REQUIRED`` is set (as in CI), which makes them fail.
"""

import os
import secrets
import socket
import subprocess
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, NoReturn
from urllib.parse import quote, urlencode

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import TupleRow

BIN_VARIABLE: Final = "DEBUGLENS_TEST_POSTGRESQL_BIN"
URL_VARIABLE: Final = "DEBUGLENS_TEST_POSTGRESQL_URL"
REQUIRED_VARIABLE: Final = "DEBUGLENS_TEST_POSTGRESQL_REQUIRED"

_SERVER_TIMEOUT_SECONDS: Final = 120
_CLUSTER_SETTINGS: Final = """
# Added by the DebugLens tests: a throwaway cluster, reachable from this machine only.
listen_addresses = '127.0.0.1'
port = {port}
unix_socket_directories = ''
max_connections = 50
# Durability is pointless for a cluster that is deleted after the tests.
fsync = off
synchronous_commit = off
full_page_writes = off
"""


@dataclass(frozen=True)
class PostgresqlDatabase:
    """The tests' own database: a URL without a password, and the password."""

    url: str
    password: str | None

    def connect(self) -> psycopg.Connection[TupleRow]:
        """An autocommit connection to the database, for inspecting it."""
        return psycopg.connect(self.url, password=self.password, autocommit=True)

    def reset(self) -> None:
        """Remove everything a previous test created."""
        with self.connect() as connection:
            connection.execute("DROP SCHEMA public CASCADE")
            connection.execute("CREATE SCHEMA public")


def unavailable() -> NoReturn:
    """Skip the current test for want of a server, or fail it when one is required."""
    message = (
        f"no PostgreSQL server for the tests: set {BIN_VARIABLE} or {URL_VARIABLE} "
        "(see docs/development.md)"
    )
    if os.environ.get(REQUIRED_VARIABLE):
        pytest.fail(message)
    pytest.skip(message)


@contextmanager
def provide_database(workspace: Path) -> Iterator[PostgresqlDatabase | None]:
    """The session's database on the configured server, or None without one."""
    if bin_directory := os.environ.get(BIN_VARIABLE):
        with (
            _throwaway_cluster(Path(bin_directory), workspace) as (cluster_url, password),
            _session_database(cluster_url, password) as database,
        ):
            yield database
    elif server_url := os.environ.get(URL_VARIABLE):
        parameters = conninfo_to_dict(server_url)
        given = parameters.pop("password", None)
        with _session_database(_url(parameters), None if given is None else str(given)) as database:
            yield database
    else:
        yield None


def _url(parameters: Mapping[str, object]) -> str:
    """A ``postgresql://`` URL for libpq parameters (without a password)."""
    remaining = {name: str(value) for name, value in parameters.items() if value is not None}
    user = quote(remaining.pop("user", ""), safe="")
    host = quote(remaining.pop("host", ""), safe="")
    port = remaining.pop("port", "")
    dbname = quote(remaining.pop("dbname", ""), safe="")
    userinfo = f"{user}@" if user else ""
    address = f"{host}:{port}" if port else host
    query = f"?{urlencode(remaining)}" if remaining else ""
    return f"postgresql://{userinfo}{address}/{dbname}{query}"


@contextmanager
def _session_database(server_url: str, password: str | None) -> Iterator[PostgresqlDatabase]:
    name = f"debuglens_test_{secrets.token_hex(4)}"
    with psycopg.connect(server_url, password=password, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    parameters = conninfo_to_dict(server_url)
    parameters["dbname"] = name
    try:
        yield PostgresqlDatabase(url=_url(parameters), password=password)
    finally:
        with psycopg.connect(server_url, password=password, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@contextmanager
def _throwaway_cluster(bin_directory: Path, workspace: Path) -> Iterator[tuple[str, str]]:
    """Run a new cluster until the block ends; yield its URL and superuser password."""
    data = workspace / "data"
    log = workspace / "server.log"
    password = secrets.token_urlsafe(24)
    password_file = workspace / "password"
    password_file.write_text(password, encoding="utf-8")
    try:
        _run(
            bin_directory / "initdb",
            "--pgdata",
            str(data),
            "--username",
            "postgres",
            "--auth",
            "scram-sha-256",
            "--pwfile",
            str(password_file),
            "--encoding",
            "UTF8",
            "--no-instructions",
            output=workspace / "initdb.log",
        )
    finally:
        password_file.unlink()
    port = _free_port()
    with (data / "postgresql.conf").open("a", encoding="utf-8") as conf:
        conf.write(_CLUSTER_SETTINGS.format(port=port))
    pg_ctl = bin_directory / "pg_ctl"
    control_log = workspace / "pg_ctl.log"  # pg_ctl's own messages; the server writes `log`
    _run(pg_ctl, "start", "--pgdata", str(data), "--log", str(log), "--wait", output=control_log)
    try:
        yield f"postgresql://postgres@127.0.0.1:{port}/postgres", password
    finally:
        _run(pg_ctl, "stop", "--pgdata", str(data), "--mode", "fast", "--wait", output=control_log)


def _run(program: Path, *arguments: str, output: Path) -> None:
    # Output goes to a file, never a pipe: the server that pg_ctl starts
    # inherits its handles, and a pipe would stay open as long as the server.
    with output.open("a", encoding="utf-8") as sink:
        completed = subprocess.run(
            [str(program), *arguments],
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=_SERVER_TIMEOUT_SECONDS,
        )
    if completed.returncode != 0:
        details = output.read_text(encoding="utf-8", errors="replace")[-4000:]
        pytest.fail(f"{program.name} failed with exit code {completed.returncode}:\n{details}")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port
