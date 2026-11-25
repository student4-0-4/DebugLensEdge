"""Limits and formats of the event contract v1.0.

These values mirror ``schemas/event-v1.schema.json``. The repository test
``tests/test_sdk_schema_contract.py`` fails if the two ever diverge.
"""

import re
from typing import Final

SCHEMA_VERSION: Final = "1.0"
"""Version of the event contract implemented by this SDK."""

MAX_EVENT_BYTES: Final = 65_536
"""Maximum size of one event serialized as UTF-8 encoded JSON."""

MAX_NAME_LENGTH: Final = 128
MAX_IDENTIFIER_LENGTH: Final = 128
MAX_SDK_VERSION_LENGTH: Final = 64
MAX_ATTRIBUTES: Final = 64
MAX_ATTRIBUTE_STRING_LENGTH: Final = 1024
MAX_UNIT_LENGTH: Final = 32
MAX_MESSAGE_LENGTH: Final = 8192
MAX_EXCEPTION_TYPE_LENGTH: Final = 256
MAX_EXCEPTION_MESSAGE_LENGTH: Final = 2048
MAX_STACKTRACE_LENGTH: Final = 16384
MAX_TIMESTAMP_LENGTH: Final = 40

# Patterns are matched with re.fullmatch. Character classes are spelled out
# (no \d) so that they mean the same as in the JSON Schema (ECMA-262) regexes.
DOTTED_NAME: Final = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")
IDENTIFIER: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/-]*")
UUID_TEXT: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TRACE_ID: Final = re.compile(r"[0-9a-f]{32}")
SPAN_ID: Final = re.compile(r"[0-9a-f]{16}")
TIMESTAMP: Final = re.compile(
    r"([0-9]{4})-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])"
    r"T([01][0-9]|2[0-3]):([0-5][0-9]):([0-5][0-9])"
    r"(?:\.([0-9]{1,9}))?"
    r"(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)

INVALID_TRACE_ID: Final = "0" * 32
INVALID_SPAN_ID: Final = "0" * 16
