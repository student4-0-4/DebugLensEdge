"""Refresh ``.secrets.baseline``, the reviewed findings of detect-secrets.

    python scripts/update_secrets_baseline.py              # lists new findings
    python scripts/update_secrets_baseline.py --reviewed   # after reviewing them
    python scripts/update_secrets_baseline.py --check      # the pre-commit hook

Scans the tracked files with detect-secrets (through ``uvx``), writes the
baseline with ``/`` in paths on every operating system, keeps the review of
findings that were reviewed before, and lists the new findings. Review each
one before committing: a test fixture or a digest may stay in the baseline; a
real secret must be removed from the code and revoked, never added. Then run
the script again with ``--reviewed`` to record that every finding was reviewed.

With ``--check``, the script writes nothing and fails (exit code 1) when a
finding has not been reviewed. detect-secrets' own pre-commit hook is not used:
it rewrites the baseline when findings move to other lines, and on Windows it
writes backslashes into the paths, which breaks the check on other systems.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / ".secrets.baseline"
SCANNER = "detect-secrets==1.5.0"

Finding = tuple[str, str, str]


def scan() -> dict[str, Any]:
    """Run detect-secrets over the tracked files; return its report."""
    uvx = shutil.which("uvx")
    if uvx is None:
        raise SystemExit("uvx was not found: install uv (https://docs.astral.sh/uv/)")
    completed = subprocess.run(
        [
            uvx,
            "--from",
            SCANNER,
            "detect-secrets",
            "scan",
            "--exclude-files",
            r"^\.secrets\.baseline$",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    report: dict[str, Any] = json.loads(completed.stdout)
    return report


def normalized(
    report: dict[str, Any], reviewed: set[Finding], *, accept: bool = False
) -> tuple[dict[str, Any], list[str]]:
    """The report with "/" in paths and reviews kept (all, if ``accept``), and new findings."""
    results: dict[str, list[dict[str, Any]]] = {}
    new: list[str] = []
    for path, findings in report["results"].items():
        name = path.replace("\\", "/")
        for finding in findings:
            finding["filename"] = name
            if accept or (name, finding["type"], finding["hashed_secret"]) in reviewed:
                finding["is_secret"] = False
            else:
                new.append(f"{name}:{finding['line_number']}: {finding['type']}")
        results[name] = findings
    report["results"] = dict(sorted(results.items()))
    report.pop("generated_at", None)
    return report, new


def reviewed_findings() -> set[Finding]:
    """The findings of the current baseline that were reviewed as not secret."""
    if not BASELINE.exists():
        return set()
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    return {
        (path.replace("\\", "/"), finding["type"], finding["hashed_secret"])
        for path, findings in baseline["results"].items()
        for finding in findings
        if finding.get("is_secret") is False
    }


def main(argv: list[str]) -> int:
    """Refresh the baseline; list the findings that need a review."""
    report, new = normalized(scan(), reviewed_findings(), accept="--reviewed" in argv)
    if "--check" in argv:
        if not new:
            return 0
        sys.stdout.write(
            f"Possible secrets that {BASELINE.name} does not list as reviewed. Remove and "
            "revoke real secrets; for test fixtures and digests, run "
            "'python scripts/update_secrets_baseline.py' and review its list:\n"
        )
        sys.stdout.writelines(f"  {line}\n" for line in new)
        return 1
    BASELINE.write_bytes((json.dumps(report, indent=2) + "\n").encode("utf-8"))
    if not new:
        sys.stdout.write(f"{BASELINE.name} is up to date; every finding was reviewed.\n")
        return 0
    sys.stdout.write(
        f"{len(new)} new findings need a review before you commit {BASELINE.name}. "
        "Keep test fixtures and digests; remove and revoke real secrets, then run this "
        "script with --reviewed:\n"
    )
    sys.stdout.writelines(f"  {line}\n" for line in new)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
