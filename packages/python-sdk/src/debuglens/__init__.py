"""DebugLens Edge Python SDK.

The SDK is the standalone core of DebugLens Edge. It has no runtime
dependencies, needs no network access, and never imports the API service.

Release 0.1.x intentionally provides only the package foundation (version and
typing metadata). The event model and diagnostics APIs are introduced in
Phase 2; see ``ROADMAP.md`` in the repository.
"""

from typing import Final

from debuglens._version import __version__

version: Final[str] = __version__
"""The SDK version as a PEP 440 string. Alias of ``debuglens.__version__``."""

__all__ = ["__version__", "version"]
