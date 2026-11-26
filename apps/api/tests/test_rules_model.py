"""How rule conditions match events (ADR-012)."""

from datetime import UTC, datetime

import pytest

from debuglens import (
    Event,
    ExceptionInfo,
    LogPayload,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
    TelemetryPayload,
)
from debuglens_api.rules.model import (
    FIELDS,
    Condition,
    Operator,
    Rule,
    RuleSet,
    Scalar,
    compare,
    read_field,
)

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)

TELEMETRY = Event(
    name="sensor.temperature",
    source=Source(device_id="node-1", component="sensors"),
    payload=TelemetryPayload(metric="temperature", value=91.5, unit="Cel"),
    attributes={"firmware": "1.2.0", "wifi.rssi": -82, "on_battery": True},
    occurred_at=NOW,
)
LOG = Event(
    name="app.crash",
    source=Source(device_id="node-2"),
    payload=LogPayload(
        message="watchdog reset after a segmentation fault",
        logger="supervisor",
        exception=ExceptionInfo(type="SegmentationFault"),
    ),
    severity=Severity.CRITICAL,
    occurred_at=NOW,
)
SECURITY = Event(
    name="auth.login_failed",
    source=Source(device_id="gateway-01", component="sshd"),
    payload=SecurityPayload(
        category=SecurityCategory.AUTHENTICATION,
        action="login",
        outcome=SecurityOutcome.FAILURE,
        actor="principal:7f3a9c",
        target="ssh",
    ),
    severity=Severity.WARNING,
    occurred_at=NOW,
)


@pytest.mark.parametrize(
    ("event", "values"),
    [
        (
            TELEMETRY,
            {
                "kind": "telemetry",
                "name": "sensor.temperature",
                "severity": "info",
                "device_id": "node-1",
                "component": "sensors",
                "metric": "temperature",
                "value": 91.5,
                "unit": "Cel",
            },
        ),
        (
            LOG,
            {
                "kind": "log",
                "name": "app.crash",
                "severity": "critical",
                "device_id": "node-2",
                "message": "watchdog reset after a segmentation fault",
                "logger": "supervisor",
                "exception_type": "SegmentationFault",
            },
        ),
        (
            SECURITY,
            {
                "kind": "security",
                "severity": "warning",
                "component": "sshd",
                "category": "authentication",
                "action": "login",
                "outcome": "failure",
                "actor": "principal:7f3a9c",
                "target": "ssh",
            },
        ),
    ],
)
def test_fields_read_the_event_and_are_absent_for_other_kinds(
    event: Event, values: dict[str, Scalar]
) -> None:
    for field in FIELDS:
        expected = values.get(field)
        if expected is None and field in {"name", "severity", "device_id", "kind"}:
            continue  # every event has these; not listed for brevity
        assert read_field(event, field) == expected, field


def test_attributes_are_read_by_name() -> None:
    assert read_field(TELEMETRY, "attributes.firmware") == "1.2.0"
    assert read_field(TELEMETRY, "attributes.wifi.rssi") == -82
    assert read_field(TELEMETRY, "attributes.missing") is None


@pytest.mark.parametrize(
    ("operator", "actual", "expected", "result"),
    [
        (Operator.EQUALS, "login", "login", True),
        (Operator.EQUALS, "login", "Login", False),
        (Operator.ONE_OF, "login", ("logout", "login"), True),
        (Operator.ONE_OF, "login", ("logout",), False),
        (Operator.NONE_OF, "login", ("logout",), True),
        (Operator.NONE_OF, "login", ("login",), False),
        (Operator.CONTAINS, "segmentation fault", "fault", True),
        (Operator.CONTAINS, "segmentation fault", "Fault", False),
        (Operator.STARTS_WITH, "admin.reset", "admin.", True),
        (Operator.STARTS_WITH, "user.reset", "admin.", False),
        (Operator.ABOVE, 85.5, 85, True),
        (Operator.ABOVE, 85, 85, False),
        (Operator.AT_LEAST, 85, 85, True),
        (Operator.BELOW, -81, -80, True),
        (Operator.BELOW, -80, -80, False),
        (Operator.AT_MOST, -80, -80, True),
        (Operator.EQUALS, 1, 1.0, True),
    ],
)
def test_operators_compare_values(
    operator: Operator, actual: Scalar, expected: Scalar | tuple[Scalar, ...], result: bool
) -> None:
    assert compare(operator, actual, expected) is result


@pytest.mark.parametrize(
    ("operator", "actual", "expected"),
    [
        (Operator.EQUALS, True, 1),
        (Operator.EQUALS, 1, True),
        (Operator.EQUALS, "1", 1),
        (Operator.ONE_OF, False, (0, "false")),
        (Operator.CONTAINS, 123, "2"),
        (Operator.ABOVE, "90", 85),
        (Operator.ABOVE, True, 0),
        (Operator.AT_LEAST, float("nan"), 0),
    ],
)
def test_values_of_different_types_never_match(
    operator: Operator, actual: Scalar, expected: Scalar | tuple[Scalar, ...]
) -> None:
    assert compare(operator, actual, expected) is False


def test_severities_are_ordered() -> None:
    def at_least(actual: str, limit: str) -> bool:
        return compare(Operator.AT_LEAST, actual, limit, severity=True)

    assert at_least("critical", "error")
    assert at_least("error", "error")
    assert not at_least("warning", "error")
    assert compare(Operator.AT_MOST, "debug", "info", severity=True)
    assert not compare(Operator.AT_MOST, "notice", "info", severity=True)


def test_conditions_on_absent_values_never_hold() -> None:
    assert not Condition("metric", Operator.NONE_OF, ("temperature",)).holds(SECURITY)
    assert not Condition("attributes.firmware", Operator.NONE_OF, ("0.9",)).holds(SECURITY)
    assert Condition("attributes.firmware", Operator.NONE_OF, ("0.9",)).holds(TELEMETRY)


def test_conditions_test_the_named_field() -> None:
    assert Condition("severity", Operator.AT_LEAST, "error").holds(LOG)
    assert not Condition("severity", Operator.AT_LEAST, "error").holds(SECURITY)
    assert Condition("value", Operator.ABOVE, 85).holds(TELEMETRY)
    assert Condition("attributes.wifi.rssi", Operator.BELOW, -80).holds(TELEMETRY)
    assert Condition("attributes.on_battery", Operator.EQUALS, True).holds(TELEMETRY)
    assert not Condition("attributes.on_battery", Operator.EQUALS, 1).holds(TELEMETRY)


def test_a_rule_matches_when_all_its_conditions_hold() -> None:
    rule = Rule(
        rule_id="auth.failure",
        title="Authentication failure",
        severity=Severity.WARNING,
        conditions=(
            Condition("kind", Operator.EQUALS, "security"),
            Condition("category", Operator.EQUALS, "authentication"),
            Condition("outcome", Operator.EQUALS, "failure"),
        ),
    )
    success = SecurityPayload(
        category=SecurityCategory.AUTHENTICATION,
        action="login",
        outcome=SecurityOutcome.SUCCESS,
    )

    assert rule.matches(SECURITY)
    assert not rule.matches(Event(name="auth.login", source=SECURITY.source, payload=success))
    assert not rule.matches(TELEMETRY)


def test_only_enabled_rules_are_active() -> None:
    enabled = Rule("a.rule", "A", Severity.INFO, (Condition("kind", Operator.EQUALS, "log"),))
    disabled = Rule(
        "b.rule", "B", Severity.INFO, (Condition("kind", Operator.EQUALS, "log"),), enabled=False
    )

    assert RuleSet(rules=(enabled, disabled)).active == (enabled,)
