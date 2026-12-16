"""Reading a folder of scripts."""

from pathlib import Path

from custom_components.cronkeeper.header import ErrorCode
from custom_components.cronkeeper.repository import scan_folder


def header(script_id: str, extra: str = "") -> str:
    return (
        f"#!/bin/sh\n# --- cronkeeper ---\n# id: {script_id}\n# title: {script_id}\n"
        f"# cron: 0 3 * * * root /opt/{script_id}.sh\n{extra}# --- end ---\necho\n"
    )


def test_scan_folder(tmp_path: Path):
    (tmp_path / "sub").mkdir()
    (tmp_path / ".git").mkdir()
    (tmp_path / "nightly-backup.sh").write_text(header("nightly-backup"))
    (tmp_path / "sub" / "smart.sh").write_text(header("smart"))
    (tmp_path / "sub" / "no-header.sh").write_text("#!/bin/sh\necho\n")
    (tmp_path / ".git" / "hook.sh").write_text(header("hidden"))
    (tmp_path / "notes.txt").write_text(header("not-matched"))
    (tmp_path / "broken.sh").write_text(header("broken", "# grace: soon\n"))
    (tmp_path / "sub" / "z-copy.sh").write_text(header("smart"))

    result = scan_folder(tmp_path, ["*.sh"])

    assert sorted(result.scripts) == ["nightly-backup", "smart"]
    assert result.scripts["smart"].path == "sub/smart.sh"
    assert len(result.scripts["smart"].version) == 12
    assert result.files_read == 5
    problems = sorted((item.path, item.error.code) for item in result.errors)
    assert problems == [
        ("broken.sh", ErrorCode.INVALID_DURATION),
        ("sub/z-copy.sh", ErrorCode.DUPLICATE_ID),
    ]
    duplicate = next(item for item in result.errors if item.error.code is ErrorCode.DUPLICATE_ID)
    assert duplicate.error.value == "sub/smart.sh"


def test_version_changes_with_content(tmp_path: Path):
    script = tmp_path / "job.sh"
    script.write_text(header("job"))
    first = scan_folder(tmp_path, ["*.sh"]).scripts["job"].version
    script.write_text(header("job", "# grace: 5m\n"))
    assert scan_folder(tmp_path, ["*.sh"]).scripts["job"].version != first
