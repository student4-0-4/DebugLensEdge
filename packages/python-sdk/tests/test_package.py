"""Packaging contract of the SDK: explicit public API and typing metadata."""

import importlib.metadata
import importlib.resources

import debuglens


def test_public_api_is_explicit() -> None:
    # Growing the public API is a deliberate, reviewed change (docs/api/contracts.md).
    assert sorted(debuglens.__all__) == ["__version__", "version"]
    for name in debuglens.__all__:
        assert hasattr(debuglens, name)


def test_package_ships_py_typed_marker() -> None:
    marker = importlib.resources.files("debuglens").joinpath("py.typed")
    assert marker.is_file()


def test_distribution_declares_no_runtime_dependencies() -> None:
    assert not importlib.metadata.requires("debuglens")
