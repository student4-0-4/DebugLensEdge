"""The check that the API server can listen on its port before it starts."""

import errno
import socket
from collections.abc import Iterator

import pytest

from debuglens_api.port_check import describe_bind_error, find_listener_command, listen_problem


@pytest.fixture
def busy_port() -> Iterator[int]:
    """A port on 127.0.0.1 with a listening socket on it."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        yield int(listener.getsockname()[1])


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_a_free_port_has_no_problem() -> None:
    assert listen_problem("127.0.0.1", free_port()) is None


def test_a_port_in_use_is_explained(busy_port: int) -> None:
    problem = listen_problem("127.0.0.1", busy_port)

    assert problem is not None
    assert f"port {busy_port} on 127.0.0.1 is already in use by another program" in problem
    assert find_listener_command(busy_port) in problem
    assert "--port or DEBUGLENS_API_PORT" in problem


def test_the_check_releases_the_port() -> None:
    port = free_port()
    assert listen_problem("127.0.0.1", port) is None

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", port))  # the server can bind right after the check


def test_an_unresolvable_host_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object, **__: object) -> list[object]:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fail)

    problem = listen_problem("api.example.invalid", 8000)

    assert problem is not None
    assert problem.startswith("cannot listen on api.example.invalid: the host name cannot be")


def test_an_address_that_is_not_available_is_skipped_like_asyncio_does(
    monkeypatch: pytest.MonkeyPatch, busy_port: int
) -> None:
    # asyncio skips addresses whose family is not enabled (EADDRNOTAVAIL), for
    # example ::1 for "localhost" on a host without IPv6; the check does too,
    # and still finds the problem of the next address. 192.0.2.1 is a
    # documentation address that no test machine has.
    stream = socket.SOCK_STREAM
    resolved = [
        (socket.AF_INET, stream, 6, "", ("192.0.2.1", busy_port)),
        (socket.AF_INET, stream, 6, "", ("127.0.0.1", busy_port)),
    ]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_, **__: resolved[:1])
    assert listen_problem("example-host", busy_port) is None

    monkeypatch.setattr(socket, "getaddrinfo", lambda *_, **__: resolved)
    problem = listen_problem("example-host", busy_port)
    assert problem is not None
    assert "already in use" in problem


@pytest.mark.parametrize(
    ("platform", "command"),
    [
        ("linux", "ss -ltnp 'sport = :8000'"),
        ("darwin", "lsof -nP -iTCP:8000 -sTCP:LISTEN"),
        ("freebsd14", "lsof -nP -iTCP:8000 -sTCP:LISTEN"),
        ("win32", "Get-NetTCPConnection -LocalPort 8000 -State Listen"),
    ],
)
def test_the_command_that_finds_the_program_suits_the_platform(platform: str, command: str) -> None:
    assert find_listener_command(8000, platform).startswith(command)
    in_use = OSError(errno.EADDRINUSE, "Address already in use")
    assert command in describe_bind_error(in_use, "127.0.0.1", 8000, platform)


def test_windows_codes_are_recognized_on_every_platform() -> None:
    in_use = OSError(10048, "Only one usage of each socket address is normally permitted")
    forbidden = OSError(10013, "An attempt was made to access a socket in a forbidden way")

    assert "already in use" in describe_bind_error(in_use, "127.0.0.1", 8000, "win32")
    message = describe_bind_error(forbidden, "127.0.0.1", 8000, "win32")
    assert message.startswith("Windows refuses port 8000 on 127.0.0.1")
    assert "netsh interface ipv4 show excludedportrange protocol=tcp" in message


def test_a_privileged_port_is_explained() -> None:
    message = describe_bind_error(
        OSError(errno.EACCES, "Permission denied"), "192.0.2.10", 80, "linux"
    )

    assert message.startswith("permission denied for port 80 on 192.0.2.10")
    assert "1024 or above" in message
    assert "reverse proxy" in message


def test_other_errors_keep_the_reason() -> None:
    error = OSError(errno.EINVAL, "Invalid argument")

    assert describe_bind_error(error, "127.0.0.1", 8000, "linux") == (
        "cannot listen on 127.0.0.1, port 8000: Invalid argument."
    )
