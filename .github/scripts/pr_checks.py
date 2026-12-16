"""Checks run on every pull request.

- ``links``: refuse links to private Claude conversations and ``Claude-Session:``
  lines in the text given on standard input (PR title, body, commit messages).
  Generic links (Claude Code or Home Assistant documentation) are allowed.
- ``notes``: the PR body must have non-empty ``## English`` and ``## Français``
  release notes.
- ``version``: the ``manifest.json`` version must be higher than the last tag,
  and ``CHANGELOG.md`` must have a section for it, in English and French.
- ``release-notes VERSION``: print the CHANGELOG section of a version (for the
  release workflow).

Usage: ``python .github/scripts/pr_checks.py links|notes|version [args]``.
Standard library only, so that it runs without installing anything.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN = re.compile(
    r"^\s*Claude-Session:"
    r"|claude\.ai/(?:code/(?:session|project|[0-9a-f-]{8,})|chat/|project/|share/)",
    re.IGNORECASE | re.MULTILINE,
)
NOTE_SECTIONS = ("English", "Français")
MANIFEST = Path("custom_components/cronkeeper/manifest.json")
CHANGELOG = Path("CHANGELOG.md")
VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def forbidden_links(text: str) -> list[str]:
    """Return the lines that link to a private conversation."""
    return [line.strip() for line in text.splitlines() if FORBIDDEN.search(line)]


def _strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)


def missing_notes(body: str) -> list[str]:
    """Return the language sections that are absent or have no content."""
    body = _strip_comments(body)
    missing = []
    for language in NOTE_SECTIONS:
        match = re.search(
            rf"^##\s+{language}\s*$(.*?)(?=^##\s|\Z)", body, flags=re.MULTILINE | re.DOTALL
        )
        content = []
        if match:
            content = [
                line
                for line in match.group(1).splitlines()
                if line.strip()
                and not line.lstrip().startswith("#")
                and not re.fullmatch(r"\s*([-*_])\1{2,}\s*", line)
            ]
        if not content:
            missing.append(language)
    return missing


def parse_version(text: str) -> tuple[int, int, int] | None:
    """Parse X.Y.Z or vX.Y.Z."""
    match = VERSION.match(text.strip())
    if not match:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def version_error(manifest_version: str, tags: list[str]) -> str | None:
    """Return why the manifest version is refused, or None."""
    current = parse_version(manifest_version)
    if current is None:
        return f"manifest.json version '{manifest_version}' is not X.Y.Z"
    released = [v for v in (parse_version(tag) for tag in tags) if v is not None]
    if released and current <= max(released):
        last = ".".join(str(part) for part in max(released))
        return f"manifest.json version {manifest_version} must be higher than the last tag v{last}"
    return None


def changelog_section(text: str, version: str) -> str | None:
    """Return the CHANGELOG section of a version, without its heading."""
    match = re.search(
        rf"^##\s+v?{re.escape(version)}\s*$(.*?)(?=^##\s|\Z)", text, flags=re.MULTILINE | re.DOTALL
    )
    return match.group(1).strip() if match else None


def changelog_error(text: str, version: str) -> str | None:
    """Return why the CHANGELOG is refused for this version, or None."""
    section = changelog_section(text, version)
    if section is None:
        return f"CHANGELOG.md has no '## {version}' section"
    for language in NOTE_SECTIONS:
        if not re.search(rf"^###\s+{language}\s*$\s*\S", section, flags=re.MULTILINE):
            return f"CHANGELOG.md section {version} has no '### {language}' notes"
    return None


def main(argv: list[str]) -> int:
    """Run one check and print the reason when it fails."""
    command = argv[1] if len(argv) > 1 else ""
    if command == "links":
        lines = forbidden_links(sys.stdin.read())
        for line in lines:
            print(f"::error::Link to a private Claude conversation or session line: {line}")
        return 1 if lines else 0
    if command == "notes":
        missing = missing_notes(sys.stdin.read())
        for language in missing:
            print(f"::error::Release notes section '## {language}' is missing or empty.")
        return 1 if missing else 0
    if command == "version":
        version = json.loads(MANIFEST.read_text(encoding="utf-8"))["version"]
        tags = subprocess.run(
            ["git", "tag", "--list", "v*"], capture_output=True, text=True, check=True
        ).stdout.split()
        error = version_error(version, tags) or changelog_error(
            CHANGELOG.read_text(encoding="utf-8"), version
        )
        if error:
            print(f"::error::{error}")
            return 1
        return 0
    if command == "release-notes" and len(argv) > 2:
        section = changelog_section(CHANGELOG.read_text(encoding="utf-8"), argv[2])
        print(section or "")
        return 0 if section else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
