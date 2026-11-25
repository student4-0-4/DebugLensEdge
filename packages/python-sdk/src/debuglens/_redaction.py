"""Deterministic redaction of secrets and personal data in events."""

import re
from dataclasses import dataclass, replace
from typing import Final

from debuglens import _limits
from debuglens._events import Event, LogPayload, Payload, SecurityPayload
from debuglens._validation import AttributeValue

REDACTED: Final = "[REDACTED]"
"""Replacement for redacted text and attribute values."""

REDACTED_IDENTIFIER: Final = "redacted"
"""Replacement for identifiers (``actor``, ``target``), which cannot contain brackets."""


@dataclass(frozen=True, slots=True)
class RedactionRule:
    """A pattern whose matches are replaced in free text.

    Attributes:
        name: Short description of what the rule removes.
        pattern: Compiled regular expression. Bound every repetition
            (``{0,64}`` rather than ``*``) so that matching stays fast on
            untrusted input.
        replacement: Replacement passed to :func:`re.sub`; may reference groups
            to keep context, such as the name in ``password=...``.
    """

    name: str
    pattern: re.Pattern[str]
    replacement: str = REDACTED


DEFAULT_REDACTION_RULES: Final[tuple[RedactionRule, ...]] = (
    RedactionRule(
        "private key blocks",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----.*?"
            r"(?:-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----|\Z)",
            re.DOTALL,
        ),
    ),
    RedactionRule(
        "credentials in URLs",
        re.compile(r"(\b[A-Za-z][A-Za-z0-9+.-]{0,31}://)[^\s/@:]{1,256}:[^\s/@]{1,256}@"),
        rf"\1{REDACTED}@",
    ),
    RedactionRule(
        "HTTP authorization credentials",
        re.compile(
            r"\b(Bearer|Basic|Digest|Token)\s{1,8}[A-Za-z0-9._~+/=-]{8,4096}", re.IGNORECASE
        ),
        rf"\1 {REDACTED}",
    ),
    RedactionRule(
        "secret key-value pairs",
        re.compile(
            r"\b([A-Za-z0-9_.-]{0,64}"
            r"(?:password|passwd|passphrase|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)"
            r"[A-Za-z0-9_.-]{0,32})"
            r"(\s{0,8}[:=]\s{0,8})"
            r"(\"[^\"]{0,1024}\"|'[^']{0,1024}'|[^\s,;&\"']{1,1024})",
            re.IGNORECASE,
        ),
        rf"\1\2{REDACTED}",
    ),
    RedactionRule(
        "JSON Web Tokens",
        re.compile(r"\beyJ[A-Za-z0-9_-]{5,4096}\.[A-Za-z0-9_-]{5,4096}\.[A-Za-z0-9_-]{5,4096}"),
    ),
    RedactionRule("AWS access key ids", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    RedactionRule(
        "e-mail addresses",
        re.compile(
            r"\b[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,8}"
            r"\.[A-Za-z]{2,24}\b"
        ),
    ),
)
"""Rules applied by default: secrets and e-mail addresses."""

IPV4_ADDRESS_RULE: Final = RedactionRule(
    "IPv4 addresses",
    re.compile(
        r"\b(?:(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])\.){3}"
        r"(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])\b"
    ),
)
"""Opt-in rule. Not a default, because addresses are often essential diagnostic evidence."""

DEFAULT_SENSITIVE_KEYS: Final = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "credential",
        "credentials",
        "otp",
        "passphrase",
        "passwd",
        "password",
        "private_key",
        "privatekey",
        "pwd",
        "secret",
        "token",
    }
)
"""Attribute name segments whose values are always redacted."""


@dataclass(frozen=True, slots=True)
class Redactor:
    """Remove secrets and personal data from events before they leave the process.

    Redaction is deterministic: the same event always yields the same result,
    and the event id is kept. It applies to

    * attributes whose name has a segment (split at ``.``) equal to, or
      ending in ``_`` plus, one of :attr:`sensitive_keys`, for example
      ``wifi.password`` or ``access_token``: the value becomes ``[REDACTED]``;
    * free text: string attribute values, log messages, and exception messages
      and stack traces: matches of :attr:`rules` are replaced;
    * security actors and targets that match a rule: they become ``redacted``.

    Text that grows beyond its field limit through redaction is truncated to
    the limit. Redaction is a safety net, not a guarantee: keep secrets and
    personal data out of events in the first place.

    Attributes:
        rules: Free-text rules, applied in order.
        sensitive_keys: Attribute name segments whose values are redacted.
    """

    rules: tuple[RedactionRule, ...] = DEFAULT_REDACTION_RULES
    sensitive_keys: frozenset[str] = DEFAULT_SENSITIVE_KEYS

    def redact(self, event: Event) -> Event:
        """Return a redacted copy of ``event``.

        Raises:
            EventValidationError: In the rare case that redaction makes a
                near-limit event exceed :data:`~debuglens.MAX_EVENT_BYTES`.
        """
        attributes = {
            key: self._redact_attribute(key, value) for key, value in event.attributes.items()
        }
        return replace(event, attributes=attributes, payload=self._redact_payload(event.payload))

    def redact_text(self, text: str) -> str:
        """Apply every rule to ``text``."""
        for rule in self.rules:
            text = rule.pattern.sub(rule.replacement, text)
        return text

    def is_sensitive_key(self, name: str) -> bool:
        """Whether attribute ``name`` designates a secret."""
        for segment in name.lower().split("."):
            for word in self.sensitive_keys:
                if segment == word or segment.endswith(f"_{word}"):
                    return True
        return False

    def _redact_attribute(self, key: str, value: AttributeValue) -> AttributeValue:
        if self.is_sensitive_key(key):
            return REDACTED
        if isinstance(value, str):
            return _fit(self.redact_text(value), _limits.MAX_ATTRIBUTE_STRING_LENGTH)
        return value

    def _redact_payload(self, payload: Payload) -> Payload:
        if isinstance(payload, LogPayload):
            exception = payload.exception
            if exception is not None:
                exception = replace(
                    exception,
                    message=self._redact_optional(
                        exception.message, _limits.MAX_EXCEPTION_MESSAGE_LENGTH
                    ),
                    stacktrace=self._redact_optional(
                        exception.stacktrace, _limits.MAX_STACKTRACE_LENGTH
                    ),
                )
            return replace(
                payload,
                message=_fit(self.redact_text(payload.message), _limits.MAX_MESSAGE_LENGTH),
                exception=exception,
            )
        if isinstance(payload, SecurityPayload):
            return replace(
                payload,
                actor=self._redact_identifier(payload.actor),
                target=self._redact_identifier(payload.target),
            )
        return payload

    def _redact_optional(self, text: str | None, limit: int) -> str | None:
        return None if text is None else _fit(self.redact_text(text), limit)

    def _redact_identifier(self, identifier: str | None) -> str | None:
        if identifier is None or self.redact_text(identifier) == identifier:
            return identifier
        return REDACTED_IDENTIFIER


def _fit(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit]
