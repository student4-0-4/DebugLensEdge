"""Command-line entry point: ``debuglens-api`` (or ``python -m debuglens_api``)."""

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import uvicorn
from pydantic import ValidationError

from debuglens_api import __version__
from debuglens_api.config import format_validation_error, get_settings
from debuglens_api.logging_config import configure_logging

APP_FACTORY: Final = "debuglens_api.app:create_app"
"""Import string of the application factory served by uvicorn."""

_PACKAGE_DIR: Final = Path(__file__).resolve().parent
_PORT_RANGE: Final = range(1, 65536)

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the ``debuglens-api`` command."""
    parser = argparse.ArgumentParser(
        prog="debuglens-api",
        description=(
            "Run the DebugLens Edge API server. Configuration is read from "
            "DEBUGLENS_API_* environment variables (see .env.example); "
            "command-line options take precedence."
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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the API server until it is stopped.

    Returns:
        The process exit code: ``0`` after a clean shutdown, ``2`` when the
        configuration is invalid.
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except ValidationError as error:
        sys.stderr.write(format_validation_error(error) + "\n")
        return 2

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
