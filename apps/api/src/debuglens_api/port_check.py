"""Check that the API server can listen on its address before it starts.

uvicorn binds its listening socket only after the application has started up,
so a port that another program already uses showed up as an error after
"Application startup complete". The ``debuglens-api`` command checks first and
explains the problem instead (:func:`listen_problem`).

The check binds and closes a socket for each address the host resolves to,
with the options asyncio uses for a server socket, so it fails where the server
would. It sends nothing over the network. The port is free again afterwards:
another program may still take it before the server binds, and uvicorn then
reports the error as before.
"""

import errno
import os
import socket
import sys
from typing import Final

_WSAEACCES: Final = 10013
_WSAEADDRINUSE: Final = 10048
_WSAEADDRNOTAVAIL: Final = 10049

_IN_USE: Final = frozenset({errno.EADDRINUSE, _WSAEADDRINUSE})
_FORBIDDEN: Final = frozenset({errno.EACCES, _WSAEACCES})
_NOT_AVAILABLE: Final = frozenset({errno.EADDRNOTAVAIL, _WSAEADDRNOTAVAIL})
"""Error codes of an address whose family is not enabled; asyncio skips those."""

_REUSE_ADDRESS: Final = os.name == "posix" and sys.platform != "cygwin"
"""Whether asyncio sets ``SO_REUSEADDR`` on server sockets on this platform."""


def listen_problem(host: str, port: int) -> str | None:
    """Return why the server could not listen on ``host`` and ``port``.

    Args:
        host: The interface the server binds, as given to uvicorn.
        port: The TCP port.

    Returns:
        ``None`` when every address of ``host`` can be bound now, otherwise a
        message for the operator: what is wrong and what to do about it.
    """
    try:
        addresses = socket.getaddrinfo(
            host or None, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE
        )
    except OSError as error:
        return f"cannot listen on {host}: the host name cannot be resolved ({error})."
    for family, kind, protocol, _, address in dict.fromkeys(addresses):
        with socket.socket(family, kind, protocol) as candidate:
            if _REUSE_ADDRESS:
                candidate.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6 and hasattr(socket, "IPPROTO_IPV6"):
                candidate.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            try:
                candidate.bind(address)
            except OSError as error:
                if error.errno in _NOT_AVAILABLE:
                    continue
                return describe_bind_error(error, host, port)
    return None


def describe_bind_error(error: OSError, host: str, port: int, platform: str = sys.platform) -> str:
    """Explain why binding ``host`` and ``port`` failed, and what to do.

    Args:
        error: The error of the failed ``bind``.
        host: The interface the server binds.
        port: The TCP port.
        platform: The value of ``sys.platform`` to give advice for.

    Returns:
        A message of one or more lines, without a trailing newline.
    """
    if error.errno in _IN_USE:
        return (
            f"port {port} on {host} is already in use by another program (perhaps another "
            "DebugLens API).\n"
            f"  Find the program: {find_listener_command(port, platform)}\n"
            "  Stop it, or start the API on another port with --port or DEBUGLENS_API_PORT."
        )
    if error.errno in _FORBIDDEN:
        if platform == "win32":
            return (
                f"Windows refuses port {port} on {host}: the port is reserved, or another "
                "program uses it exclusively.\n"
                "  Reserved ports: netsh interface ipv4 show excludedportrange protocol=tcp\n"
                f"  Find the program: {find_listener_command(port, platform)}\n"
                "  Choose another port with --port or DEBUGLENS_API_PORT."
            )
        return (
            f"permission denied for port {port} on {host}: ports below 1024 need extra "
            "privileges.\n"
            "  Use a port of 1024 or above (the default is 8000); to serve port 80 or 443, put "
            "a reverse proxy in front of the API."
        )
    reason = error.strerror or str(error)
    return f"cannot listen on {host}, port {port}: {reason}."


def find_listener_command(port: int, platform: str = sys.platform) -> str:
    """A command that shows which program listens on ``port``.

    Args:
        port: The TCP port.
        platform: The value of ``sys.platform`` to give the command for.

    Returns:
        A command for the platform's usual shell.
    """
    if platform == "win32":
        return f"Get-NetTCPConnection -LocalPort {port} -State Listen  (PowerShell)"
    if platform.startswith("linux"):
        return f"ss -ltnp 'sport = :{port}'  (with sudo to see other users' programs)"
    return f"lsof -nP -iTCP:{port} -sTCP:LISTEN"
