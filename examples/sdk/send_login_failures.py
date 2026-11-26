"""Send failed login attempts as security events, to try the detection rules.

With the example rules loaded (``DEBUGLENS_API_RULES_DIR=examples/rules``),
five failed logins from one device within five minutes become a finding of the
rule ``auth.repeated-failures`` a few seconds later.

Register the device on the API host first; the command prints its token once:

    uv run debuglens-api devices add gateway-01

Then run this example from the repository root with the token in
DEBUGLENS_TOKEN (and the API running):

    DEBUGLENS_TOKEN=<token> uv run python examples/sdk/send_login_failures.py          # POSIX
    $env:DEBUGLENS_TOKEN = '<token>'; uv run python examples/sdk/send_login_failures.py  # PS

Optional: DEBUGLENS_API_URL (default http://127.0.0.1:8000),
DEBUGLENS_DEVICE_ID (default gateway-01, the registered device), and
DEBUGLENS_ATTEMPTS (default 5).
"""

import os
import sys

from debuglens import (
    Event,
    EventSender,
    HttpTransport,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
)


def main() -> int:
    """Send failed login attempts; report what the API did with them."""
    token = os.environ.get("DEBUGLENS_TOKEN", "")
    if not token:
        print(
            "Set DEBUGLENS_TOKEN to the token printed by "
            "'uv run debuglens-api devices add gateway-01'.",
            file=sys.stderr,
        )
        return 2
    base_url = os.environ.get("DEBUGLENS_API_URL", "http://127.0.0.1:8000")
    device_id = os.environ.get("DEBUGLENS_DEVICE_ID", "gateway-01")
    try:
        attempts = int(os.environ.get("DEBUGLENS_ATTEMPTS", "5"))
    except ValueError:
        attempts = 0
    if not 1 <= attempts <= 100:  # noqa: PLR2004 - one batch at most
        print("DEBUGLENS_ATTEMPTS must be a whole number from 1 to 100.", file=sys.stderr)
        return 2
    source = Source(device_id=device_id, component="sshd")

    try:
        transport = HttpTransport(base_url, token)
    except ValueError as error:
        print(f"Cannot send events: {error}", file=sys.stderr)
        return 2
    sender = EventSender(transport)
    for _ in range(attempts):
        sender.submit(
            Event(
                name="auth.login_failed",
                source=source,
                severity=Severity.WARNING,
                attributes={"auth.method": "password"},
                payload=SecurityPayload(
                    category=SecurityCategory.AUTHENTICATION,
                    action="login",
                    outcome=SecurityOutcome.FAILURE,
                    # A pseudonymous id, never a raw user name (event contract v1.0).
                    actor="principal:7f3a9c",
                    target="ssh",
                ),
            )
        )

    report = sender.close()
    print(f"Delivered: {report.delivered}, not accepted: {len(report.dropped)}")
    for result in report.dropped:
        print(f"  {result.event_id}: {result.status}")
        for issue in result.issues:
            print(f"    {issue.path} {issue.message}")
    if report.error is not None:
        print(f"Delivery failed, {report.remaining} events kept: {report.error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
