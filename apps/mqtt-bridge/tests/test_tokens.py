"""The token file: device ids and their API tokens."""

import logging
import os
from pathlib import Path

import pytest

from debuglens_mqtt_bridge.tokens import TokenFileError, load_device_tokens

TOKEN = "dlt_" + "A" * 43


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_tokens_are_read_by_device_id(tmp_path: Path) -> None:
    path = write(
        tmp_path / "tokens.toml",
        f'[tokens]\n"node-1" = "{TOKEN}"\n"plant/line-2" = "{TOKEN}x"\n',
    )

    assert load_device_tokens(path) == {"node-1": TOKEN, "plant/line-2": TOKEN + "x"}


def test_a_missing_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(TokenFileError, match="does not exist"):
        load_device_tokens(tmp_path / "missing.toml")


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (f'[tokens]\n"node-1" = {TOKEN}\n', "not valid TOML"),
        (f'"node-1" = "{TOKEN}"\n', "exactly one table"),
        (f'[tokens]\n"node-1" = "{TOKEN}"\n[other]\nx = 1\n', "exactly one table"),
        ('tokens = "not a table"\n', "exactly one table"),
        ("[tokens]\n", "lists no devices"),
        (f'[tokens]\n"not a device" = "{TOKEN}"\n', "invalid device id"),
        (f'[tokens]\n"{TOKEN} x" = "{TOKEN}"\n', "invalid device id"),
        ('[tokens]\n"node-1" = "two words"\n', "device 'node-1'"),
        ('[tokens]\n"node-1" = ""\n', "device 'node-1'"),
        ('[tokens]\n"node-1" = 42\n', "device 'node-1'"),
        ('[tokens]\n"node-1" = "töken"\n', "device 'node-1'"),
    ],
)
def test_unusable_files_are_refused_without_echoing_tokens(
    tmp_path: Path, text: str, match: str
) -> None:
    path = write(tmp_path / "tokens.toml", text)

    with pytest.raises(TokenFileError, match=match) as excinfo:
        load_device_tokens(path)

    assert TOKEN not in str(excinfo.value)
    assert "two words" not in str(excinfo.value)


def test_files_that_are_not_utf8_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "tokens.toml"
    path.write_bytes(b'[tokens]\n"node-1" = "\xff"\n')

    with pytest.raises(TokenFileError, match="UTF-8"):
        load_device_tokens(path)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions")
def test_a_file_readable_by_others_is_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = write(tmp_path / "tokens.toml", f'[tokens]\n"node-1" = "{TOKEN}"\n')
    path.chmod(0o644)

    with caplog.at_level(logging.WARNING):
        load_device_tokens(path)

    assert any("chmod 600" in record.getMessage() for record in caplog.records)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permissions")
def test_a_private_file_loads_silently(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = write(tmp_path / "tokens.toml", f'[tokens]\n"node-1" = "{TOKEN}"\n')
    path.chmod(0o600)

    with caplog.at_level(logging.WARNING):
        load_device_tokens(path)

    assert caplog.records == []
