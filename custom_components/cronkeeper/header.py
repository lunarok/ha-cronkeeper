"""The Cronkeeper header of a script: parse, validate, compare with a crontab.

This module only uses the standard library (``cronsim`` is used when it is
installed, to check cron expressions fully), so that it also runs on its own as
a command line validator, for example in a pre-commit hook of the scripts
repository::

    python header.py check nightly-backup.sh usb-backup.sh
    python header.py check --crontab /etc/crontab *.sh
    crontab -l | python header.py check --crontab - --crontab-user root *.sh

A header is a block of comment lines near the top of the file::

    # --- cronkeeper ---
    # id: nightly-backup
    # title: Nightly backup
    # cron: 0 3 * * * root /opt/scripts/nightly-backup.sh
    # --- end ---

The comment prefix (``#``, ``//``, ``--``, ``;``, ``REM``) is taken from the
opening line and removed from the following lines.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:  # Full check of cron expressions when cronsim is installed (always in HA).
    from cronsim import CronSim, CronSimError
except ImportError:  # pragma: no cover - exercised only without cronsim
    CronSim = None  # type: ignore[assignment,misc]
    CronSimError = ValueError  # type: ignore[assignment,misc]

# Only the beginning of a file is searched for a header.
MAX_HEADER_START_LINE = 50
MAX_HEADER_LINES = 200

OPENING = re.compile(
    r"^\s*(?P<prefix>#+|//|--|;+|REM\b|rem\b)\s*-{3}\s*cronkeeper\s*-{3}\s*$", re.IGNORECASE
)
CLOSING = re.compile(r"^-{3}\s*end\s*-{3}$", re.IGNORECASE)
KEY_VALUE = re.compile(r"^(?P<key>[a-z_]+(?:\.[a-z_]+)?)\s*:\s*(?P<value>.*)$")
ID = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
LANGUAGE = re.compile(r"^[a-z]{2}$")
DURATION = re.compile(r"^(?:(?P<d>\d+)d)?(?:(?P<h>\d+)h)?(?:(?P<m>\d+)m)?(?:(?P<s>\d+)s)?$")
EVERY = re.compile(r"^every\s+(?P<interval>\S+)$")
FIELD_SPEC = re.compile(r"^(?P<name>[a-z_][a-z0-9_]*)\s*\((?P<spec>[^()]*)\)$")
URL = re.compile(r"^https?://\S+$")

CRON_ALIASES = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}
REBOOT = "@reboot"

TRANSLATABLE = frozenset({"title", "description", "expected"})
SINGLE_FIELDS = frozenset(
    {
        "id",
        "title",
        "description",
        "schedule",
        "host",
        "timezone",
        "grace",
        "max_duration",
        "expect_success_within",
        "expected",
        "result",
        "result.fields",
        "severity",
        "tags",
        "owner",
        "docs",
    }
)
REPEATABLE_FIELDS = frozenset({"cron"})


class Severity(StrEnum):
    """How much a problem matters."""

    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class ResultKind(StrEnum):
    """What a script sends at the end of a run."""

    NONE = "none"
    JSON = "json"
    TEXT = "text"


class FieldType(StrEnum):
    """Type of a field of the JSON result."""

    NUMBER = "number"
    INTEGER = "integer"
    STRING = "string"
    BOOLEAN = "boolean"
    ENUM = "enum"
    LIST = "list"
    TIMESTAMP = "timestamp"


class Outcome(StrEnum):
    """What a value of the ``status`` field means for the run."""

    OK = "ok"
    PARTIAL = "partial"
    FAILURE = "failure"
    SKIPPED = "skipped"  # Ran correctly but had nothing to do (e.g. disk absent).


class ErrorCode(StrEnum):
    """Why a header is refused (errors) or questionable (warnings)."""

    NO_END = "no_end"
    BAD_LINE = "bad_line"
    MISSING_FIELD = "missing_field"
    DUPLICATE_FIELD = "duplicate_field"
    INVALID_VALUE = "invalid_value"
    INVALID_ID = "invalid_id"
    INVALID_CRON = "invalid_cron"
    INVALID_SCHEDULE = "invalid_schedule"
    CRON_AND_SCHEDULE = "cron_and_schedule"
    INVALID_TIMEZONE = "invalid_timezone"
    INVALID_DURATION = "invalid_duration"
    INVALID_RESULT_FIELDS = "invalid_result_fields"
    DUPLICATE_ID = "duplicate_id"
    UNKNOWN_FIELD = "unknown_field"  # warning only


WARNINGS = frozenset({ErrorCode.UNKNOWN_FIELD})


@dataclass(frozen=True, slots=True)
class HeaderError:
    """A problem in a header, with the line where it is (1-based)."""

    code: ErrorCode
    line: int
    field: str = ""
    value: str = ""

    @property
    def is_warning(self) -> bool:
        """Return True for a problem that does not stop the header from being used."""
        return self.code in WARNINGS

    def message(self) -> str:
        """Return an English explanation, for the command line."""
        what = {
            ErrorCode.NO_END: "the header has no '--- end ---' line",
            ErrorCode.BAD_LINE: "expected 'field: value'",
            ErrorCode.MISSING_FIELD: f"required field '{self.field}' is missing",
            ErrorCode.DUPLICATE_FIELD: f"field '{self.field}' is given twice",
            ErrorCode.INVALID_VALUE: f"invalid value for '{self.field}'",
            ErrorCode.INVALID_ID: "id must be lowercase letters, digits and dashes (max 64)",
            ErrorCode.INVALID_CRON: "expected a crontab line: 5 fields (or @alias), user, command",
            ErrorCode.INVALID_SCHEDULE: "schedule must be 'every <duration>' or 'manual'",
            ErrorCode.CRON_AND_SCHEDULE: "give either 'cron' or 'schedule', not both",
            ErrorCode.INVALID_TIMEZONE: "unknown time zone",
            ErrorCode.INVALID_DURATION: f"'{self.field}' must be a duration such as 30m, 2h, 1d",
            ErrorCode.INVALID_RESULT_FIELDS: "expected name(type[: options][, unit]), ...",
            ErrorCode.DUPLICATE_ID: "another script already uses this id",
            ErrorCode.UNKNOWN_FIELD: f"unknown field '{self.field}' (ignored)",
        }[self.code]
        return f"{what}: {self.value}" if self.value else what


@dataclass(frozen=True, slots=True)
class CronLine:
    """One line of a system crontab: when, as whom, what."""

    expression: str  # Always 5 fields; aliases are expanded, @reboot kept as is.
    user: str
    command: str
    line: int = 0

    @property
    def at_reboot(self) -> bool:
        """Return True for a line that runs once at boot."""
        return self.expression == REBOOT

    def normalized(self) -> str:
        """Return the line with single spaces, for comparisons."""
        return " ".join((self.expression, self.user, " ".join(self.command.split())))


@dataclass(frozen=True, slots=True)
class ResultField:
    """A field of the JSON result exposed as an entity."""

    name: str
    type: FieldType
    unit: str | None = None
    options: tuple[str, ...] = ()
    # For the ``status`` enum: what each value means.
    outcomes: dict[str, Outcome] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Header:
    """A valid header."""

    id: str
    title: dict[str, str]  # language -> text; "" is the default language.
    line: int  # Line of the opening marker.
    block: str = ""  # The header lines, markers included: enough to parse it again.
    description: dict[str, str] = field(default_factory=dict)
    expected: dict[str, str] = field(default_factory=dict)
    cron: tuple[CronLine, ...] = ()
    every: timedelta | None = None
    manual: bool = False
    host: str | None = None
    timezone: str | None = None
    grace: timedelta | None = None
    max_duration: timedelta | None = None
    expect_success_within: timedelta | None = None
    result: ResultKind = ResultKind.NONE
    result_fields: tuple[ResultField, ...] = ()
    severity: Severity = Severity.WARNING
    tags: tuple[str, ...] = ()
    owner: str | None = None
    docs: str | None = None

    def text(self, which: str, language: str | None) -> str | None:
        """Return title, description or expected in a language, or the default one."""
        values: dict[str, str] = getattr(self, which)
        if language and language in values:
            return values[language]
        return values.get("")

    @property
    def status_field(self) -> ResultField | None:
        """Return the ``status`` enum field that gives the outcome of a run, if any."""
        for result_field in self.result_fields:
            if result_field.name == "status" and result_field.type is FieldType.ENUM:
                return result_field
        return None


@dataclass(slots=True)
class ParseResult:
    """What was found in a file: no header, a header, or errors."""

    header: Header | None = None
    found: bool = False
    errors: list[HeaderError] = field(default_factory=list)

    @property
    def blocking(self) -> list[HeaderError]:
        """Return the errors that make the header unusable."""
        return [error for error in self.errors if not error.is_warning]


def parse_duration(text: str) -> timedelta | None:
    """Parse ``90s``, ``30m``, ``2h``, ``1d``, ``1h30m``; None when invalid or zero."""
    match = DURATION.match(text.strip().lower().replace(" ", ""))
    if not match or not any(match.groupdict().values()):
        return None
    parts = {key: int(value or 0) for key, value in match.groupdict().items()}
    duration = timedelta(days=parts["d"], hours=parts["h"], minutes=parts["m"], seconds=parts["s"])
    return duration if duration > timedelta(0) else None


def parse_cron_line(text: str, line: int = 0, with_user: bool = True) -> CronLine | None:
    """Parse a crontab line (system format with user when ``with_user``)."""
    parts = text.split()
    if not parts:
        return None
    if parts[0].startswith("@"):
        alias = parts[0].lower()
        if alias != REBOOT and alias not in CRON_ALIASES:
            return None
        expression, rest = CRON_ALIASES.get(alias, REBOOT), parts[1:]
    else:
        if len(parts) < 5:
            return None
        expression, rest = " ".join(parts[:5]), parts[5:]
        if not valid_cron_expression(expression):
            return None
    if with_user:
        if len(rest) < 2:
            return None
        user, command = rest[0], " ".join(rest[1:])
    else:
        if not rest:
            return None
        user, command = "", " ".join(rest)
    return CronLine(expression=expression, user=user, command=command, line=line)


_CRON_FIELD = re.compile(r"^[0-9A-Za-z*/,\-?LW#]+$")


def valid_cron_expression(expression: str) -> bool:
    """Return True for a valid 5-field cron expression."""
    if len(expression.split()) != 5:
        return False
    if CronSim is None:  # pragma: no cover
        return all(_CRON_FIELD.match(part) for part in expression.split())
    try:
        CronSim(expression, datetime(2000, 1, 1, tzinfo=UTC))
    except (CronSimError, ValueError, KeyError, IndexError):
        return False
    return True


def _timezone_ok(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def _split_top_level(text: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    parts, depth, current = [], 0, []
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def parse_result_fields(text: str) -> tuple[ResultField, ...] | None:
    """Parse ``status(enum: ok|partial|failure|no_disk=skipped), duration_s(number, s)``."""
    fields: list[ResultField] = []
    names: set[str] = set()
    for item in _split_top_level(text):
        match = FIELD_SPEC.match(item)
        if not match or match["name"] in names:
            return None
        names.add(match["name"])
        spec = [part.strip() for part in match["spec"].split(",")]
        if not spec[0] or len(spec) > 2:
            return None
        type_text, _, options_text = spec[0].partition(":")
        try:
            field_type = FieldType(type_text.strip().lower())
        except ValueError:
            return None
        unit = spec[1] if len(spec) == 2 and spec[1] else None
        options: list[str] = []
        outcomes: dict[str, Outcome] = {}
        if field_type is FieldType.ENUM:
            for option in options_text.split("|"):
                value, _, meaning = option.strip().partition("=")
                value = value.strip()
                if not value or value in options:
                    return None
                options.append(value)
                if match["name"] == "status":
                    try:
                        outcomes[value] = Outcome((meaning or value).strip().lower())
                    except ValueError:
                        return None
            if not options:
                return None
        elif options_text.strip():
            return None
        fields.append(
            ResultField(
                name=match["name"],
                type=field_type,
                unit=unit,
                options=tuple(options),
                outcomes=outcomes,
            )
        )
    return tuple(fields) if fields else None


def _find_block(lines: list[str]) -> tuple[int, str] | None:
    for index, line in enumerate(lines[:MAX_HEADER_START_LINE]):
        match = OPENING.match(line)
        if match:
            return index, match["prefix"]
    return None


def parse_header(text: str) -> ParseResult:  # noqa: PLR0912, PLR0915
    """Find and parse the header of a file."""
    lines = text.splitlines()
    block = _find_block(lines)
    result = ParseResult()
    if block is None:
        return result
    result.found = True
    start, prefix = block
    opening_line = start + 1

    raw: dict[str, tuple[str, int]] = {}
    cron_values: list[tuple[str, int]] = []
    closed = False
    end_index = start
    for index in range(start + 1, min(len(lines), start + 1 + MAX_HEADER_LINES)):
        number = index + 1
        content = lines[index].strip()
        if content[: len(prefix)].lower() == prefix.lower():
            content = content[len(prefix) :].strip()
        if CLOSING.match(content):
            closed = True
            end_index = index
            break
        if not content:
            continue
        match = KEY_VALUE.match(content)
        if not match:
            result.errors.append(HeaderError(ErrorCode.BAD_LINE, number, value=content))
            continue
        key, value = match["key"], match["value"].strip()
        base, _, language = key.partition(".")
        if key in REPEATABLE_FIELDS:
            cron_values.append((value, number))
            continue
        known = key in SINGLE_FIELDS or (base in TRANSLATABLE and LANGUAGE.match(language))
        if not known:
            result.errors.append(HeaderError(ErrorCode.UNKNOWN_FIELD, number, field=key))
            continue
        if key in raw:
            result.errors.append(HeaderError(ErrorCode.DUPLICATE_FIELD, number, field=key))
            continue
        raw[key] = (value, number)

    if not closed:
        result.errors.append(HeaderError(ErrorCode.NO_END, opening_line))
        return result

    def error(code: ErrorCode, key: str, line: int | None = None) -> None:
        value, number = raw.get(key, ("", opening_line))
        result.errors.append(HeaderError(code, line or number, field=key, value=value))

    values: dict[str, object] = {}

    # Required fields.
    for key in ("id", "title"):
        if not raw.get(key, ("",))[0]:
            error(ErrorCode.MISSING_FIELD, key, opening_line if key not in raw else None)
    if "id" in raw and raw["id"][0] and not ID.match(raw["id"][0]):
        error(ErrorCode.INVALID_ID, "id")

    # When it runs.
    cron_lines: list[CronLine] = []
    for value, number in cron_values:
        cron_line = parse_cron_line(value, number)
        if cron_line is None:
            result.errors.append(HeaderError(ErrorCode.INVALID_CRON, number, "cron", value))
        else:
            cron_lines.append(cron_line)
    if "schedule" in raw:
        if cron_values:
            error(ErrorCode.CRON_AND_SCHEDULE, "schedule")
        schedule = raw["schedule"][0].strip().lower()
        every = EVERY.match(schedule)
        if schedule == "manual":
            values["manual"] = True
        elif every and parse_duration(every["interval"]):
            values["every"] = parse_duration(every["interval"])
        else:
            error(ErrorCode.INVALID_SCHEDULE, "schedule")
    elif not cron_values:
        result.errors.append(HeaderError(ErrorCode.MISSING_FIELD, opening_line, field="cron"))

    if "timezone" in raw and not _timezone_ok(raw["timezone"][0]):
        error(ErrorCode.INVALID_TIMEZONE, "timezone")
    for key in ("grace", "max_duration", "expect_success_within"):
        if key in raw:
            duration = parse_duration(raw[key][0])
            if duration is None:
                error(ErrorCode.INVALID_DURATION, key)
            values[key] = duration

    # Result.
    result_kind = ResultKind.NONE
    if "result" in raw:
        try:
            result_kind = ResultKind(raw["result"][0].lower())
        except ValueError:
            error(ErrorCode.INVALID_VALUE, "result")
    result_fields: tuple[ResultField, ...] = ()
    if "result.fields" in raw:
        parsed = parse_result_fields(raw["result.fields"][0])
        if parsed is None:
            error(ErrorCode.INVALID_RESULT_FIELDS, "result.fields")
        else:
            result_fields = parsed
            if result_kind is not ResultKind.JSON:
                error(ErrorCode.INVALID_VALUE, "result")

    severity = Severity.WARNING
    if "severity" in raw:
        try:
            severity = Severity(raw["severity"][0].lower())
        except ValueError:
            error(ErrorCode.INVALID_VALUE, "severity")
    if "docs" in raw and not URL.match(raw["docs"][0]):
        error(ErrorCode.INVALID_VALUE, "docs")

    if result.blocking:
        return result

    def texts(base: str) -> dict[str, str]:
        found = {"": raw[base][0]} if base in raw and raw[base][0] else {}
        for key, (value, _) in raw.items():
            name, _, language = key.partition(".")
            if name == base and language and value:
                found[language] = value
        return found

    result.header = Header(
        id=raw["id"][0],
        title=texts("title"),
        line=opening_line,
        block="\n".join(lines[start : end_index + 1]),
        description=texts("description"),
        expected=texts("expected"),
        cron=tuple(cron_lines),
        every=values.get("every"),  # type: ignore[arg-type]
        manual=bool(values.get("manual")),
        host=raw.get("host", (None,))[0] or None,
        timezone=raw.get("timezone", (None,))[0] or None,
        grace=values.get("grace"),  # type: ignore[arg-type]
        max_duration=values.get("max_duration"),  # type: ignore[arg-type]
        expect_success_within=values.get("expect_success_within"),  # type: ignore[arg-type]
        result=result_kind,
        result_fields=result_fields,
        severity=severity,
        tags=tuple(tag.strip() for tag in raw.get("tags", ("",))[0].split(",") if tag.strip()),
        owner=raw.get("owner", (None,))[0] or None,
        docs=raw.get("docs", (None,))[0] or None,
    )
    return result


# --- Comparison with a real crontab -------------------------------------------------------------


def parse_crontab(text: str, user: str | None = None) -> list[CronLine]:
    """Parse a crontab; ``user`` for a user crontab (no user column), None for /etc/crontab."""
    lines = []
    for number, raw in enumerate(text.splitlines(), start=1):
        content = raw.strip()
        if not content or content.startswith("#"):
            continue
        first = content.split()[0]
        if "=" in first and not first.startswith(("@", "*")) and not first[0].isdigit():
            continue  # Variable assignment such as MAILTO=...
        cron_line = parse_cron_line(content, number, with_user=user is None)
        if cron_line is None:
            continue
        if user is not None:
            cron_line = CronLine(cron_line.expression, user, cron_line.command, number)
        lines.append(cron_line)
    return lines


class Drift(StrEnum):
    """How a header line differs from the crontab."""

    MISSING = "missing"  # No crontab line runs this command.
    SCHEDULE = "schedule"  # The command runs, at another time or as another user.


@dataclass(frozen=True, slots=True)
class CronDrift:
    """A header cron line that the crontab does not match."""

    kind: Drift
    expected: CronLine
    actual: CronLine | None = None


def compare_with_crontab(header: Header, crontab: list[CronLine]) -> list[CronDrift]:
    """Return the header cron lines that the crontab does not have as such."""
    actual = {line.normalized() for line in crontab}
    drifts = []
    for expected in header.cron:
        if expected.normalized() in actual:
            continue
        command = " ".join(expected.command.split())
        same_command = next(
            (line for line in crontab if " ".join(line.command.split()) == command), None
        )
        if same_command is None:
            drifts.append(CronDrift(Drift.MISSING, expected))
        else:
            drifts.append(CronDrift(Drift.SCHEDULE, expected, same_command))
    return drifts


# --- Command line -------------------------------------------------------------------------------


def _check(args: argparse.Namespace) -> int:  # noqa: PLR0912
    crontab: list[CronLine] | None = None
    if args.crontab:
        source = sys.stdin.read() if args.crontab == "-" else Path(args.crontab).read_text()
        crontab = parse_crontab(source, args.crontab_user)
    failed = False
    ids: dict[str, str] = {}
    for name in args.files:
        try:
            text = Path(name).read_text(encoding="utf-8", errors="replace")
        except OSError as err:
            print(f"{name}: cannot read: {err.strerror}")
            failed = True
            continue
        parsed = parse_header(text)
        if not parsed.found:
            if args.require:
                print(f"{name}: no cronkeeper header")
                failed = True
            continue
        for problem in parsed.errors:
            level = "warning" if problem.is_warning else "error"
            print(f"{name}:{problem.line}: {level}: {problem.message()}")
            failed = failed or not problem.is_warning
        header = parsed.header
        if header is None:
            continue
        if header.id in ids:
            print(f"{name}:{header.line}: error: id '{header.id}' is also used by {ids[header.id]}")
            failed = True
        ids[header.id] = name
        if crontab is not None and (args.host is None or header.host in (None, args.host)):
            for drift in compare_with_crontab(header, crontab):
                where = f"{name}:{drift.expected.line}"
                if drift.kind is Drift.MISSING:
                    print(f"{where}: error: no crontab line runs this command")
                else:
                    assert drift.actual is not None
                    print(
                        f"{where}: error: crontab line {drift.actual.line} differs: "
                        f"'{drift.actual.normalized()}'"
                    )
                failed = True
        if not args.quiet:
            print(f"{name}: ok ({header.id})")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    """Run the command line validator."""
    parser = argparse.ArgumentParser(
        prog="cronkeeper-header", description="Check Cronkeeper headers of scripts."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check the header of each file")
    check.add_argument("files", nargs="+")
    check.add_argument("--crontab", help="crontab file to compare with ('-' for stdin)")
    check.add_argument(
        "--crontab-user",
        help="the crontab is a user crontab (crontab -l) of this user, without user column",
    )
    check.add_argument("--host", help="only compare scripts of this host (header 'host')")
    check.add_argument("--require", action="store_true", help="fail on files without a header")
    check.add_argument("-q", "--quiet", action="store_true", help="print problems only")
    args = parser.parse_args(argv)
    return _check(args)


if __name__ == "__main__":
    sys.exit(main())
