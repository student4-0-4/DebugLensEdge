"""DebugLens Edge HTTP API service.

Importing this package is cheap and has no side effects: it does not import
FastAPI. The application is built by :func:`debuglens_api.app.create_app` and
served by the ``debuglens-api`` command (:mod:`debuglens_api.cli`).
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
