"""Repository hygiene: documentation stays in sync and no secrets are tracked."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from debuglens_api.config import CLIENT_VARIABLES, ENV_PREFIX, Settings
from debuglens_mqtt_bridge.config import ENV_PREFIX as BRIDGE_ENV_PREFIX
from debuglens_mqtt_bridge.config import BridgeSettings

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
_DOCUMENTED_VARIABLE = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=", re.MULTILINE)


def _documented_variables() -> set[str]:
    text = (REPOSITORY_ROOT / ".env.example").read_text(encoding="utf-8")
    return set(_DOCUMENTED_VARIABLE.findall(text))


def test_every_api_setting_is_documented_in_env_example() -> None:
    expected = {f"{ENV_PREFIX}{name.upper()}" for name in Settings.model_fields}

    documented = {name for name in _documented_variables() if name.startswith(ENV_PREFIX)}

    assert documented == expected


def test_every_bridge_setting_is_documented_in_env_example() -> None:
    expected = {f"{BRIDGE_ENV_PREFIX}{name.upper()}" for name in BridgeSettings.model_fields}

    documented = {name for name in _documented_variables() if name.startswith(BRIDGE_ENV_PREFIX)}

    assert documented == expected


def test_env_example_documents_the_dashboard_api_base_url() -> None:
    assert "VITE_DEBUGLENS_API_BASE_URL" in _documented_variables()


_API_VARIABLE = re.compile(r"(?<![A-Za-z0-9_])DEBUGLENS_API_[A-Z0-9_]*[A-Z0-9](?![A-Za-z0-9_])")
_MISSPELLED_EXAMPLES = frozenset({"DEBUGLENS_API_RULES_IR"})
"""Names that the documentation shows as misspellings, on purpose."""


def test_api_variables_in_the_documentation_are_known_to_the_api() -> None:
    # debuglens-api warns about DEBUGLENS_API_* variables that are not its
    # settings (config.unknown_variables), so no name that the documentation
    # tells people to set may cause that warning.
    known = {f"{ENV_PREFIX}{name.upper()}" for name in Settings.model_fields}
    known |= CLIENT_VARIABLES | _MISSPELLED_EXAMPLES
    documents = [path for path in _tracked_files() if path.endswith((".md", ".env.example"))]

    mentioned = {
        (path, name)
        for path in documents
        for name in _API_VARIABLE.findall((REPOSITORY_ROOT / path).read_text(encoding="utf-8"))
    }

    assert ("docs/development.md", "DEBUGLENS_API_RULES_DIR") in mentioned
    assert ("README.md", "VITE_DEBUGLENS_API_BASE_URL") not in mentioned
    assert {f"{path}: {name}" for path, name in mentioned if name not in known} == set()


@pytest.mark.parametrize(
    "package_dir", ["packages/python-sdk", "apps/api", "apps/mqtt-bridge", "apps/simulator"]
)
def test_packaged_license_files_match_the_repository_license(package_dir: str) -> None:
    # Wheels can only include license files from inside each project directory.
    root_license = (REPOSITORY_ROOT / "LICENSE").read_bytes()

    assert (REPOSITORY_ROOT / package_dir / "LICENSE").read_bytes() == root_license


def _tracked_files() -> list[str]:
    git = shutil.which("git")
    if git is None or not (REPOSITORY_ROOT / ".git").exists():
        pytest.skip("not running inside a git checkout")
    completed = subprocess.run(
        [git, "ls-files", "-z"],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return [name for name in completed.stdout.split("\0") if name]


def test_no_environment_or_key_files_are_tracked() -> None:
    forbidden = re.compile(
        r"(^|/)\.env($|\.(?!(docker\.)?example$))|\.(pem|key|p12|pfx)$"
        r"|(^|/)(mqtt-bridge|simulator)-tokens\.toml$"
    )

    offending = [name for name in _tracked_files() if forbidden.search(name)]

    assert offending == []
