# DebugLens Edge Python SDK (`debuglens`)

The standalone Python SDK of [DebugLens Edge](../../README.md), an open-source,
local-first IoT diagnostics and security intelligence platform.

> **Status: pre-alpha (0.1.x).** This release contains only the package
> foundation: an importable, typed `debuglens` package with version metadata.
> It does **not** yet provide event capture, diagnostics, or any network
> transport. Those arrive with the core event model in Phase 2 (see the
> project [roadmap](../../ROADMAP.md)).

## Design constraints

These constraints are enforced by tests and lint rules, not just documented:

- **Zero runtime dependencies.** The wheel declares no `Requires-Dist`
  entries and installs on a bare Python 3.11+ interpreter.
- **Independent of the backend.** The SDK never imports FastAPI, Starlette,
  Pydantic, SQLAlchemy, database drivers, or the `debuglens_api` service
  (Ruff `banned-api` rules plus an import-isolation test).
- **Local-first.** Importing the SDK performs no network access. Basic local
  functionality will never require an Internet connection.
- **Typed.** The package ships a `py.typed` marker (PEP 561).

See [ADR-002](../../docs/architecture/decisions/ADR-002-core-sdk.md) for the
reasoning.

## Installation

The SDK is not published to PyPI yet. Build and install it from source:

```bash
uv build --package debuglens --out-dir dist/sdk
python -m pip install dist/sdk/debuglens-0.1.0-py3-none-any.whl
```

Or install it directly from a checkout:

```bash
python -m pip install ./packages/python-sdk
```

## Usage

```python
import debuglens

print(debuglens.__version__)  # "0.1.0"
print(debuglens.version)  # alias of __version__
```

## Development

From the repository root:

```bash
uv sync --all-packages                           # install the workspace
uv run pytest packages/python-sdk/tests          # run the SDK tests
uv run --directory packages/python-sdk mypy      # type-check the SDK
uv build --package debuglens --out-dir dist/sdk  # build the sdist and wheel
python scripts/verify_sdk_wheel.py dist/sdk      # isolated install check
```

## License

Apache License 2.0. See [LICENSE](LICENSE).
