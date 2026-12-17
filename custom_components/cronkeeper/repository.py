"""Read a folder of scripts and the headers in it. Pure Python, blocking I/O.

Run :func:`scan_folder` in an executor.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

import yaml

from .header import ErrorCode, Header, HeaderError, parse_header
from .probe import InvalidProbe, Probe, parse_probe

# Only the beginning of each file is read: the header is near the top.
MAX_READ_BYTES = 64 * 1024
# A folder with more files than this is not read further (wrong folder?).
MAX_FILES = 2000
# Probes may also be declared in this file, at the root of the folder.
PROBE_FILES = ("cronkeeper.yaml", "cronkeeper.yml")
MAX_PROBES = 500


@dataclass(frozen=True, slots=True)
class Script:
    """A script with a valid header."""

    header: Header
    path: str  # Relative to the folder, with forward slashes.
    version: str  # Hash of the file content: tells which header is applied.


@dataclass(frozen=True, slots=True)
class FileError:
    """A header problem in a file."""

    path: str
    error: HeaderError


@dataclass(frozen=True, slots=True)
class ProbeFileError:
    """A problem in the probes file: the whole file (no id) or one probe."""

    path: str
    code: str  # "syntax", "invalid" or "duplicate".
    index: int = 0  # Position of the probe in the list, from 1.
    probe_id: str | None = None
    key: str | None = None
    value: str | None = None


@dataclass(slots=True)
class ScanResult:
    """Scripts found in a folder, and the problems met."""

    scripts: dict[str, Script] = field(default_factory=dict)
    errors: list[FileError] = field(default_factory=list)
    files_read: int = 0
    truncated: bool = False
    probes: dict[str, Probe] = field(default_factory=dict)
    probe_file: str | None = None  # Name of the probes file, when there is one.
    probe_errors: list[ProbeFileError] = field(default_factory=list)
    # Ids of probes whose definition is invalid: their former definition is kept.
    invalid_probes: set[str] = field(default_factory=set)

    @property
    def warnings(self) -> list[FileError]:
        """Return the problems that do not stop a script from being watched."""
        return [item for item in self.errors if item.error.is_warning]

    @property
    def blocking(self) -> list[FileError]:
        """Return the problems that stop a script from being watched."""
        return [item for item in self.errors if not item.error.is_warning]


def _candidates(folder: Path, patterns: list[str]) -> list[Path]:
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        found.extend(
            Path(root) / name
            for name in sorted(files)
            if not name.startswith(".") and any(fnmatch(name, pattern) for pattern in patterns)
        )
    return found


def scan_folder(folder: Path, patterns: list[str]) -> ScanResult:
    """Read every matching file under ``folder`` (hidden files and folders skipped)."""
    result = ScanResult()
    candidates = _candidates(folder, patterns)
    if len(candidates) > MAX_FILES:
        candidates = candidates[:MAX_FILES]
        result.truncated = True
    for path in candidates:
        relative = path.relative_to(folder).as_posix()
        try:
            with path.open("rb") as handle:
                content = handle.read(MAX_READ_BYTES)
        except OSError:
            continue
        result.files_read += 1
        parsed = parse_header(content.decode("utf-8", errors="replace"))
        if not parsed.found:
            continue
        result.errors.extend(FileError(relative, error) for error in parsed.errors)
        header = parsed.header
        if header is None:
            continue
        if header.id in result.scripts:
            first = result.scripts[header.id]
            result.errors.append(
                FileError(
                    relative, HeaderError(ErrorCode.DUPLICATE_ID, header.line, "id", first.path)
                )
            )
            continue
        version = hashlib.sha256(content).hexdigest()[:12]
        result.scripts[header.id] = Script(header=header, path=relative, version=version)
    read_probe_file(folder, result)
    return result


def read_probe_file(folder: Path, result: ScanResult) -> None:
    """Read the probes declared in ``cronkeeper.yaml`` at the root of the folder."""
    for name in PROBE_FILES:
        path = folder / name
        if path.is_file():
            break
    else:
        return
    result.probe_file = name
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, yaml.YAMLError) as err:
        mark = getattr(err, "problem_mark", None)
        detail = f"line {mark.line + 1}" if mark is not None else type(err).__name__
        result.probe_errors.append(ProbeFileError(name, "syntax", value=detail))
        return
    if data is None:
        return
    entries: Any = data.get("probes") if isinstance(data, dict) else None
    if entries is None and isinstance(data, dict) and not data:
        return
    if not isinstance(entries, list):
        result.probe_errors.append(ProbeFileError(name, "syntax", value="probes"))
        return
    for index, entry in enumerate(entries[:MAX_PROBES], start=1):
        raw_id = entry.get("id") if isinstance(entry, dict) else None
        probe_id = str(raw_id) if raw_id is not None else None
        try:
            probe = parse_probe(entry)
        except InvalidProbe as err:
            result.probe_errors.append(
                ProbeFileError(name, "invalid", index, probe_id, err.key, err.value)
            )
            if probe_id:
                result.invalid_probes.add(probe_id)
            continue
        if probe.id in result.probes:
            result.probe_errors.append(
                ProbeFileError(name, "duplicate", index, probe.id, "id", probe.id)
            )
            continue
        result.probes[probe.id] = probe
