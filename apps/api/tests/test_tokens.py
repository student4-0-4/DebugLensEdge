"""Device tokens: generation, format check, and hashing."""

import hashlib
import re

import pytest

from debuglens_api.security.tokens import (
    TOKEN_PREFIX,
    hash_device_token,
    is_well_formed_token,
    new_device_token,
)


def test_new_tokens_are_prefixed_well_formed_and_unique() -> None:
    tokens = {new_device_token() for _ in range(200)}

    assert len(tokens) == 200
    for token in tokens:
        assert token.startswith(TOKEN_PREFIX)
        assert len(token) == len(TOKEN_PREFIX) + 43  # 256 bits in URL-safe Base64
        assert is_well_formed_token(token)


def test_the_stored_form_is_the_sha256_hex_digest() -> None:
    token = new_device_token()

    digest = hash_device_token(token)

    assert digest == hashlib.sha256(token.encode("ascii")).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert hash_device_token(token) == digest
    assert hash_device_token(new_device_token()) != digest


@pytest.mark.parametrize(
    "value",
    [
        "",
        TOKEN_PREFIX,
        "dlt_short",
        "xyz_" + "a" * 43,
        "DLT_" + "a" * 43,
        "dlt_" + "a" * 42,
        "dlt_" + "a" * 44,
        "dlt_" + "a" * 42 + "=",
        "dlt_" + "a" * 42 + "+",
        "dlt_" + "a" * 43 + "\n",
        " dlt_" + "a" * 43,
        "dlt_" + "ä" * 43,
        "Bearer dlt_" + "a" * 43,
    ],
)
def test_values_without_the_token_shape_are_recognized(value: str) -> None:
    assert not is_well_formed_token(value)
