"""The simulator's token file: the device token of each simulated device.

The format is the MQTT bridge's (``apps/mqtt-bridge``), TOML with one table::

    [tokens]
    "sim-node-01" = "dlt_..."

Tokens are secrets: they never appear in messages, and the file is created
readable by its owner only (on POSIX systems).
"""

import json
import os
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path


class TokenFileError(Exception):
    """The token file cannot be used; the message says why, never with a token."""


def read_tokens(path: Path, device_ids: Sequence[str]) -> dict[str, str]:
    """The tokens of ``device_ids`` from the token file at ``path``.

    Raises:
        TokenFileError: If the file cannot be read, is not a token file, or
            lacks a device.
    """
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise TokenFileError(
            f"the token file {path} does not exist; create it with "
            "'debuglens-simulator register' on the API host"
        ) from None
    except OSError as error:
        raise TokenFileError(f"the token file {path} cannot be read ({error.strerror})") from None
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise TokenFileError(f"the token file {path} is not valid TOML") from None
    table = document.get("tokens")
    if not isinstance(table, dict) or set(document) != {"tokens"}:
        raise TokenFileError(
            f"the token file {path} must hold exactly one table, [tokens], that maps device "
            "ids to their tokens"
        )
    missing = [device_id for device_id in device_ids if not isinstance(table.get(device_id), str)]
    if missing:
        names = ", ".join(missing[:5]) + (" and more" if len(missing) > 5 else "")  # noqa: PLR2004
        raise TokenFileError(f"the token file {path} has no token for {names}")
    return {device_id: str(table[device_id]) for device_id in device_ids}


def write_tokens(path: Path, tokens: Mapping[str, str]) -> None:
    """Create the token file at ``path``, which must not exist yet.

    Raises:
        TokenFileError: If the file exists or cannot be written.
    """
    lines = ["[tokens]"]
    lines.extend(
        f"{json.dumps(device_id)} = {json.dumps(token)}" for device_id, token in tokens.items()
    )
    content = ("\n".join(lines) + "\n").encode("utf-8")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise TokenFileError(
            f"the token file {path} already exists; delete it, or choose another --tokens-file"
        ) from None
    except OSError as error:
        raise TokenFileError(
            f"the token file {path} cannot be created ({error.strerror})"
        ) from None
    with os.fdopen(descriptor, "wb") as file:
        file.write(content)
