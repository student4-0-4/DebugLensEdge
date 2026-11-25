"""Device tokens.

A token is ``dlt_`` followed by 256 random bits (URL-safe Base64). The prefix
lets secret scanners recognize leaked tokens. Only the SHA-256 hash of a
token is stored: tokens are high-entropy random values, so a fast hash is
safe here (unlike for human-chosen passwords).
"""

import hashlib
import re
import secrets
from typing import Final

TOKEN_PREFIX: Final = "dlt_"  # noqa: S105 - a public marker, not a secret

_TOKEN_FORMAT: Final = re.compile(r"dlt_[A-Za-z0-9_-]{43}")


def new_device_token() -> str:
    """Generate a new random device token."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_device_token(token: str) -> str:
    """Return the stored form of a token: its SHA-256 hash in hex."""
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def is_well_formed_token(value: str) -> bool:
    """Whether ``value`` has the shape of a device token (cheap pre-check)."""
    return _TOKEN_FORMAT.fullmatch(value) is not None
