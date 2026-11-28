"""Command-line entry point: ``debuglens-api`` (or ``python -m debuglens_api``).

Without a command, ``debuglens-api`` runs the API server. ``debuglens-api
devices ...`` manages the devices allowed to send events, ``debuglens-api
operators ...`` the operators allowed to read stored data, and ``debuglens-api
rules check`` validates detection rule files.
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
from debuglens_api.ai.factory import ProviderConfigurationError, open_provider
from debuglens_api.config import Settings, format_validation_error, get_settings
from debuglens_api.devices import (
    register_device,
    revoke_device,
    rotate_device_token,
    validate_device_id,
)
from debuglens_api.logging_config import configure_logging
from debuglens_api.operators import (
    register_operator,
    revoke_operator,
    rotate_operator_token,
    validate_operator_name,
)
from debuglens_api.rules.loader import RuleError, load_rules
from debuglens_api.storage.base import (
    DeviceExistsError,
    OperatorExistsError,
    Store,
    StoreError,
    UnknownDeviceError,
    UnknownOperatorError,
)
from debuglens_api.storage.factory import describe_store, open_store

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


def _operator_name(value: str) -> str:
    try:
        validate_operator_name(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None
    return value


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the ``debuglens-api`` command."""
    parser = argparse.ArgumentParser(
        prog="debuglens-api",
        description=(
            "Run the DebugLens Edge API server, or manage the devices and operators "
            "it accepts. Configuration is read from DEBUGLENS_API_* environment "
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
    _add_device_commands(commands)
    _add_operator_commands(commands)
    _add_rule_commands(commands)
    return parser


def _add_device_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    devices = commands.add_parser(
        "devices",
        help="manage the devices allowed to send events",
        description=(
            "Manage the devices allowed to send events, in the database the server "
            "uses (SQLite under DEBUGLENS_API_DATA_DIR, or DEBUGLENS_API_POSTGRESQL_URL). "
            "Changes apply immediately, also to a running server. Tokens are printed "
            "to standard output, everything else to standard error."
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
        description="List registered devices and the events stored for each.",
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
    delete = actions.add_parser(
        "delete",
        help="delete a device and all its stored events",
        description=(
            "Permanently delete a device, its token, and all its stored events. "
            "Without --yes, only say what would be deleted."
        ),
    )
    delete.add_argument("device_id", type=_device_id, help="a registered device")
    delete.add_argument("--yes", action="store_true", help="confirm the permanent deletion")


def _add_operator_commands(
    commands: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> None:
    operators = commands.add_parser(
        "operators",
        help="manage the operators allowed to read stored data",
        description=(
            "Manage the operators who may read devices and events through the query "
            "API and the dashboard. Changes apply immediately, also to a running "
            "server. Tokens are printed to standard output, everything else to "
            "standard error."
        ),
    )
    actions = operators.add_subparsers(dest="action", required=True, metavar="ACTION")
    add = actions.add_parser(
        "add",
        help="register an operator and print their token",
        description="Register an operator and print their token. The token is shown only once.",
    )
    add.add_argument("name", type=_operator_name, help="the operator's name")
    actions.add_parser("list", help="list registered operators")
    rotate = actions.add_parser(
        "rotate",
        help="issue a new token for an operator (re-enables a revoked operator)",
        description=(
            "Issue and print a new token for an operator. The previous token stops "
            "working immediately. A revoked operator becomes active again."
        ),
    )
    rotate.add_argument("name", type=_operator_name, help="a registered operator")
    revoke = actions.add_parser("revoke", help="stop accepting an operator's token")
    revoke.add_argument("name", type=_operator_name, help="a registered operator")


def _add_rule_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    rules = commands.add_parser(
        "rules",
        help="check detection rule files",
        description="Check detection rule files (TOML, rule format version 1).",
    )
    actions = rules.add_subparsers(dest="action", required=True, metavar="ACTION")
    check = actions.add_parser(
        "check",
        help="validate rule files and list their rules",
        description=(
            "Validate the rule files in DIRECTORY (default: DEBUGLENS_API_RULES_DIR) and list "
            "their rules on standard output. Exits with 1 if a file is invalid: the server does "
            "not start with it."
        ),
    )
    check.add_argument(
        "directory",
        nargs="?",
        type=Path,
        help="a rules directory to check (default: DEBUGLENS_API_RULES_DIR)",
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the API server until it is stopped, or run a device or operator command.

    Returns:
        The process exit code: ``0`` on success, ``1`` when a command fails, a
        deletion is not confirmed, or ``rules check`` finds problems, ``2``
        when arguments, the configuration, or (for the server) the rule files
        are invalid.
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except ValidationError as error:
        sys.stderr.write(format_validation_error(error) + "\n")
        return 2

    if args.command is not None:
        if args.host is not None or args.port is not None or args.reload:
            parser.error("--host, --port, and --reload only apply when running the server")
        if args.command == "rules":
            directory: Path | None = args.directory or settings.rules_dir
            return _check_rules(directory)
        return _run_store_command(args, settings)
    return _serve(parser, args, settings)


def _serve(parser: argparse.ArgumentParser, args: argparse.Namespace, settings: Settings) -> int:
    if args.reload and settings.environment != "development":
        parser.error("--reload is only allowed when DEBUGLENS_API_ENVIRONMENT=development")
    port: int = settings.port if args.port is None else args.port
    if port not in _PORT_RANGE:
        parser.error(f"--port must be between 1 and 65535, got {port}")
    host: str = args.host or settings.host
    try:
        load_rules(settings.rules_dir)  # refuse to start with broken rule files
    except RuleError as error:
        sys.stderr.write("Invalid detection rules (DEBUGLENS_API_RULES_DIR):\n")
        sys.stderr.write("".join(f"  {problem}\n" for problem in error.problems))
        return 2
    try:
        open_provider(settings)  # refuse to start when the AI provider is not installed
    except ProviderConfigurationError as error:
        sys.stderr.write(f"error: {error}\n")
        return 2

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


def _run_store_command(args: argparse.Namespace, settings: Settings) -> int:
    sys.stderr.write(f"Database: {describe_store(settings)}\n")
    try:
        store = open_store(settings)
    except StoreError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    try:
        if args.command == "devices":
            return _device_command(store, args)
        return _operator_command(store, args)
    except StoreError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    finally:
        store.close()


def _device_command(store: Store, args: argparse.Namespace) -> int:
    if args.action == "list":
        _list_devices(store)
        return 0
    device_id: str = args.device_id
    try:
        if args.action == "add":
            token = register_device(store, device_id)
            _print_token(
                f"Registered device {device_id!r}.", token, "store it securely on the device"
            )
        elif args.action == "rotate":
            token = rotate_device_token(store, device_id)
            _print_token(
                f"Issued a new token for device {device_id!r}; its previous token no longer works.",
                token,
                "store it securely on the device",
            )
        elif args.action == "revoke":
            revoke_device(store, device_id)
            sys.stderr.write(
                f"Revoked device {device_id!r}: its token no longer works and its "
                "stored events are kept.\n"
            )
        else:
            return _delete_device(store, device_id, confirmed=args.yes)
    except DeviceExistsError:
        sys.stderr.write(
            f"error: device {device_id!r} is already registered; use "
            f"'debuglens-api devices rotate {device_id}' to issue a new token\n"
        )
        return 1
    except UnknownDeviceError:
        sys.stderr.write(f"error: no device {device_id!r} is registered\n")
        return 1
    return 0


def _delete_device(store: Store, device_id: str, *, confirmed: bool) -> int:
    summaries = {summary.device.device_id: summary for summary in store.device_summaries()}
    summary = summaries.get(device_id)
    if summary is None:
        raise UnknownDeviceError(device_id)
    findings = _quantity(store.count_findings(device_id), "finding")
    if not confirmed:
        sys.stderr.write(
            f"This permanently deletes device {device_id!r}, its token, its "
            f"{_quantity(summary.event_count, 'stored event')}, and its {findings}. It cannot "
            "be undone. Run the command again with --yes to confirm.\n"
        )
        return 1
    deleted = store.delete_device(device_id)
    sys.stderr.write(
        f"Deleted device {device_id!r}, its {_quantity(deleted, 'stored event')}, "
        f"and its {findings}.\n"
    )
    return 0


def _quantity(count: int, noun: str, plural: str | None = None) -> str:
    if count == 1:
        return f"{count} {noun}"
    return f"{count} {plural or noun + 's'}"


def _check_rules(directory: Path | None) -> int:
    if directory is None:
        sys.stderr.write(
            "No rules directory is configured (DEBUGLENS_API_RULES_DIR): the API evaluates "
            "no rules.\n"
        )
        return 0
    sys.stderr.write(f"Rules directory: {directory.resolve()}\n")
    try:
        rule_set = load_rules(directory)
    except RuleError as error:
        sys.stderr.write("".join(f"error: {problem}\n" for problem in error.problems))
        count = len(error.problems)
        sys.stderr.write(
            f"Found {count} {'problem' if count == 1 else 'problems'}: the API does not start "
            "with these rule files.\n"
        )
        return 1
    if not rule_set.rules:
        sys.stderr.write("The directory holds no rule files (*.toml): no rules are evaluated.\n")
        return 0
    rows = [("RULE ID", "SEVERITY", "THRESHOLD", "WINDOW", "ENABLED", "FILE")]
    rows.extend(
        (
            rule.rule_id,
            rule.severity.value,
            str(rule.threshold),
            f"{rule.window_seconds} s",
            "yes" if rule.enabled else "no",
            rule.source,
        )
        for rule in rule_set.rules
    )
    _print_table(rows)
    files = _quantity(len(rule_set.files), "file")
    enabled = len(rule_set.active)
    if not rule_set.hypotheses:
        rules = _quantity(len(rule_set.rules), "rule")
        sys.stderr.write(
            f"{rules} in {files} {_be(len(rule_set.rules))} valid; "
            f"{enabled} {_be(enabled)} enabled.\n"
        )
        return 0
    relations = [("HYPOTHESIS ID", "CAUSE", "EFFECT", "MAX DELAY", "SAME DEVICE", "FILE")]
    relations.extend(
        (
            relation.rule_id,
            relation.cause,
            relation.effect,
            f"{relation.max_delay_seconds} s",
            "yes" if relation.same_device else "no",
            relation.source,
        )
        for relation in rule_set.hypotheses
    )
    sys.stdout.write("\n")
    _print_table(relations)
    rules = _quantity(len(rule_set.rules), "rule")
    hypotheses = _quantity(len(rule_set.hypotheses), "hypothesis", "hypotheses")
    sys.stderr.write(
        f"{rules} and {hypotheses} in {files} are valid; "
        f"{_quantity(enabled, 'rule')} {_be(enabled)} enabled.\n"
    )
    return 0


def _be(count: int) -> str:
    return "is" if count == 1 else "are"


def _operator_command(store: Store, args: argparse.Namespace) -> int:
    if args.action == "list":
        _list_operators(store)
        return 0
    name: str = args.name
    purpose = "use it to sign in to the dashboard"
    try:
        if args.action == "add":
            _print_token(f"Registered operator {name!r}.", register_operator(store, name), purpose)
        elif args.action == "rotate":
            _print_token(
                f"Issued a new token for operator {name!r}; their previous token no longer works.",
                rotate_operator_token(store, name),
                purpose,
            )
        else:
            revoke_operator(store, name)
            sys.stderr.write(f"Revoked operator {name!r}: their token no longer works.\n")
    except OperatorExistsError:
        sys.stderr.write(
            f"error: operator {name!r} is already registered; use "
            f"'debuglens-api operators rotate {name}' to issue a new token\n"
        )
        return 1
    except UnknownOperatorError:
        sys.stderr.write(f"error: no operator {name!r} is registered\n")
        return 1
    return 0


def _print_token(message: str, token: str, purpose: str) -> None:
    sys.stderr.write(
        f"{message} Its token follows. It is shown only once and cannot be recovered: {purpose}.\n"
    )
    sys.stderr.flush()
    sys.stdout.write(token + "\n")
    sys.stdout.flush()


def _format_time(value: datetime | None) -> str:
    return "-" if value is None else value.astimezone(UTC).strftime(_TIME_FORMAT)


def _print_table(rows: Sequence[tuple[str, ...]]) -> None:
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    for row in rows:
        line = "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        sys.stdout.write(line.rstrip() + "\n")


def _list_devices(store: Store) -> None:
    summaries = store.device_summaries()
    if not summaries:
        sys.stderr.write(
            "No devices are registered. Register one with: debuglens-api devices add <device-id>\n"
        )
        return
    rows = [("DEVICE ID", "STATUS", "REGISTERED", "TOKEN ISSUED", "LAST RECEIVED", "EVENTS")]
    rows.extend(
        (
            summary.device.device_id,
            "active" if summary.device.active else "revoked",
            _format_time(summary.device.created_at),
            _format_time(summary.device.token_rotated_at or summary.device.created_at),
            _format_time(summary.last_received_at),
            str(summary.event_count),
        )
        for summary in summaries
    )
    _print_table(rows)


def _list_operators(store: Store) -> None:
    operators = store.list_operators()
    if not operators:
        sys.stderr.write(
            "No operators are registered. Register one with: debuglens-api operators add <name>\n"
        )
        return
    rows = [("NAME", "STATUS", "REGISTERED", "TOKEN ISSUED")]
    rows.extend(
        (
            operator.name,
            "active" if operator.active else "revoked",
            _format_time(operator.created_at),
            _format_time(operator.token_rotated_at or operator.created_at),
        )
        for operator in operators
    )
    _print_table(rows)
