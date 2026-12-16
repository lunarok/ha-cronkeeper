"""Read a folder of scripts and the headers in it. Pure Python, blocking I/O.

Run :func:`scan_folder` in an executor.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

from .header import ErrorCode, Header, HeaderError, parse_header

# Only the beginning of each file is read: the header is near the top.
MAX_READ_BYTES = 64 * 1024
# A folder with more files than this is not read further (wrong folder?).
MAX_FILES = 2000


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


@dataclass(slots=True)
class ScanResult:
    """Scripts found in a folder, and the problems met."""

    scripts: dict[str, Script] = field(default_factory=dict)
    errors: list[FileError] = field(default_factory=list)
    files_read: int = 0
    truncated: bool = False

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
    return result
