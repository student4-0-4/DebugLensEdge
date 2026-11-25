"""Redacting secrets and personal data from events."""

import time
from collections.abc import Mapping

import pytest

from debuglens import (
    DEFAULT_REDACTION_RULES,
    IPV4_ADDRESS_RULE,
    REDACTED,
    AttributeValue,
    Event,
    ExceptionInfo,
    LogPayload,
    Redactor,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Source,
    TelemetryPayload,
)

REDACTOR = Redactor()
SOURCE = Source(device_id="gateway-01")

# Assembled from parts so that secret scanners (pre-commit detect-private-key)
# do not mistake these dummy fixtures for real keys.
_KEY_LABEL = "PRIVATE" + " KEY"
FAKE_RSA_KEY_BLOCK = f"-----BEGIN RSA {_KEY_LABEL}-----\nMIIEow\n-----END RSA {_KEY_LABEL}-----"
FAKE_UNTERMINATED_KEY = f"-----BEGIN {_KEY_LABEL}-----"


def log_event(
    message: str,
    *,
    exception: ExceptionInfo | None = None,
    attributes: Mapping[str, AttributeValue] | None = None,
) -> Event:
    return Event(
        name="app.auth",
        source=SOURCE,
        payload=LogPayload(message=message, exception=exception),
        attributes=attributes or {},
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("login with password=hunter2", "login with password=[REDACTED]"),
        ("db_password: 'hunter 2' rejected", "db_password: [REDACTED] rejected"),
        ("API-KEY = abc123,", "API-KEY = [REDACTED],"),
        ("Authorization: Bearer abcdefghijklmnop", "Authorization: Bearer [REDACTED]"),
        (
            "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.SflKxwRJSMeKKF2QT4fw expired",
            "token [REDACTED] expired",
        ),
        ("key AKIAABCDEFGHIJKLMNOP was used", "key [REDACTED] was used"),
        ("contact alice.smith@example.com today", "contact [REDACTED] today"),
        (
            "connect mqtts://device:s3cr3t@broker.local:8883",
            "connect mqtts://[REDACTED]@broker.local:8883",
        ),
        (
            f"{FAKE_RSA_KEY_BLOCK} loaded",
            "[REDACTED] loaded",
        ),
    ],
)
def test_default_rules_remove_secrets_and_email_addresses(text: str, expected: str) -> None:
    assert REDACTOR.redact_text(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "temperature 21.5 Cel on 192.168.1.10",
        "token expired, retrying",
        "gpio pin 4 set high",
        "firmware 1.4.2 installed",
    ],
)
def test_ordinary_diagnostic_text_is_kept(text: str) -> None:
    assert REDACTOR.redact_text(text) == text


def test_ip_address_redaction_is_opt_in() -> None:
    redactor = Redactor(rules=(*DEFAULT_REDACTION_RULES, IPV4_ADDRESS_RULE))

    assert redactor.redact_text("connect to 192.168.1.10 failed") == "connect to [REDACTED] failed"


@pytest.mark.parametrize(
    ("name", "sensitive"),
    [
        ("password", True),
        ("wifi.password", True),
        ("access_token", True),
        ("client_secret", True),
        ("api_key", True),
        ("http.authorization", True),
        ("token_count", False),
        ("gpio.pin", False),
        ("auth.method", False),
        ("zone", False),
    ],
)
def test_sensitive_attribute_names(name: str, *, sensitive: bool) -> None:
    assert REDACTOR.is_sensitive_key(name) is sensitive


def test_events_are_redacted_without_changing_their_identity() -> None:
    event = log_event(
        "login with password=hunter2",
        exception=ExceptionInfo(
            type="AuthError", message="token=abc123xyz", stacktrace="File app.py\nsecret: s3cr3t"
        ),
        attributes={
            "wifi.password": "hunter2",
            "zone": "north",
            "note": "mail bob@example.com",
            "retries": 3,
        },
    )

    redacted = REDACTOR.redact(event)

    assert redacted.event_id == event.event_id
    assert dict(redacted.attributes) == {
        "wifi.password": REDACTED,
        "zone": "north",
        "note": f"mail {REDACTED}",
        "retries": 3,
    }
    assert isinstance(redacted.payload, LogPayload)
    assert redacted.payload.message == f"login with password={REDACTED}"
    assert redacted.payload.exception == ExceptionInfo(
        type="AuthError", message=f"token={REDACTED}", stacktrace=f"File app.py\nsecret: {REDACTED}"
    )
    # The original event is immutable and unchanged.
    assert isinstance(event.payload, LogPayload)
    assert "hunter2" in event.payload.message


def test_redaction_is_deterministic() -> None:
    event = log_event("password=hunter2 for carol@example.com")

    assert REDACTOR.redact(event) == REDACTOR.redact(event)


def test_security_identifiers_matching_a_rule_are_replaced() -> None:
    event = Event(
        name="auth.login_failed",
        source=SOURCE,
        payload=SecurityPayload(
            category=SecurityCategory.AUTHENTICATION,
            action="login",
            outcome=SecurityOutcome.FAILURE,
            actor="alice@example.com",
            target="ssh",
        ),
    )

    redacted = REDACTOR.redact(event)

    assert isinstance(redacted.payload, SecurityPayload)
    assert redacted.payload.actor == "redacted"
    assert redacted.payload.target == "ssh"


def test_telemetry_events_are_unchanged() -> None:
    event = Event(
        name="sensor.temperature",
        source=SOURCE,
        payload=TelemetryPayload(metric="temperature", value=21.7),
    )

    assert REDACTOR.redact(event) == event


def test_redacted_text_is_truncated_to_the_field_limit() -> None:
    event = log_event("pwd=a " * 1365)

    redacted = REDACTOR.redact(event)

    assert isinstance(redacted.payload, LogPayload)
    assert len(redacted.payload.message) == 8192


@pytest.mark.parametrize(
    "text",
    [
        "a." * 4096,
        "a@" * 4096,
        "a-" * 4096,
        "eyJ" + "a" * 8000,
        "x://" + "a:" * 4000,
        "password" * 1000,
        FAKE_UNTERMINATED_KEY + "a" * 8000,
        "Bearer " + "a" * 8000,
    ],
)
def test_rules_stay_fast_on_adversarial_input(text: str) -> None:
    started = time.perf_counter()

    REDACTOR.redact_text(text[:8192])

    assert time.perf_counter() - started < 0.5
