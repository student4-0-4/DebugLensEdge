"""Command-line entry point: ``debuglens-api`` (or ``python -m debuglens_api``).

Without a command, ``debuglens-api`` runs the API server. ``debuglens-api
devices ...`` manages the devices allowed to send events.
"""

import argparse
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import uvicorn
from pydantic import ValidationError

from debuglens_api import __version__
from debuglens_api.config import Settings, format_validation_error, get_settings
from debuglens_api.devices import (
    register_device,
    revoke_device,
    rotate_device_token,
    validate_device_id,
)
from debuglens_api.logging_config import configure_logging
from debuglens_api.storage.base import DeviceExistsError, StoreError, UnknownDeviceError
from debuglens_api.storage.sqlite import SqliteStore

APP_FACTORY: Final = "debuglens_api.app:create_app"
"""Import string of the application factory served by uvicorn."""

_PACKAGE_DIR: Final = Path(__file__).resolve().parent
_PORT_RANGE: Final = range(1, 65536)
_TIME_FORMAT: Final = "%Y-%m-%dT%H:%M:%SZ"

logger = logging.getLogger(__name__)


def _device_id(value: str) -> str:
    try:
        validate_device_id(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
    return value


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the ``debuglens-api`` command."""
    parser = argparse.ArgumentParser(
        prog="debuglens-api",
        description=(
            "Run the DebugLens Edge API server, or manage the devices allowed to "
            "send events. Configuration is read from DEBUGLENS_API_* environment "
            "variables (see .env.example); command-line options take precedence."
        ),
    )
    parser.add_argument(
        "--host", help="network interface to bind (default: DEBUGLENS_API_HOST or 127.0.0.1)"
    )
    parser.add_argument(
        "--port", type=int, help="TCP port to listen on (default: DEBUGLENS_API_PORT or 8000)"
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="restart when the API source changes (development only)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    commands = parser.add_subparsers(dest="command", title="commands", metavar="COMMAND")
    devices = commands.add_parser(
        "devices",
        help="manage the devices allowed to send events",
        description=(
            "Manage the devices allowed to send events, in the database under "
            "DEBUGLENS_API_DATA_DIR. Changes apply immediately, also to a running "
            "server. Tokens are printed to standard output, everything else to "
            "standard error."
        ),
    )
    actions = devices.add_subparsers(dest="action", required=True, metavar="ACTION")
    add = actions.add_parser(
        "add",
        help="register a device and print its token",
        description="Register a device and print its token. The token is shown only once.",
    )
    add.add_argument("device_id", type=_device_id, help="identifier the device sends events as")
    actions.add_parser(
        "list",
        help="list registered devices",
        description="List registered devices and the number of events stored for each.",
    )
    rotate = actions.add_parser(
        "rotate",
        help="issue a new token for a device (re-enables a revoked device)",
        description=(
            "Issue and print a new token for a device. The previous token stops "
            "working immediately. A revoked device becomes active again."
        ),
    )
    rotate.add_argument("device_id", type=_device_id, help="a registered device")
    revoke = actions.add_parser(
        "revoke",
        help="stop accepting a device's token (stored events are kept)",
        description=(
            "Stop accepting a device's token. Its stored events are kept. "
            "Use 'rotate' to issue a new token later."
        ),
    )
    revoke.add_argument("device_id", type=_device_id, help="a registered device")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the API server until it is stopped, or run a device command.

    Returns:
        The process exit code: ``0`` on success, ``1`` when a device command
        fails, ``2`` when the configuration is invalid.
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except ValidationError as error:
        sys.stderr.write(format_validation_error(error) + "\n")
        return 2

    if args.command == "devices":
        if args.host is not None or args.port is not None or args.reload:
            parser.error("--host, --port, and --reload only apply when running the server")
        return _run_device_command(args.action, getattr(args, "device_id", None), settings)
    return _serve(parser, args, settings)


def _serve(parser: argparse.ArgumentParser, args: argparse.Namespace, settings: Settings) -> int:
    if args.reload and settings.environment != "development":
        parser.error("--reload is only allowed when DEBUGLENS_API_ENVIRONMENT=development")
    port: int = settings.port if args.port is None else args.port
    if port not in _PORT_RANGE:
        parser.error(f"--port must be between 1 and 65535, got {port}")
    host: str = args.host or settings.host

    configure_logging(level=settings.log_level, log_format=settings.log_format)
    logger.info(
        "starting API server",
        extra={
            "url": f"http://{host}:{port}",
            "environment": settings.environment,
            "reload": args.reload,
        },
    )
    uvicorn.run(
        APP_FACTORY,
        factory=True,
        host=host,
        port=port,
        reload=args.reload,
        reload_dirs=[str(_PACKAGE_DIR)] if args.reload else None,
        log_config=None,  # logging is configured by the application itself
        access_log=False,  # replaced by RequestLoggingMiddleware
        server_header=False,
    )
    return 0


def _run_device_command(action: str, device_id: str | None, settings: Settings) -> int:
    path = settings.database_path.resolve()
    sys.stderr.write(f"Database: {path}\n")
    try:
        store = SqliteStore.open(path)
    except StoreError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    try:
        if action == "list":
            _list_devices(store)
        elif device_id is None:  # pragma: no cover - argparse requires it
            raise AssertionError(action)
        elif action == "add":
            token = register_device(store, device_id)
            _print_token(f"Registered device {device_id!r}.", token)
        elif action == "rotate":
            token = rotate_device_token(store, device_id)
            _print_token(
                f"Issued a new token for device {device_id!r}; its previous token no longer works.",
                token,
            )
        else:
            revoke_device(store, device_id)
            sys.stderr.write(
                f"Revoked device {device_id!r}: its token no longer works and its "
                "stored events are kept.\n"
            )
    except DeviceExistsError:
        sys.stderr.write(
            f"error: device {device_id!r} is already registered; use "
            f"'debuglens-api devices rotate {device_id}' to issue a new token\n"
        )
        return 1
    except UnknownDeviceError:
        sys.stderr.write(f"error: no device {device_id!r} is registered\n")
        return 1
    except StoreError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    finally:
        store.close()
    return 0


def _print_token(message: str, token: str) -> None:
    sys.stderr.write(
        f"{message} Its token follows. It is shown only once and cannot be "
        "recovered: store it securely on the device.\n"
    )
    sys.stderr.flush()
    sys.stdout.write(token + "\n")
    sys.stdout.flush()


def _format_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime(_TIME_FORMAT)


def _list_devices(store: SqliteStore) -> None:
    devices = store.list_devices()
    if not devices:
        sys.stderr.write(
            "No devices are registered. Register one with: debuglens-api devices add <device-id>\n"
        )
        return
    rows = [("DEVICE ID", "STATUS", "REGISTERED", "TOKEN ISSUED", "EVENTS")]
    rows.extend(
        (
            device.device_id,
            "active" if device.active else "revoked",
            _format_time(device.created_at),
            _format_time(device.token_rotated_at or device.created_at),
            str(store.count_events(device.device_id)),
        )
        for device in devices
    )
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    for row in rows:
        line = "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        sys.stdout.write(line.rstrip() + "\n")
