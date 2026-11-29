"""Checking an Incident Capsule that was handed over, without trusting it (ADR-014).

:func:`verify_capsule` reads the ZIP file without extracting it, and without
opening, rendering, or running any file in it. It compares every file with
``SHA256SUMS`` and with the manifest, and refuses archives that are not shaped
like a capsule: other names, extra or missing files, encryption, or sizes
beyond what an export can hold, so that a ZIP bomb is refused, not unpacked.

Matching checksums show that the files did not change after the export, or
changed together with their checksums: capsules are not signed, so they do not
show who exported them.
"""

import hashlib
import json
import re
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from debuglens_api.capsule.writer import FORMAT, FORMAT_VERSION

DOCUMENTS: Final = ("incident.json", "events.jsonl", "rules.json", "report.html")
"""The files that the manifest lists, in its order."""

MANIFEST: Final = "capsule.json"
SUMS: Final = "SHA256SUMS"
FILES: Final = frozenset({MANIFEST, *DOCUMENTS, SUMS})

MAX_ARCHIVE_BYTES: Final = 2 * 1024**3
"""The largest ZIP file that is checked; exports are far smaller."""

MAX_FILE_BYTES: Final = 2 * 1024**3
"""The largest file in the ZIP, uncompressed."""

MAX_TOTAL_BYTES: Final = 4 * 1024**3
"""The most bytes that all files in the ZIP hold together, uncompressed."""

MAX_SMALL_FILE_BYTES: Final = 1024**2
"""The largest manifest and ``SHA256SUMS`` file, which are read whole."""

_MAX_ENTRIES: Final = 64
_CHUNK_BYTES: Final = 1024**2
_FOLDER: Final = re.compile(
    r"debuglens-capsule-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)
_SUM_LINE: Final = re.compile(r"([0-9a-f]{64})  ([A-Za-z0-9._-]+)")
_ENCRYPTED: Final = 0x1


@dataclass(frozen=True, slots=True)
class CapsuleCheck:
    """What :func:`verify_capsule` found.

    Attributes:
        problems: Why the capsule is not intact, in words; empty if it is.
        manifest: The manifest (``capsule.json``) when it could be read. Its
            text comes from the capsule: show it only after removing control
            characters.
    """

    problems: tuple[str, ...]
    manifest: dict[str, object] | None = None

    @property
    def intact(self) -> bool:
        """Whether every file matches ``SHA256SUMS`` and the manifest."""
        return not self.problems


class _NotACapsuleError(Exception):
    """The archive is not shaped like a capsule; the message says why."""


def verify_capsule(path: Path) -> CapsuleCheck:
    """Check the capsule in the ZIP file at ``path``.

    Args:
        path: A capsule, as ``GET /api/v1/incidents/{incident_id}/capsule``
            exports it.

    Returns:
        The problems found, and the manifest when it could be read.
    """
    try:
        if not path.is_file():
            return CapsuleCheck(("the path is not a file",))
        if path.stat().st_size > MAX_ARCHIVE_BYTES:
            return CapsuleCheck((f"the file is larger than {MAX_ARCHIVE_BYTES} bytes",))
        with zipfile.ZipFile(path) as archive:
            return _verify(archive)
    except _NotACapsuleError as error:
        return CapsuleCheck((str(error),))
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError):
        return CapsuleCheck(("the file is not a readable ZIP file, or it is damaged",))
    except OSError as error:
        return CapsuleCheck((f"the file cannot be read: {error.strerror or 'input/output error'}",))


def _verify(archive: zipfile.ZipFile) -> CapsuleCheck:
    files, incident_id = _entries(archive)
    sums = _sums(_read_small(archive, files[SUMS]))
    manifest = _manifest(_read_small(archive, files[MANIFEST]))
    digests = {name: _digest(archive, files[name]) for name in (MANIFEST, *DOCUMENTS)}
    problems = [
        f"{name} does not match its SHA-256 digest in {SUMS}"
        for name in (MANIFEST, *DOCUMENTS)
        if sums[name] != digests[name]
    ]
    problems.extend(_manifest_problems(manifest, incident_id, files, digests))
    return CapsuleCheck(tuple(problems), manifest)


