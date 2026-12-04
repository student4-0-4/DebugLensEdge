"""Command-line entry point: ``debuglens-api`` (or ``python -m debuglens_api``).

Without a command, ``debuglens-api`` runs the API server. ``debuglens-api
devices ...`` manages the devices allowed to send events, ``debuglens-api
operators ...`` the operators allowed to read stored data and their roles,
``debuglens-api audit list`` shows the audit log, ``debuglens-api rules
check`` validates detection rule files, and ``debuglens-api capsule verify``
checks an Incident Capsule. Every change to devices and operators is recorded
in the audit log with the account that ran the command (ADR-016).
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
from debuglens_api.access import ROLES
from debuglens_api.ai.factory import ProviderConfigurationError, open_provider
from debuglens_api.audit import clean_name, details_text, entry_json
from debuglens_api.capsule.verify import CapsuleCheck, verify_capsule
from debuglens_api.config import (
    Settings,
    format_validation_error,
    get_settings,
    unknown_variables,
)
from debuglens_api.devices import (
    delete_device,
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
    set_operator_role,
    validate_operator_name,
)
from debuglens_api.port_check import listen_problem
from debuglens_api.rules.loader import RuleError, load_rules
from debuglens_api.rules.model import RuleSet
from debuglens_api.storage.base import (
    AuditAction,
    AuditEntry,
    AuditOutcome,
    AuditQuery,
    DeviceExistsError,
    OperatorExistsError,
    Role,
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
_ROLE_NAMES: Final = [role.value for role in ROLES]
_MAX_AUDIT_ENTRIES: Final = 100_000
_DEFAULT_AUDIT_ENTRIES: Final = 50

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


def _entry_count(value: str) -> int:
    try:
        count = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {value!r}") from None
    if not 1 <= count <= _MAX_AUDIT_ENTRIES:
        raise argparse.ArgumentTypeError(f"must be between 1 and {_MAX_AUDIT_ENTRIES}")
    return count


def _sequence(value: str) -> int:
    try:
        sequence = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a sequence number: {value!r}") from None
    if sequence < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return sequence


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
    _add_audit_commands(commands)
    _add_rule_commands(commands)
    _add_capsule_commands(commands)
    return parser


def _add_device_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    devices = commands.add_parser(
        "devices",
        help="manage the devices allowed to send events",
        description=(
            "Manage the devices allowed to send events, in the database the server "
            "uses (SQLite under DEBUGLENS_API_DATA_DIR, or DEBUGLENS_API_POSTGRESQL_URL). "
            "Changes apply immediately, also to a running server, and are recorded in "
            "the audit log. Tokens are printed to standard output, everything else to "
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
        help="manage the operators allowed to read stored data, and their roles",
        description=(
            "Manage the operators who may read stored data through the query API and "
            "the dashboard, and their roles: viewers read; responders also export "
            "Incident Capsules and request AI analyses; admins also read the audit log. "
            "Changes apply immediately, also to a running server, and are recorded in "
            "the audit log. Tokens are printed to standard output, everything else to "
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
    add.add_argument(
        "--role",
        choices=_ROLE_NAMES,
        default=Role.VIEWER.value,
        help="what the operator may do (default: viewer)",
    )
    actions.add_parser("list", help="list registered operators and their roles")
    set_role = actions.add_parser(
        "set-role",
        help="give an operator another role",
        description=(
            "Give an operator another role. It applies to their next request; their "
            "token stays valid. The dashboard shows the new role after they sign in again."
        ),
    )
    set_role.add_argument("name", type=_operator_name, help="a registered operator")
    set_role.add_argument("role", choices=_ROLE_NAMES, help="the new role")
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


def _add_audit_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    audit = commands.add_parser(
        "audit",
        help="show the audit log",
        description=(
            "Show the audit log of the database the server uses (ADR-016): changes to "
            "devices and operators, deletions, capsule exports, AI analysis requests, and "
            "requests refused for an operator's role. The log can only be read here."
        ),
    )
    actions = audit.add_subparsers(dest="action", required=True, metavar="ACTION")
    show = actions.add_parser(
        "list",
        help="list audit entries, newest first",
        description=(
            "List audit entries, newest first, on standard output: as a table, or with "
            "--json as one JSON object per line (the shape of GET /api/v1/audit-log), for "
            "example to keep a copy away from the API host."
        ),
    )
    show.add_argument(
        "--limit",
        type=_entry_count,
        default=_DEFAULT_AUDIT_ENTRIES,
        help=f"most entries to show, 1 to {_MAX_AUDIT_ENTRIES} (default: {_DEFAULT_AUDIT_ENTRIES})",
    )
    show.add_argument(
        "--before", type=_sequence, help="only entries before this sequence number (to page back)"
    )
    show.add_argument(
        "--action",
        dest="action_filter",
        choices=[action.value for action in AuditAction],
        help="only this action",
    )
    show.add_argument("--actor", help="only entries of this operator, host account, or system part")
    show.add_argument("--target", help="only entries about this device, operator, or incident")
    show.add_argument(
        "--outcome", choices=[outcome.value for outcome in AuditOutcome], help="only this outcome"
    )
    show.add_argument("--json", action="store_true", help="print JSON lines instead of a table")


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


def _add_capsule_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    capsule = commands.add_parser(
        "capsule",
        help="check Incident Capsules",
        description="Check Incident Capsules (capsule format version 1).",
    )
    actions = capsule.add_subparsers(dest="action", required=True, metavar="ACTION")
    verify = actions.add_parser(
        "verify",
        help="check that a capsule is intact",
        description=(
            "Check that the capsule in FILE is intact: every file matches SHA256SUMS and the "
            "manifest. The ZIP file is read without extracting it, and none of its files is "
            "opened or run; no database, setting, or network is used. Exits with 1 if the "
            "capsule is not intact. Capsules are not signed: matching checksums do not show "
            "who exported a capsule."
        ),
    )
    verify.add_argument(
        "file", type=Path, help="a capsule, such as debuglens-capsule-<incident-id>.zip"
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the API server until it is stopped, or run a device or operator command.

    Returns:
        The process exit code: ``0`` on success, ``1`` when a command fails, a
        deletion is not confirmed, ``rules check`` finds problems, or the
        server cannot listen on its port (for example, because the port is in
        use), ``2`` when arguments, the configuration, or (for the server) the
        rule files are invalid.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "capsule":
        return _verify_capsule(args.file)  # needs no settings: it reads only the file

    unknown = unknown_variables()
    try:
        settings = get_settings()
    except ValidationError as error:
        sys.stderr.write(format_validation_error(error) + "\n")
        _warn_about_unknown_variables(unknown)  # a misspelled name may explain the error
        return 2

    if args.command is not None:
        _warn_about_unknown_variables(unknown)
        if args.host is not None or args.port is not None or args.reload:
            parser.error("--host, --port, and --reload only apply when running the server")
        if args.command == "rules":
            directory: Path | None = args.directory or settings.rules_dir
            return _check_rules(directory)
        return _run_store_command(args, settings)
    return _serve(parser, args, settings, unknown)


def _warn_about_unknown_variables(names: Sequence[str]) -> None:
    if names:
        sys.stderr.write(
            "warning: unknown variables are ignored; check their spelling (.env.example lists "
            f"every setting): {', '.join(names)}\n"
        )


def _serve(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
    settings: Settings,
    unknown: Sequence[str],
) -> int:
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
    problem = listen_problem(host, port)  # uvicorn would bind only after the startup
    if problem is not None:
        sys.stderr.write(f"error: the API cannot start: {problem}\n")
        return 1

    configure_logging(level=settings.log_level, log_format=settings.log_format)
    if unknown:
        logger.warning(
            "unknown DEBUGLENS_API_* variables are ignored; check their spelling",
            extra={"variables": list(unknown)},
        )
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
        if args.command == "operators":
            return _operator_command(store, args)
        return _audit_command(store, args)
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
    if not confirmed:
        findings = _quantity(store.count_findings(device_id), "finding")
        sys.stderr.write(
            f"This permanently deletes device {device_id!r}, its token, its "
            f"{_quantity(summary.event_count, 'stored event')}, and its {findings}. It cannot "
            "be undone. Run the command again with --yes to confirm.\n"
        )
        return 1
    deleted = delete_device(store, device_id)
    sys.stderr.write(
        f"Deleted device {device_id!r}, its {_quantity(deleted.events, 'stored event')}, "
        f"and its {_quantity(deleted.findings, 'finding')}.\n"
    )
    return 0


def _quantity(count: int, noun: str, plural: str | None = None) -> str:
    if count == 1:
        return f"{count} {noun}"
    return f"{count} {plural or noun + 's'}"


def _verify_capsule(path: Path) -> int:
    check = verify_capsule(path)
    sys.stdout.write(f"Capsule: {clean_name(path.name)}\n")  # names can carry control characters
    sys.stdout.writelines(f"  {line}\n" for line in _capsule_summary(check))
    if check.intact:
        sys.stdout.write(
            "Intact: every file matches SHA256SUMS and the manifest. The checksums show that the "
            "files did not change after the export, or changed together with their checksums: "
            "capsules are not signed, so they do not show who exported them.\n"
        )
        return 0
    sys.stdout.write("Not intact:\n")
    sys.stdout.writelines(f"  - {problem}\n" for problem in check.problems)
    return 1


def _capsule_summary(check: CapsuleCheck) -> list[str]:
    """What the manifest says, with control characters removed: it comes from the capsule."""
    manifest = check.manifest
    if manifest is None:
        return []

    def text(value: object) -> str:
        return clean_name(value) or "?" if isinstance(value, str) else "?"

    def count(value: object) -> str:
        return str(value) if type(value) is int else "?"

    producer = manifest.get("producer")
    made_with = (
        f", with {text(producer.get('name'))} {text(producer.get('version'))}"
        if isinstance(producer, dict)
        else ""
    )
    lines = [
        f"incident: {text(manifest.get('incident_id'))}",
        f"exported: {text(manifest.get('exported_at'))} by {text(manifest.get('exported_by'))}"
        f"{made_with}",
    ]
    contents = manifest.get("contents")
    if isinstance(contents, dict):
        holds = ", ".join(
            f"{count(contents.get(key))} {key}" for key in ("findings", "hypotheses", "events")
        )
        complete = manifest.get("complete") is True
        lines.append(f"holds: {holds}{'' if complete else ' (incomplete: limits left some out)'}")
    return lines


def _check_rules(directory: Path | None) -> int:
    if directory is None:
        sys.stderr.write(
            "No rules directory is configured (DEBUGLENS_API_RULES_DIR): the API evaluates "
            "no rules. Set DEBUGLENS_API_RULES_DIR to a directory of rule files, for example "
            "examples/rules.\n"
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
    if not rule_set.files:
        sys.stderr.write("The directory holds no rule files (*.toml): no rules are evaluated.\n")
        return 0
    tables: list[list[tuple[str, ...]]] = []
    if rule_set.rules:
        tables.append(
            [
                ("RULE ID", "SEVERITY", "THRESHOLD", "WINDOW", "ENABLED", "FILE"),
                *(
                    (
                        rule.rule_id,
                        rule.severity.value,
                        str(rule.threshold),
                        f"{rule.window_seconds} s",
                        "yes" if rule.enabled else "no",
                        rule.source,
                    )
                    for rule in rule_set.rules
                ),
            ]
        )
    if rule_set.hypotheses:
        tables.append(
            [
                ("HYPOTHESIS ID", "CAUSE", "EFFECT", "MAX DELAY", "SAME DEVICE", "FILE"),
                *(
                    (
                        relation.rule_id,
                        relation.cause,
                        relation.effect,
                        f"{relation.max_delay_seconds} s",
                        "yes" if relation.same_device else "no",
                        relation.source,
                    )
                    for relation in rule_set.hypotheses
                ),
            ]
        )
    if rule_set.anomalies:
        tables.append(
            [
                ("DETECTOR ID", "METRIC", "METHOD", "BASELINE", "THRESHOLD", "ENABLED", "FILE"),
                *(
                    (
                        detector.rule_id,
                        detector.metric,
                        detector.method.value,
                        f"{detector.min_samples}-{detector.baseline_samples} readings",
                        f"{detector.threshold:g}",
                        "yes" if detector.enabled else "no",
                        detector.source,
                    )
                    for detector in rule_set.anomalies
                ),
            ]
        )
    for index, rows in enumerate(tables):
        if index:
            sys.stdout.write("\n")
        _print_table(rows)
    sys.stderr.write(_rules_summary(rule_set))
    return 0


def _rules_summary(rule_set: RuleSet) -> str:
    """The closing line of ``rules check``: what is valid and what is enabled."""
    files = _quantity(len(rule_set.files), "file")
    enabled = len(rule_set.active)
    rules = _quantity(len(rule_set.rules), "rule")
    if not rule_set.anomalies:
        if not rule_set.hypotheses:
            return (
                f"{rules} in {files} {_be(len(rule_set.rules))} valid; "
                f"{enabled} {_be(enabled)} enabled.\n"
            )
        hypotheses = _quantity(len(rule_set.hypotheses), "hypothesis", "hypotheses")
        return (
            f"{rules} and {hypotheses} in {files} are valid; "
            f"{_quantity(enabled, 'rule')} {_be(enabled)} enabled.\n"
        )
    parts = [rules]
    if rule_set.hypotheses:
        parts.append(_quantity(len(rule_set.hypotheses), "hypothesis", "hypotheses"))
    parts.append(_quantity(len(rule_set.anomalies), "anomaly detector"))
    *head, last = parts
    listed = f"{', '.join(head)}, and {last}" if len(head) > 1 else " and ".join(parts)
    detectors = len(rule_set.active_anomalies)
    return (
        f"{listed} in {files} are valid; {_quantity(enabled, 'rule')} and "
        f"{_quantity(detectors, 'anomaly detector')} {_be(enabled + detectors)} enabled.\n"
    )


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
            role = Role(args.role)
            _print_token(
                f"Registered operator {name!r} with the role {role.value}.",
                register_operator(store, name, role=role),
                purpose,
            )
        elif args.action == "set-role":
            _set_role(store, name, Role(args.role))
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


def _set_role(store: Store, name: str, role: Role) -> None:
    previous = set_operator_role(store, name, role)
    if previous is role:
        sys.stderr.write(f"Operator {name!r} already has the role {role.value}; nothing changed.\n")
        return
    sys.stderr.write(
        f"Changed the role of operator {name!r} from {previous.value} to {role.value}. It "
        "applies to their next request; the dashboard shows it after they sign in again.\n"
    )


def _audit_command(store: Store, args: argparse.Namespace) -> int:
    query = AuditQuery(
        limit=args.limit,
        before=args.before,
        action=None if args.action_filter is None else AuditAction(args.action_filter),
        actor=args.actor,
        target=args.target,
        outcome=None if args.outcome is None else AuditOutcome(args.outcome),
    )
    page = store.audit_entries(query)
    if not page.entries:
        filtered = (query.action, query.actor, query.target, query.outcome, query.before)
        if any(value is not None for value in filtered):
            sys.stderr.write("No audit entries match.\n")
        else:
            sys.stderr.write("The audit log is empty.\n")
        return 0
    if args.json:
        for entry in page.entries:
            sys.stdout.write(entry_json(entry) + "\n")
    else:
        _print_audit_table(page.entries)
    if page.has_more:
        sys.stderr.write(
            f"Showing the newest {len(page.entries)} matching entries; older ones follow with "
            f"--before {page.entries[-1].sequence}.\n"
        )
    return 0


def _print_audit_table(entries: Sequence[AuditEntry]) -> None:
    rows = [("SEQUENCE", "TIME", "ACTOR", "ACTION", "OUTCOME", "TARGET", "DETAILS")]
    rows.extend(
        (
            str(entry.sequence),
            _format_time(entry.occurred_at),
            f"{entry.actor_kind}:{clean_name(entry.actor)}",
            entry.action,
            entry.outcome,
            _target_text(entry),
            details_text(entry.details),
        )
        for entry in entries
    )
    _print_table(rows)


def _target_text(entry: AuditEntry) -> str:
    if entry.target_kind is None:
        return "-"
    if entry.target is None:
        return entry.target_kind
    return f"{entry.target_kind}:{clean_name(entry.target)}"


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
    rows = [("NAME", "ROLE", "STATUS", "REGISTERED", "TOKEN ISSUED")]
    rows.extend(
        (
            operator.name,
            operator.role.value,
            "active" if operator.active else "revoked",
            _format_time(operator.created_at),
            _format_time(operator.token_rotated_at or operator.created_at),
        )
        for operator in operators
    )
    _print_table(rows)
