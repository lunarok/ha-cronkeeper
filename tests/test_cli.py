"""The command line validator."""

import io
from pathlib import Path

import pytest

from custom_components.cronkeeper.header import (
    compare_with_crontab,
    main,
    parse_crontab,
    parse_header,
)

SCRIPT = (
    "#!/bin/sh\n# --- cronkeeper ---\n# id: nightly-backup\n# title: Nightly backup\n"
    "# host: backup-host\n"
    "# cron: 0 3 * * * root /opt/scripts/nightly-backup.sh >> /var/log/cron.log 2>&1\n"
    "# --- end ---\n"
)
SYSTEM_CRONTAB = """SHELL=/bin/sh
MAILTO=""
# m h dom mon dow user command
0  3 * * *  root  /opt/scripts/nightly-backup.sh  >> /var/log/cron.log 2>&1
17 6 * * *  root  /opt/scripts/smart.sh
"""


def run(capsys, *args) -> tuple[int, str]:
    code = main(list(args))
    return code, capsys.readouterr().out


def test_valid_file(tmp_path: Path, capsys):
    path = tmp_path / "nightly-backup.sh"
    path.write_text(SCRIPT)
    code, out = run(capsys, "check", str(path))
    assert code == 0
    assert "ok (nightly-backup)" in out


def test_invalid_file(tmp_path: Path, capsys):
    path = tmp_path / "bad.sh"
    path.write_text(SCRIPT.replace("# host", "# grace: soon\n# host"))
    code, out = run(capsys, "check", "-q", str(path))
    assert code == 1
    assert f"{path}:5: error: 'grace' must be a duration" in out


def test_file_without_header(tmp_path: Path, capsys):
    path = tmp_path / "plain.sh"
    path.write_text("echo\n")
    assert run(capsys, "check", str(path))[0] == 0
    code, out = run(capsys, "check", "--require", str(path))
    assert code == 1
    assert "no cronkeeper header" in out


def test_duplicate_ids(tmp_path: Path, capsys):
    for name in ("a.sh", "b.sh"):
        (tmp_path / name).write_text(SCRIPT)
    code, out = run(capsys, "check", str(tmp_path / "a.sh"), str(tmp_path / "b.sh"))
    assert code == 1
    assert "is also used by" in out


def test_matches_system_crontab(tmp_path: Path, capsys):
    path = tmp_path / "nightly-backup.sh"
    path.write_text(SCRIPT)
    crontab = tmp_path / "crontab"
    crontab.write_text(SYSTEM_CRONTAB)
    assert run(capsys, "check", "--crontab", str(crontab), str(path))[0] == 0


def test_schedule_differs(tmp_path: Path, capsys):
    path = tmp_path / "nightly-backup.sh"
    path.write_text(SCRIPT)
    crontab = tmp_path / "crontab"
    crontab.write_text(SYSTEM_CRONTAB.replace("0  3 * * *", "30 3 * * *"))
    code, out = run(capsys, "check", "--crontab", str(crontab), str(path))
    assert code == 1
    assert "crontab line 4 differs: '30 3 * * * root" in out


def test_user_crontab_from_stdin(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "nightly-backup.sh"
    path.write_text(SCRIPT)
    user_crontab = "0 3 * * * /opt/scripts/nightly-backup.sh >> /var/log/cron.log 2>&1\n"
    monkeypatch.setattr("sys.stdin", io.StringIO(user_crontab))
    assert run(capsys, "check", "--crontab", "-", "--crontab-user", "root", str(path))[0] == 0


def test_missing_and_other_host(tmp_path: Path, capsys):
    path = tmp_path / "nightly-backup.sh"
    path.write_text(SCRIPT)
    crontab = tmp_path / "crontab"
    crontab.write_text("17 6 * * * root /opt/scripts/smart.sh\n")
    code, out = run(capsys, "check", "--crontab", str(crontab), str(path))
    assert code == 1
    assert "no crontab line runs this command" in out
    # Scripts of another host are not compared.
    assert run(capsys, "check", "--crontab", str(crontab), "--host", "other", str(path))[0] == 0


def test_aliases_compare_equal():
    header = parse_header(SCRIPT.replace("0 3 * * *", "@daily")).header
    crontab = parse_crontab(
        "0 0 * * * root /opt/scripts/nightly-backup.sh >> /var/log/cron.log 2>&1\n"
    )
    assert compare_with_crontab(header, crontab) == []
