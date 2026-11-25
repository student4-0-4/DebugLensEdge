"""The bridge's token file: which devices it serves, and their API tokens.

The file is TOML with a single table::

    [tokens]
    "greenhouse-node-07" = "dlt_..."

Each key is a device id registered with ``debuglens-api devices add``; each
value is the token that command printed. Tokens are secrets: they never appear
in error messages or logs, and the file should be readable only by the
account that runs the bridge.
"""

import logging
import os
import stat
import tomllib
from pathlib import Path

from debuglens import EventValidationError, Source

logger = logging.getLogger(__name__)

_DEVICE_ID_RULE = (
    "device ids follow the event contract: letters, digits, and '.', '_', ':', '@', '/', '-', "
    "starting with a letter or digit, at most 128 characters"
)


class TokenFileError(Exception):
    """The token file cannot be used. Messages never contain a token."""


def is_valid_device_id(device_id: str) -> bool:
    """Whether ``device_id`` satisfies the event contract's identifier rules."""
    try:
        Source(device_id=device_id, sdk=None)
    except EventValidationError:
        return False
    return True


def _is_plausible_token(token: str) -> bool:
    # The same rule as the SDK's HttpTransport: tokens travel in an HTTP header.
    return bool(token) and token.isascii() and token.isprintable() and " " not in token


def load_device_tokens(path: Path) -> dict[str, str]:
    """Read the token file and return the tokens by device id.

    Raises:
        TokenFileError: If the file is missing, unreadable, malformed, empty,
            or contains an invalid device id or token.
    """
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        raise TokenFileError(f"the token file {path} does not exist") from None
    except UnicodeDecodeError:
        raise TokenFileError(f"the token file {path} is not UTF-8 text") from None
    except OSError as error:
        raise TokenFileError(f"cannot read the token file {path}: {error.strerror}") from None
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        # The message names the position of the problem, never the content.
        raise TokenFileError(f"the token file {path} is not valid TOML: {error}") from None

    tokens = document.get("tokens")
    if set(document) != {"tokens"} or not isinstance(tokens, dict):
        raise TokenFileError(
            f"the token file {path} must contain exactly one table, [tokens], that maps "
            "device ids to tokens"
        )
    if not tokens:
        raise TokenFileError(f"the token file {path} lists no devices")

    result: dict[str, str] = {}
    for device_id, token in tokens.items():
        if not is_valid_device_id(device_id):
            # The key is not echoed: it might be a token pasted into the wrong place.
            raise TokenFileError(
                f"the token file {path} contains an invalid device id ({_DEVICE_ID_RULE})"
            )
        if not isinstance(token, str) or not _is_plausible_token(token):
            raise TokenFileError(
                f"the token for device {device_id!r} in {path} must be a string of printable "
                "ASCII characters without spaces"
            )
        result[device_id] = token
    _warn_if_readable_by_others(path)
    return result


def _warn_if_readable_by_others(path: Path) -> None:
    if os.name != "posix":
        return
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        logger.warning(
            "the token file is accessible by other users; restrict it with 'chmod 600'",
            extra={"path": str(path)},
        )
