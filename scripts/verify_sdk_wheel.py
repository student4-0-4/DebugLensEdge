"""Verify that the SDK wheel installs and imports in a clean, isolated environment.

Usage, from the repository root (works in PowerShell and POSIX shells)::

    uv build --package debuglens --out-dir dist/sdk
    python scripts/verify_sdk_wheel.py dist/sdk

The script deliberately avoids uv for the check itself. It:

1. finds exactly one ``debuglens-*.whl`` in the given directory;
2. creates a brand-new virtual environment with the standard library ``venv``;
3. installs the wheel with ``pip --no-index``, which only succeeds because the
   SDK declares no runtime dependencies (nothing can be fetched);
4. verifies that nothing except the SDK (and pip itself) got installed;
5. imports the package in isolated mode (``python -I``) from a neutral working
   directory and checks its version, typing marker, and metadata.

It exits with status 1 and a diagnostic message on the first failure.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import venv
from collections.abc import Sequence
from pathlib import Path

# Distributions that may exist in a fresh virtual environment besides the SDK.
_BOOTSTRAP_DISTRIBUTIONS = frozenset({"pip", "setuptools", "wheel"})

# Runs inside the fresh environment. Uses explicit checks instead of `assert`
# so it also works under `python -O`.
_SMOKE_TEST = """
import importlib.metadata
import importlib.resources
import importlib.util
import sys

expected_version = sys.argv[1]


def check(condition, message):
    if not condition:
        raise SystemExit("smoke test failed: " + message)


for module in ("fastapi", "pydantic", "sqlalchemy", "starlette", "uvicorn"):
    check(importlib.util.find_spec(module) is None, f"environment is not clean: {module} found")

import debuglens

check(debuglens.__version__ == expected_version,
      f"version {debuglens.__version__!r} != wheel version {expected_version!r}")
check(debuglens.version == debuglens.__version__, "debuglens.version alias mismatch")
check(importlib.resources.files("debuglens").joinpath("py.typed").is_file(),
      "py.typed marker missing")
check(not importlib.metadata.requires("debuglens"), "wheel declares runtime dependencies")
check("site-packages" in (debuglens.__file__ or ""),
      f"imported from unexpected location {debuglens.__file__!r}")

print(f"import debuglens OK: version {debuglens.__version__} from {debuglens.__file__}")
"""


class VerificationError(Exception):
    """A verification step failed."""


def find_wheel(dist_dir: Path) -> Path:
    """Return the single SDK wheel in ``dist_dir``."""
    wheels = sorted(dist_dir.glob("debuglens-*.whl"))
    if len(wheels) != 1:
        found = ", ".join(wheel.name for wheel in wheels) or "none"
        raise VerificationError(
            f"expected exactly one debuglens wheel in {dist_dir}, found: {found}. "
            f"Build a fresh one with: uv build --package debuglens --out-dir {dist_dir}"
        )
    return wheels[0].resolve()


def _clean_environment() -> dict[str, str]:
    """Environment for child processes, free of variables that leak packages in."""
    leaky = ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "VIRTUAL_ENV", "CONDA_PREFIX")
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in leaky and not name.startswith("PIP_")
    }
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PIP_NO_INPUT"] = "1"
    return environment


def _run(command: Sequence[str], *, cwd: Path) -> str:
    shown = ("<smoke test>" if "\n" in part else part for part in command)
    print("$", " ".join(shown), flush=True)
    completed = subprocess.run(
        command,
        cwd=cwd,
        env=_clean_environment(),
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    if completed.returncode != 0:
        raise VerificationError(
            f"command failed with exit code {completed.returncode}\n"
            f"--- stdout ---\n{completed.stdout}\n--- stderr ---\n{completed.stderr}"
        )
    return completed.stdout


def _venv_python(env_dir: Path) -> Path:
    return env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def verify(wheel: Path) -> None:
    """Install ``wheel`` into a fresh environment and smoke-test the import."""
    version = wheel.name.split("-")[1]
    with tempfile.TemporaryDirectory(prefix="debuglens-sdk-check-") as temp:
        workdir = Path(temp)
        env_dir = workdir / "venv"
        print(f"Creating an isolated virtual environment in {env_dir}", flush=True)
        venv.EnvBuilder(with_pip=True, clear=True).create(env_dir)
        python = str(_venv_python(env_dir))

        _run(
            [python, "-I", "-m", "pip", "install", "--isolated", "--no-index", str(wheel)],
            cwd=workdir,
        )

        listed = json.loads(_run([python, "-I", "-m", "pip", "list", "--format=json"], cwd=workdir))
        installed = {item["name"].lower() for item in listed} - _BOOTSTRAP_DISTRIBUTIONS
        if installed != {"debuglens"}:
            raise VerificationError(f"unexpected distributions installed: {sorted(installed)}")
        print("Installed distributions (excluding pip bootstrap): debuglens", flush=True)

        print(_run([python, "-I", "-c", _SMOKE_TEST, version], cwd=workdir), end="")


def main(argv: Sequence[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "dist_dir", type=Path, help="directory containing the built debuglens wheel"
    )
    args = parser.parse_args(argv)

    try:
        wheel = find_wheel(args.dist_dir)
        print(f"Verifying {wheel.name}", flush=True)
        verify(wheel)
    except VerificationError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    print(f"OK: {wheel.name} installs with no dependencies and imports cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