def _entries(archive: zipfile.ZipFile) -> tuple[dict[str, zipfile.ZipInfo], str]:
    """The capsule's files by name, and the incident id of their folder."""
    entries = archive.infolist()
    if len(entries) > _MAX_ENTRIES:
        raise _NotACapsuleError(f"the ZIP file holds {len(entries)} entries, not a capsule's six")
    files: dict[str, zipfile.ZipInfo] = {}
    incident_ids: set[str] = set()
    for info in entries:
        folder, _, name = info.filename.partition("/")
        match = _FOLDER.fullmatch(folder)
        if match is None or name not in FILES:
            raise _NotACapsuleError("the ZIP file holds an entry that is not part of a capsule")
        if name in files:
            raise _NotACapsuleError(f"the ZIP file holds {name} twice")
        if info.flag_bits & _ENCRYPTED:
            raise _NotACapsuleError(f"{name} is encrypted")
        if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
            raise _NotACapsuleError(f"{name} uses a compression method that capsules do not use")
        if info.file_size > MAX_FILE_BYTES:
            raise _NotACapsuleError(f"{name} is larger than {MAX_FILE_BYTES} bytes")
        incident_ids.add(match.group(1))
        files[name] = info
    if len(incident_ids) > 1:
        raise _NotACapsuleError("the ZIP file holds more than one folder")
    missing = sorted(FILES - files.keys())
    if missing:
        raise _NotACapsuleError(f"the capsule misses {', '.join(missing)}")
    if sum(info.file_size for info in entries) > MAX_TOTAL_BYTES:
        raise _NotACapsuleError(f"the files hold more than {MAX_TOTAL_BYTES} bytes")
    return files, incident_ids.pop()


def _read_small(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    if info.file_size > MAX_SMALL_FILE_BYTES:
        raise _NotACapsuleError(f"{info.filename.partition('/')[2]} is too large for a capsule")
    with archive.open(info) as stream:
        return stream.read(MAX_SMALL_FILE_BYTES + 1)


def _digest(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
    digest = hashlib.sha256()
    with archive.open(info) as stream:
        while chunk := stream.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _sums(data: bytes) -> dict[str, str]:
    """``SHA256SUMS``: a digest for the manifest and every document, once each."""
    try:
        lines = data.decode("ascii").split("\n")
    except UnicodeDecodeError:
        raise _NotACapsuleError(f"{SUMS} is not a list of checksums") from None
    if lines[-1] == "":
        lines.pop()
    sums: dict[str, str] = {}
    for line in lines:
        match = _SUM_LINE.fullmatch(line)
        if match is None or match.group(2) not in {MANIFEST, *DOCUMENTS}:
            raise _NotACapsuleError(f"{SUMS} holds a line that is not a capsule file's checksum")
        if match.group(2) in sums:
            raise _NotACapsuleError(f"{SUMS} lists {match.group(2)} twice")
        sums[match.group(2)] = match.group(1)
    missing = sorted({MANIFEST, *DOCUMENTS} - sums.keys())
    if missing:
        raise _NotACapsuleError(f"{SUMS} has no checksum for {', '.join(missing)}")
    return sums


def _manifest(data: bytes) -> dict[str, object]:
    try:
        manifest: object = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise _NotACapsuleError(f"{MANIFEST} is not a JSON document") from None
    if not isinstance(manifest, dict):
        raise _NotACapsuleError(f"{MANIFEST} is not a JSON object")
    return manifest


def _manifest_problems(
    manifest: dict[str, object],
    incident_id: str,
    files: dict[str, zipfile.ZipInfo],
    digests: dict[str, str],
) -> list[str]:
    problems: list[str] = []
    version = manifest.get("format_version")
    if manifest.get("format") != FORMAT or type(version) is not int:
        problems.append(f"{MANIFEST} does not describe an Incident Capsule")
    elif version != FORMAT_VERSION:
        problems.append(
            f"the capsule has format version {version}; this command checks version "
            f"{FORMAT_VERSION}"
        )
    if manifest.get("incident_id") != incident_id:
        problems.append(f"{MANIFEST} names another incident than the capsule's folder")
    expected = [
        {"path": name, "sha256": digests[name], "bytes": files[name].file_size}
        for name in DOCUMENTS
    ]
    listed = manifest.get("files")
    described = None
    if isinstance(listed, list) and all(isinstance(entry, dict) for entry in listed):
        keys = ("path", "sha256", "bytes")
        described = [{key: entry.get(key) for key in keys} for entry in listed]
    if described != expected:
        problems.append(f"the files do not match their digests and sizes in {MANIFEST}")
    return problems
