"""Parsing and validation of script headers."""

from datetime import timedelta
from pathlib import Path

import pytest

from custom_components.cronkeeper.header import (
    ErrorCode,
    FieldType,
    Outcome,
    ResultKind,
    Severity,
    parse_cron_line,
    parse_duration,
    parse_header,
    parse_result_fields,
)

FULL = """#!/usr/bin/env bash
# --- cronkeeper ---
# id: nightly-backup
# title: Nightly backup
# title.fr: Sauvegarde nocturne
# description: Database dump and mirror.
# description.fr: Dump de la base et miroir.
# cron: 0 3 * * * root /opt/scripts/nightly-backup.sh >> /var/log/cron-jobs.log 2>&1
# host: backup-host
# timezone: Europe/Paris
# grace: 30m
# max_duration: 2h
# expected: Exit code 0 and status "ok".
# expected.fr: Code de sortie 0 et statut « ok ».
# result: json
# result.fields: status(enum: ok|partial|failure), duration_s(number, s), failed(list)
# severity: critical
# tags: backup, nightly
# owner: admin
# docs: https://example.com/runbooks/nightly-backup
# --- end ---
set -euo pipefail
"""


def test_full_header():
    parsed = parse_header(FULL)
    assert parsed.found
    assert parsed.errors == []
    header = parsed.header
    assert header.id == "nightly-backup"
    assert header.line == 2
    assert header.text("title", "fr") == "Sauvegarde nocturne"
    assert header.text("title", "de") == "Nightly backup"
    assert header.text("description", None) == "Database dump and mirror."
    (cron,) = header.cron
    assert cron.expression == "0 3 * * *"
    assert cron.user == "root"
    assert cron.command.startswith("/opt/scripts/nightly-backup.sh")
    assert header.host == "backup-host"
    assert header.timezone == "Europe/Paris"
    assert header.grace == timedelta(minutes=30)
    assert header.max_duration == timedelta(hours=2)
    assert header.result is ResultKind.JSON
    assert header.severity is Severity.CRITICAL
    assert header.tags == ("backup", "nightly")
    assert header.docs == "https://example.com/runbooks/nightly-backup"
    status = header.status_field
    assert status.options == ("ok", "partial", "failure")
    assert status.outcomes["partial"] is Outcome.PARTIAL
    assert [f.name for f in header.result_fields] == ["status", "duration_s", "failed"]
    assert header.result_fields[1].unit == "s"
    assert header.result_fields[2].type is FieldType.LIST


def test_no_header():
    parsed = parse_header("#!/bin/sh\necho hello\n")
    assert not parsed.found
    assert parsed.header is None


def test_header_too_far_down_is_ignored():
    text = "\n" * 60 + "# --- cronkeeper ---\n# id: x\n# --- end ---\n"
    assert not parse_header(text).found


@pytest.mark.parametrize(
    ("prefix", "shebang"),
    [("//", "// node"), ("--", "-- lua"), (";", "; ini"), ("REM", "@echo off"), ("##", "")],
)
def test_comment_prefixes(prefix, shebang):
    text = (
        f"{shebang}\n{prefix} --- cronkeeper ---\n{prefix} id: job\n{prefix} title: Job\n"
        f"{prefix} schedule: manual\n{prefix} --- end ---\n"
    )
    parsed = parse_header(text)
    assert parsed.errors == []
    assert parsed.header.manual


def test_python_header_and_schedule_every():
    text = (
        '#!/usr/bin/env python3\n"""Doc."""\n# --- cronkeeper ---\n# id: gpu-watch\n'
        "# title: GPU\n# schedule: every 5m\n# --- end ---\n"
    )
    header = parse_header(text).header
    assert header.every == timedelta(minutes=5)
    assert header.cron == ()


def test_several_cron_lines_and_aliases():
    text = (
        "# --- cronkeeper ---\n# id: frigate\n# title: Frigate\n"
        "# cron: */15 * * * * root /opt/frigate.sh\n"
        "# cron: @hourly root /opt/frigate.sh --hourly\n"
        "# cron: @reboot root /opt/frigate.sh --boot\n# --- end ---\n"
    )
    header = parse_header(text).header
    assert [c.expression for c in header.cron] == ["*/15 * * * *", "0 * * * *", "@reboot"]
    assert header.cron[2].at_reboot


def test_expect_success_within_and_skipped_status():
    text = (
        "# --- cronkeeper ---\n# id: usb-backup\n# title: USB backup\n"
        "# cron: */10 * * * * root /opt/usb-backup.sh\n# expect_success_within: 7d\n"
        "# result: json\n# result.fields: status(enum: ok|failure|no_disk=skipped)\n"
        "# --- end ---\n"
    )
    header = parse_header(text).header
    assert header.expect_success_within == timedelta(days=7)
    assert header.status_field.outcomes == {
        "ok": Outcome.OK,
        "failure": Outcome.FAILURE,
        "no_disk": Outcome.SKIPPED,
    }


