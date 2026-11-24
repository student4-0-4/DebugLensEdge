"""Version metadata of the SDK."""

import importlib.metadata
import re

import debuglens

# PEP 440 public version identifier (release segment, optional pre/post/dev).
_PEP440_PUBLIC_VERSION = re.compile(r"\d+(\.\d+)*((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?")


def test_version_is_a_pep440_string() -> None:
    assert isinstance(debuglens.__version__, str)
    assert _PEP440_PUBLIC_VERSION.fullmatch(debuglens.__version__)


def test_version_matches_installed_distribution_metadata() -> None:
    # Guards against _version.py and pyproject.toml drifting apart.
    assert debuglens.__version__ == importlib.metadata.version("debuglens")


def test_version_alias_matches_dunder_version() -> None:
    assert debuglens.version == debuglens.__version__
