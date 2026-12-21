"""The crontab of a folder, from the headers (pure Python)."""

from datetime import timedelta

from custom_components.cronkeeper.crontab import (
    SYSTEM,
    USER,
    FolderScript,
    every_text,
    lines_of,
    render,
)
from custom_components.cronkeeper.header import parse_header
from tests.common import BACKUP, GPU

REPORT = """#!/bin/sh
# --- cronkeeper ---
# id: disk-report
# title: Disk report
# cron: 17 6 * * * root /opt/disk-report.sh --all
# cron: @reboot backup /opt/disk-report.sh   --boot
# host: backup-host
# --- end ---
"""
MANUAL = """#!/bin/sh
# --- cronkeeper ---
# id: restore
# title: Restore
# schedule: manual
# --- end ---
"""


def text(key: str, **values: str) -> str:
    return key + "".join(f" {name}={value}" for name, value in sorted(values.items()))


def scripts() -> list[FolderScript]:
    found = []
    for path, source in (
        ("nightly-backup.sh", BACKUP),
        ("disk-report.sh", REPORT),
        ("gpu/gpu-watch.py", GPU),
        ("restore.sh", MANUAL),
    ):
        header = parse_header(source).header
        assert header is not None, path
        found.append(FolderScript(header.id, header.text("title", None), path, header))
    return found


def test_system_layout_groups_by_host():
    result = render(
        "scripts", "/srv/scripts", scripts(), SYSTEM, text=text, generated="2026-12-21 10:00"
    )
    assert result == (
        "# crontab_header date=2026-12-21 10:00 folder=scripts path=/srv/scripts\n"
        "# crontab_hint\n"
        "\n"
        "# ===== crontab_no_host =====\n"
        "# GPU watch (gpu/gpu-watch.py)\n"
        "# crontab_every every=5m\n"
        "# Restore (restore.sh)\n"
        "# crontab_manual\n"
        "\n"
        "# ===== crontab_host host=backup-host =====\n"
        "# Disk report (disk-report.sh)\n"
        "17 6 * * * root /opt/disk-report.sh --all\n"
        "@reboot backup /opt/disk-report.sh --boot\n"
        "# Nightly backup (nightly-backup.sh)\n"
        "0 3 * * * root /opt/nightly-backup.sh\n"
    )


def test_user_layout_has_one_block_per_user():
    result = render("scripts", "/srv/scripts", scripts(), USER, text=text, generated="now")
    host = result.split("# ===== crontab_host host=backup-host =====\n")[1]
    assert host == (
        "# --- crontab_user user=backup ---\n"
        "# Disk report (disk-report.sh)\n"
        "@reboot /opt/disk-report.sh --boot\n"
        "# --- crontab_user user=root ---\n"
        "# Disk report (disk-report.sh)\n"
        "17 6 * * * /opt/disk-report.sh --all\n"
        "# Nightly backup (nightly-backup.sh)\n"
        "0 3 * * * /opt/nightly-backup.sh\n"
    )


def test_empty_folder():
    result = render("scripts", "/srv/scripts", [], SYSTEM, text=text, generated="now")
    assert result.endswith("\n# crontab_empty\n")


def test_lines():
    lines = lines_of(scripts())
    assert [(line["script_id"], line["cron"]) for line in lines] == [
        ("gpu-watch", None),
        ("restore", None),
        ("disk-report", "17 6 * * *"),
        ("disk-report", "@reboot"),
        ("nightly-backup", "0 3 * * *"),
    ]
    assert lines[1]["manual"] is True
    assert lines[3]["user"] == "backup"


def test_every_text():
    assert every_text(timedelta(seconds=90)) == "1m30s"
    assert every_text(timedelta(hours=2)) == "2h"
    assert every_text(timedelta(days=7)) == "7d"
    assert every_text(timedelta(0)) == "0s"