def _codes(text):
    return [(e.code, e.field, e.line) for e in parse_header(text).errors]


def test_missing_fields_point_at_opening_line():
    assert _codes("x\n# --- cronkeeper ---\n# --- end ---\n") == [
        (ErrorCode.MISSING_FIELD, "id", 2),
        (ErrorCode.MISSING_FIELD, "title", 2),
        (ErrorCode.MISSING_FIELD, "cron", 2),
    ]


def test_no_end():
    parsed = parse_header("# --- cronkeeper ---\n# id: a\n# title: A\n")
    assert [e.code for e in parsed.errors] == [ErrorCode.NO_END]
    assert parsed.header is None


@pytest.mark.parametrize(
    ("line", "code", "field"),
    [
        ("cron: 0 3 * * root", ErrorCode.INVALID_CRON, "cron"),
        ("cron: 61 3 * * * root /x", ErrorCode.INVALID_CRON, "cron"),
        ("cron: @sometimes root /x", ErrorCode.INVALID_CRON, "cron"),
        ("timezone: Mars/Olympus", ErrorCode.INVALID_TIMEZONE, "timezone"),
        ("grace: soon", ErrorCode.INVALID_DURATION, "grace"),
        ("max_duration: 0m", ErrorCode.INVALID_DURATION, "max_duration"),
        ("severity: urgent", ErrorCode.INVALID_VALUE, "severity"),
        ("result: xml", ErrorCode.INVALID_VALUE, "result"),
        ("docs: not-a-url", ErrorCode.INVALID_VALUE, "docs"),
        ("title: Again", ErrorCode.DUPLICATE_FIELD, "title"),
        ("just text", ErrorCode.BAD_LINE, ""),
    ],
)
def test_invalid_values(line, code, field):
    text = (
        "# --- cronkeeper ---\n# id: ok-id\n# title: T\n# cron: 0 3 * * * root /x\n"
        f"# {line}\n# --- end ---\n"
    )
    errors = parse_header(text).errors
    assert [(e.code, e.field, e.line) for e in errors] == [(code, field, 5)]


def test_invalid_id():
    text = "# --- cronkeeper ---\n# id: Bad_Id\n# title: T\n# schedule: manual\n# --- end ---\n"
    assert _codes(text) == [(ErrorCode.INVALID_ID, "id", 2)]


def test_cron_and_schedule():
    text = (
        "# --- cronkeeper ---\n# id: a\n# title: A\n# cron: 0 3 * * * root /x\n"
        "# schedule: manual\n# --- end ---\n"
    )
    assert [e.code for e in parse_header(text).errors] == [ErrorCode.CRON_AND_SCHEDULE]


def test_result_fields_need_json():
    text = (
        "# --- cronkeeper ---\n# id: a\n# title: A\n# schedule: manual\n"
        "# result.fields: duration_s(number, s)\n# --- end ---\n"
    )
    assert [(e.code, e.field) for e in parse_header(text).errors] == [
        (ErrorCode.INVALID_VALUE, "result")
    ]


def test_unknown_field_is_a_warning():
    text = (
        "# --- cronkeeper ---\n# id: a\n# title: A\n# schedule: manual\n"
        "# colour: blue\n# --- end ---\n"
    )
    parsed = parse_header(text)
    assert parsed.header is not None
    assert [e.code for e in parsed.errors] == [ErrorCode.UNKNOWN_FIELD]
    assert parsed.errors[0].is_warning
    assert parsed.blocking == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("90s", timedelta(seconds=90)),
        ("30m", timedelta(minutes=30)),
        ("2h", timedelta(hours=2)),
        ("1d", timedelta(days=1)),
        ("1h30m", timedelta(minutes=90)),
        ("1h 30m", timedelta(minutes=90)),
        ("0s", None),
        ("", None),
        ("10", None),
        ("abc", None),
    ],
)
def test_parse_duration(text, expected):
    assert parse_duration(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "status(enum)",
        "status(enum: ok|ok)",
        "status(enum: ok|done=finished)",
        "a(number), a(number)",
        "a(colour)",
        "a(number: 1|2)",
        "a",
        "",
    ],
)
def test_invalid_result_fields(text):
    assert parse_result_fields(text) is None


def test_cron_line_without_user():
    line = parse_cron_line("5 4 * * 1 /opt/x.sh --flag", with_user=False)
    assert line.user == ""
    assert line.command == "/opt/x.sh --flag"
    assert parse_cron_line("5 4 * * 1", with_user=False) is None


@pytest.mark.parametrize("name", ["header.sh", "header.py", "header.ps1"])
def test_templates_are_valid(name):
    template = Path(__file__).parents[1] / "templates" / name
    parsed = parse_header(template.read_text(encoding="utf-8"))
    assert parsed.found
    assert parsed.errors == []
