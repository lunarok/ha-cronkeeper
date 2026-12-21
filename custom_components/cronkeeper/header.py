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
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from enum import StrEnum
from pathlib import Path
from typing import Any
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
PATH_PART = re.compile(r"(?:^|\.)(?P<key>[^.\[\]\s]+)|\[(?P<index>\d+)\]")
OBJECT_ID = re.compile(r"^[a-z0-9_]{1,128}$")
ICON = re.compile(r"^[a-z]+:[a-z0-9-]+$")
MAX_ATTRIBUTE_LENGTH = 4096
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
        "severity",
        "tags",
        "owner",
        "docs",
        "overlap",
        "entity_names",
    }
)
REPEATABLE_FIELDS = frozenset({"cron", "result.fields", "result.binary"})

# device class: (units, state classes). Generated from Home Assistant; a test checks
# that every unit and state class here is still accepted by Home Assistant.
DEVICE_CLASSES: dict[str, tuple[frozenset[str | None] | None, frozenset[str]]] = {
    "date": (None, frozenset()),
    "enum": (None, frozenset()),
    "timestamp": (None, frozenset()),
    "uptime": (None, frozenset()),
    "absolute_humidity": (frozenset({"g/m³", "mg/m³"}), frozenset({"measurement"})),
    "apparent_power": (frozenset({"VA", "kVA", "mVA"}), frozenset({"measurement"})),
    "aqi": (frozenset({None}), frozenset({"measurement"})),
    "area": (
        frozenset({"ac", "cm²", "ft²", "ha", "in²", "km²", "mi²", "mm²", "m²", "yd²"}),
        frozenset({"measurement", "measurement_angle", "total", "total_increasing"}),
    ),
    "atmospheric_pressure": (
        frozenset(
            {
                "Pa",
                "atm",
                "bar",
                "cbar",
                "hPa",
                "inHg",
                "inH₂O",
                "kPa",
                "mPa",
                "mbar",
                "mmHg",
                "psi",
            }
        ),
        frozenset({"measurement"}),
    ),
    "battery": (frozenset({"%"}), frozenset({"measurement"})),
    "blood_glucose_concentration": (frozenset({"mg/dL", "mmol/L"}), frozenset({"measurement"})),
    "carbon_monoxide": (frozenset({"mg/m³", "ppb", "ppm", "μg/m³"}), frozenset({"measurement"})),
    "carbon_dioxide": (frozenset({"ppm"}), frozenset({"measurement"})),
    "conductivity": (frozenset({"S/cm", "mS/cm", "μS/cm"}), frozenset({"measurement"})),
    "current": (frozenset({"A", "mA", "μA"}), frozenset({"measurement"})),
    "data_rate": (
        frozenset(
            {
                "B/s",
                "GB/s",
                "Gbit/s",
                "GiB/s",
                "KiB/s",
                "MB/s",
                "Mbit/s",
                "MiB/s",
                "bit/s",
                "kB/s",
                "kbit/s",
            }
        ),
        frozenset({"measurement"}),
    ),
    "data_size": (
        frozenset(
            {
                "B",
                "EB",
                "EiB",
                "GB",
                "Gbit",
                "GiB",
                "KiB",
                "MB",
                "Mbit",
                "MiB",
                "PB",
                "PiB",
                "TB",
                "TiB",
                "YB",
                "YiB",
                "ZB",
                "ZiB",
                "bit",
                "kB",
                "kbit",
            }
        ),
        frozenset({"measurement", "measurement_angle", "total", "total_increasing"}),
    ),
    "distance": (
        frozenset({"cm", "ft", "in", "km", "m", "mi", "mm", "nmi", "yd"}),
        frozenset({"measurement", "measurement_angle", "total", "total_increasing"}),
    ),
    "duration": (
        frozenset({"d", "h", "min", "ms", "s", "μs"}),
        frozenset({"measurement", "measurement_angle", "total", "total_increasing"}),
    ),
    "energy": (
        frozenset(
            {
                "GJ",
                "GWh",
                "Gcal",
                "J",
                "MJ",
                "MWh",
                "Mcal",
                "TWh",
                "Wh",
                "cal",
                "kJ",
                "kWh",
                "kcal",
                "mWh",
                "thm",
            }
        ),
        frozenset({"total", "total_increasing"}),
    ),
    "energy_distance": (
        frozenset({"Wh/km", "kWh/100km", "km/kWh", "mi/kWh"}),
        frozenset({"measurement"}),
    ),
    "energy_storage": (
        frozenset(
            {
                "GJ",
                "GWh",
                "Gcal",
                "J",
                "MJ",
                "MWh",
                "Mcal",
                "TWh",
                "Wh",
                "cal",
                "kJ",
                "kWh",
                "kcal",
                "mWh",
                "thm",
            }
        ),
        frozenset({"measurement"}),
    ),
    "frequency": (frozenset({"GHz", "Hz", "MHz", "kHz", "mHz"}), frozenset({"measurement"})),
    "gas": (frozenset({"CCF", "L", "MCF", "ft³", "m³"}), frozenset({"total", "total_increasing"})),
    "humidity": (frozenset({"%"}), frozenset({"measurement"})),
    "illuminance": (frozenset({"lx"}), frozenset({"measurement"})),
    "irradiance": (frozenset({"BTU/(h⋅ft²)", "W/m²"}), frozenset({"measurement"})),
    "moisture": (frozenset({"%"}), frozenset({"measurement"})),
    "monetary": (None, frozenset({"total"})),
    "nitrogen_dioxide": (frozenset({"ppb", "ppm", "μg/m³"}), frozenset({"measurement"})),
    "nitrogen_monoxide": (frozenset({"ppb", "μg/m³"}), frozenset({"measurement"})),
    "nitrous_oxide": (frozenset({"μg/m³"}), frozenset({"measurement"})),
    "ozone": (frozenset({"ppb", "ppm", "μg/m³"}), frozenset({"measurement"})),
    "ph": (frozenset({None}), frozenset({"measurement"})),
    "pm1": (frozenset({"μg/m³"}), frozenset({"measurement"})),
    "pm10": (frozenset({"μg/m³"}), frozenset({"measurement"})),
    "pm25": (frozenset({"μg/m³"}), frozenset({"measurement"})),
    "pm4": (frozenset({"μg/m³"}), frozenset({"measurement"})),
    "power_factor": (frozenset({"%", None}), frozenset({"measurement"})),
    "power": (frozenset({"GW", "MW", "TW", "W", "kW", "mW"}), frozenset({"measurement"})),
    "precipitation": (
        frozenset({"cm", "in", "mm"}),
        frozenset({"measurement", "measurement_angle", "total", "total_increasing"}),
    ),
    "precipitation_intensity": (
        frozenset({"in/d", "in/h", "mm/d", "mm/h"}),
        frozenset({"measurement"}),
    ),
    "pressure": (
        frozenset(
            {
                "Pa",
                "atm",
                "bar",
                "cbar",
                "hPa",
                "inHg",
                "inH₂O",
                "kPa",
                "mPa",
                "mbar",
                "mmHg",
                "psi",
            }
        ),
        frozenset({"measurement"}),
    ),
    "radon": (frozenset({"Bq/m³", "pCi/L"}), frozenset({"measurement"})),
    "reactive_energy": (frozenset({"kvarh", "varh"}), frozenset({"total", "total_increasing"})),
    "reactive_power": (frozenset({"kvar", "mvar", "var"}), frozenset({"measurement"})),
    "signal_strength": (frozenset({"dB", "dBm"}), frozenset({"measurement"})),
    "sound_pressure": (frozenset({"dB", "dBA"}), frozenset({"measurement"})),
    "speed": (
        frozenset(
            {
                "Beaufort",
                "ft/s",
                "in/d",
                "in/h",
                "in/s",
                "km/h",
                "kn",
                "m/min",
                "m/s",
                "mm/d",
                "mm/h",
                "mm/s",
                "mph",
            }
        ),
        frozenset({"measurement"}),
    ),
    "sulphur_dioxide": (frozenset({"ppb", "μg/m³"}), frozenset({"measurement"})),
    "temperature": (frozenset({"K", "°C", "°F"}), frozenset({"measurement"})),
    "temperature_delta": (frozenset({"K", "°C", "°F"}), frozenset({"measurement"})),
    "volatile_organic_compounds": (frozenset({"mg/m³", "μg/m³"}), frozenset({"measurement"})),
    "volatile_organic_compounds_parts": (frozenset({"ppb", "ppm"}), frozenset({"measurement"})),
    "voltage": (frozenset({"MV", "V", "kV", "mV", "μV"}), frozenset({"measurement"})),
    "volume": (
        frozenset({"CCF", "L", "MCF", "fl. oz.", "ft³", "gal", "mL", "m³"}),
        frozenset({"total", "total_increasing"}),
    ),
    "volume_storage": (
        frozenset({"CCF", "L", "MCF", "fl. oz.", "ft³", "gal", "mL", "m³"}),
        frozenset({"measurement"}),
    ),
    "volume_flow_rate": (
        frozenset(
            {
                "L/h",
                "L/min",
                "L/s",
                "ft³/min",
                "gal/d",
                "gal/h",
                "gal/min",
                "mL/s",
                "m³/h",
                "m³/min",
                "m³/s",
            }
        ),
        frozenset({"measurement"}),
    ),
    "water": (
        frozenset({"CCF", "L", "MCF", "ft³", "gal", "m³"}),
        frozenset({"total", "total_increasing"}),
    ),
    "weight": (
        frozenset({"g", "kg", "lb", "mg", "oz", "st", "μg"}),
        frozenset({"measurement", "total", "total_increasing"}),
    ),
    "wind_direction": (frozenset({"°"}), frozenset({"measurement_angle"})),
    "wind_speed": (
        frozenset({"Beaufort", "ft/s", "in/s", "km/h", "kn", "m/min", "m/s", "mm/s", "mph"}),
        frozenset({"measurement"}),
    ),
}
# Classes whose value is not a number: they take no unit and no state class.
BINARY_CLASSES = frozenset(
    {
        "battery", "battery_charging", "carbon_monoxide", "cold", "connectivity", "door",
        "garage_door", "gas", "glass_break", "heat", "light", "lock", "moisture", "motion",
        "moving", "occupancy", "opening", "plug", "power", "presence", "problem", "running",
        "safety", "smoke", "sound", "tamper", "update", "vibration", "window",
    }
)  # fmt: skip
TEXT_CLASSES = {
    "date": ("timestamp", "string"),
    "timestamp": ("timestamp",),
    "uptime": ("timestamp",),
    "enum": ("enum",),
}
STATE_CLASSES = frozenset({"measurement", "measurement_angle", "total", "total_increasing", "none"})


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


NUMERIC_TYPES = frozenset({FieldType.NUMBER, FieldType.INTEGER})


class Expression:  # noqa: PLW1641 - compared by text only
    """A small, safe condition on a result, such as ``disk.errors > 0 or not disk.passed``.

    Grammar (no function, no arithmetic)::

        or   := and ("or" and)*
        and  := not ("and" not)*
        not  := "not" not | cmp
        cmp  := atom (("==" | "!=" | ">" | ">=" | "<" | "<=") atom)?
        atom := number | "string" | 'string' | true | false | null | path

    A path that is not in the result is ``null``. Ordering comparisons with
    ``null`` or between a number and a non-number are false.
    """

    __slots__ = ("text", "tree")

    def __init__(self, text: str) -> None:
        """Parse an expression; raise ValueError when it is not valid."""
        self.text = text.strip()
        tokens = _tokenize(self.text)
        tree, position = _parse_or(tokens, 0)
        if position != len(tokens):
            raise ValueError(f"unexpected '{tokens[position][1]}'")
        self.tree = tree

    def __eq__(self, other: object) -> bool:
        """Compare by text."""
        return isinstance(other, Expression) and other.text == self.text

    def __repr__(self) -> str:
        """Return the text."""
        return f"Expression({self.text!r})"

    def paths(self) -> list[tuple[str | int, ...]]:
        """Return the paths read by the expression."""
        found: list[tuple[str | int, ...]] = []

        def walk(node: tuple) -> None:
            if node[0] == "path":
                found.append(node[1])
            elif node[0] != "value":
                for child in node[1:]:
                    if isinstance(child, tuple):
                        walk(child)

        walk(self.tree)
        return found

    def evaluate(self, result: dict[str, Any] | None) -> bool:
        """Return the truth of the expression on a result."""
        return _truthy(_evaluate(self.tree, result))


TOKEN = re.compile(
    r"\s*(?:(?P<number>-?\d+(?:\.\d+)?)(?![\w.\[])"
    r"|(?P<string>\"[^\"]*\"|'[^']*')"
    r"|(?P<op>==|!=|>=|<=|>|<)"
    r"|(?P<path>[A-Za-z_][\w-]*(?:\[\d+\])*(?:\.[\w-]+(?:\[\d+\])*)*))"
)
WORDS = {"and", "or", "not", "true", "false", "null"}


def _tokenize(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    position = 0
    text = text.rstrip()
    while position < len(text):
        match = TOKEN.match(text, position)
        if not match or match.end() == position:
            raise ValueError(f"cannot read '{text[position:].strip()}'")
        kind = match.lastgroup or ""
        value = match[kind]
        if kind == "path" and value in WORDS:
            kind = value
        tokens.append((kind, value))
        position = match.end()
    if not tokens:
        raise ValueError("empty expression")
    return tokens


def _parse_or(tokens: list[tuple[str, str]], position: int) -> tuple[tuple, int]:
    left, position = _parse_and(tokens, position)
    while position < len(tokens) and tokens[position][0] == "or":
        right, position = _parse_and(tokens, position + 1)
        left = ("or", left, right)
    return left, position


def _parse_and(tokens: list[tuple[str, str]], position: int) -> tuple[tuple, int]:
    left, position = _parse_not(tokens, position)
    while position < len(tokens) and tokens[position][0] == "and":
        right, position = _parse_not(tokens, position + 1)
        left = ("and", left, right)
    return left, position


def _parse_not(tokens: list[tuple[str, str]], position: int) -> tuple[tuple, int]:
    if position < len(tokens) and tokens[position][0] == "not":
        operand, position = _parse_not(tokens, position + 1)
        return ("not", operand), position
    left, position = _parse_atom(tokens, position)
    if position < len(tokens) and tokens[position][0] == "op":
        operator = tokens[position][1]
        right, position = _parse_atom(tokens, position + 1)
        return ("cmp", operator, left, right), position
    return left, position


def _parse_atom(tokens: list[tuple[str, str]], position: int) -> tuple[tuple, int]:
    if position >= len(tokens):
        raise ValueError("incomplete expression")
    kind, value = tokens[position]
    match kind:
        case "number":
            number = float(value)
            return ("value", int(number) if number.is_integer() and "." not in value else number), (
                position + 1
            )
        case "string":
            return ("value", value[1:-1]), position + 1
        case "true" | "false":
            return ("value", kind == "true"), position + 1
        case "null":
            return ("value", None), position + 1
        case "path":
            path = parse_path(value)
            if path is None:
                raise ValueError(f"invalid path '{value}'")
            return ("path", path), position + 1
    raise ValueError(f"unexpected '{value}'")


def _evaluate(node: tuple, result: dict[str, Any] | None) -> Any:
    match node[0]:
        case "value":
            return node[1]
        case "path":
            return read_path(result, node[1])[1]
        case "not":
            return not _truthy(_evaluate(node[1], result))
        case "and":
            return _truthy(_evaluate(node[1], result)) and _truthy(_evaluate(node[2], result))
        case "or":
            return _truthy(_evaluate(node[1], result)) or _truthy(_evaluate(node[2], result))
    return _compare(node[1], _evaluate(node[2], result), _evaluate(node[3], result))


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in TRUE_TEXTS
    return bool(value)


def _comparable(left: Any, right: Any) -> tuple[Any, Any] | None:
    """Return both values in a comparable form, or None when they cannot be ordered."""
    if left is None or right is None:
        return None
    if isinstance(left, bool) or isinstance(right, bool):
        return _truthy(left), _truthy(right)
    numbers = [_as_number(left), _as_number(right)]
    if numbers[0] is not None and numbers[1] is not None:
        return numbers[0], numbers[1]
    if isinstance(left, str) and isinstance(right, str):
        return left, right
    return None


def _as_number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _compare(operator: str, left: Any, right: Any) -> bool:
    pair = _comparable(left, right)
    if operator in ("==", "!="):
        equal = (left is None and right is None) if pair is None else pair[0] == pair[1]
        if pair is None and left is not None and right is not None:
            equal = left == right
        return equal if operator == "==" else not equal
    if pair is None:
        return False
    a, b = pair
    try:
        match operator:
            case ">":
                return a > b
            case ">=":
                return a >= b
            case "<":
                return a < b
            case _:
                return a <= b
    except TypeError:
        return False


TRUE_TEXTS = frozenset({"true", "on", "yes", "1"})
FALSE_TEXTS = frozenset({"false", "off", "no", "0", ""})


def parse_path(text: str) -> tuple[str | int, ...] | None:
    """Parse ``disks.nvme0.temp`` or ``items[0].name``; return None when invalid."""
    text = text.strip()
    parts: list[str | int] = []
    position = 0
    while position < len(text):
        match = PATH_PART.match(text, position)
        if not match or (match["key"] is not None and position and text[position] != "."):
            return None
        if match["key"] is not None and not position and text[0] == ".":
            return None
        parts.append(match["key"] if match["key"] is not None else int(match["index"]))
        position = match.end()
    return tuple(parts) if parts and isinstance(parts[0], str) else None


def read_path(data: Any, path: tuple[str | int, ...]) -> tuple[bool, Any]:
    """Return (found, value) at a path; a missing key or a null value is not found."""
    value = data
    for part in path:
        if isinstance(part, int):
            if not isinstance(value, list) or part >= len(value):
                return False, None
        elif not isinstance(value, dict) or part not in value:
            return False, None
        value = value[part]
    return value is not None, value


def limit_attribute(value: Any) -> Any:
    """Return a value small enough for an attribute (long ones become truncated text)."""
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    if len(text) <= MAX_ATTRIBUTE_LENGTH:
        return value
    return text[: MAX_ATTRIBUTE_LENGTH - 1] + "…"


def to_boolean(value: Any) -> bool:
    """Return a boolean from true/false, 1/0, "on"/"off", "yes"/"no"; raise ValueError."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in TRUE_TEXTS:
            return True
        if text in FALSE_TEXTS:
            return False
    raise ValueError(f"not a boolean: {str(value)[:40]}")


# Time zone of times given without one (Home Assistant's, set by the integration;
# the system's when the validator runs on its own).
_timezone: tzinfo | None = None
# A number above this is a time in milliseconds, not seconds.
MILLISECONDS_ABOVE = 10**11
UNIX_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")


def set_default_timezone(zone: tzinfo | None) -> None:
    """Set the time zone of times given without one."""
    global _timezone  # noqa: PLW0603 - one setting for the whole process, like HA's own
    _timezone = zone


def _default_timezone() -> tzinfo:
    return _timezone or datetime.now().astimezone().tzinfo or UTC


def is_empty_timestamp(value: Any) -> bool:
    """Return True for the values that mean "no time": 0, null, an empty text."""
    if value is None or isinstance(value, bool):
        return value is None
    if isinstance(value, (int, float)):
        return value == 0
    return isinstance(value, str) and value.strip() in ("", "0")


def to_datetime(value: Any) -> datetime | None:
    """Read a time: ISO 8601 text, or Unix seconds (milliseconds above 10^11).

    A time without time zone (or a date alone: midnight) is in the default time
    zone. 0, null and an empty text give None. Raise ValueError otherwise.
    """
    if is_empty_timestamp(value):
        return None
    if isinstance(value, bool):
        raise ValueError(f"not a time: {value}")
    if isinstance(value, str) and UNIX_NUMBER.match(value.strip()):
        value = float(value.strip())
    if isinstance(value, (int, float)):
        seconds = value / 1000 if abs(value) > MILLISECONDS_ABOVE else value
        try:
            return datetime.fromtimestamp(seconds, UTC)
        except (OSError, OverflowError, ValueError) as err:
            raise ValueError(f"time out of range: {value}") from err
    parsed = datetime.fromisoformat(str(value).strip())
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_default_timezone())
    return parsed


def convert_value(spec: ResultField, value: Any) -> Any:  # noqa: PLR0912
    """Return the value of a field as shown, from the raw value; raise ValueError."""
    if value is None:
        return None
    if spec.binary:
        return to_boolean(value)
    try:
        match spec.type:
            case FieldType.NUMBER | FieldType.INTEGER:
                if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                    raise ValueError(f"not a number: {str(value)[:40]}")
                number = float(value) * (spec.scale if spec.scale is not None else 1)
                if spec.type is FieldType.INTEGER and spec.scale is None:
                    return int(number)
                return number
            case FieldType.LIST:
                if not isinstance(value, list):
                    raise ValueError("not a list")
                return len(value)
            case FieldType.BOOLEAN:
                return str(to_boolean(value)).lower()
            case FieldType.ENUM:
                text = str(value)
                if text not in spec.options:
                    raise ValueError(f"not one of the options: {text[:40]}")
                return text
            case FieldType.TIMESTAMP:
                if spec.device_class == "date" and isinstance(value, str):
                    if is_empty_timestamp(value):
                        return None
                    if not UNIX_NUMBER.match(value.strip()):
                        return date.fromisoformat(value.strip()[:10])
                parsed = to_datetime(value)
                if parsed is None or spec.device_class != "date":
                    return parsed
                return parsed.astimezone(_default_timezone()).date()
    except (TypeError, OverflowError) as err:
        raise ValueError(str(err)) from err
    if spec.device_class == "date":
        return date.fromisoformat(str(value)[:10])
    return str(value)[:255]


class Overlap(StrEnum):
    """What the scheduled times that fall during a run mean."""

    ALLOW = "allow"  # Nothing: the run is going on, within its maximum duration.
    LATE = "late"  # They are missed: the script is late (behaviour of 0.3).


class EntityNames(StrEnum):
    """How the entities of the result fields are named."""

    FULL = "full"  # Script title, then the field name.
    SHORT = "short"  # The field name only.


class Missing(StrEnum):
    """What a field shows when a report does not have its value."""

    KEEP = "keep"  # The last value received.
    UNKNOWN = "unknown"
    DEFAULT = "default"  # The ``default`` of the field.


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
            ErrorCode.INVALID_RESULT_FIELDS: (
                "expected name(type[: options][, unit][; option: value]), ..."
            ),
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
    path: tuple[str | int, ...] = ()  # Where the value is in the result; () means ``name``.
    missing: Missing = Missing.KEEP
    default: str | None = None
    device_class: str | None = None
    state_class: str | None = None  # None: the default of the type; "none": no state class.
    precision: int | None = None
    icon: str | None = None
    scale: float | None = None
    attrs: tuple[tuple[str, tuple[str | int, ...]], ...] = ()  # (attribute name, path)
    object_id: str | None = None
    binary: bool = False  # From ``result.binary``: a binary sensor.
    when: Expression | None = None  # Binary sensor: on when true.
    only_if: Expression | None = None  # Updated only by the reports where it is true.
    source: str | None = None  # "received_at": the time the report was received.
    on: str = "both"  # Reports that update it: "run" (end of a run), "data", "both".
    names: dict[str, str] = field(default_factory=dict)  # Shown name; "" is the default language.

    def display_name(self, language: str | None) -> str | None:
        """Return the name given in the header, in a language or the default one."""
        if language and language in self.names:
            return self.names[language]
        return self.names.get("")

    @property
    def where(self) -> tuple[str | int, ...]:
        """Return the path of the value in the result."""
        return self.path or (self.name,)

    def read(self, result: dict[str, Any] | None) -> tuple[bool, Any]:
        """Return (found, value) of the field in a result; a null value is not found."""
        return read_path(result, self.where)

    def convert(self, value: Any) -> Any:
        """Return the value to show for a raw value; raise ValueError when it does not fit."""
        return convert_value(self, value)

    def attributes(self, result: dict[str, Any] | None) -> dict[str, Any]:
        """Return the attributes read from a result."""
        found: dict[str, Any] = {}
        for name, path in self.attrs:
            present, value = read_path(result, path)
            if present:
                found[name] = limit_attribute(value)
        return found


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
    binary_fields: tuple[ResultField, ...] = ()
    severity: Severity = Severity.WARNING
    tags: tuple[str, ...] = ()
    owner: str | None = None
    docs: str | None = None
    overlap: Overlap = Overlap.ALLOW
    entity_names: EntityNames = EntityNames.FULL

    def text(self, which: str, language: str | None) -> str | None:
        """Return title, description or expected in a language, or the default one."""
        values: dict[str, str] = getattr(self, which)
        if language and language in values:
            return values[language]
        return values.get("")

    @property
    def all_fields(self) -> tuple[ResultField, ...]:
        """Return the fields of ``result.fields`` then those of ``result.binary``."""
        return self.result_fields + self.binary_fields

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


@dataclass(frozen=True, slots=True)
class FieldUpdate:
    """What a report does to a field: nothing (``keep``), or a new value."""

    keep: bool
    raw: Any = None  # The value as received (before conversion and scale).
    value: Any = None  # The value as shown; None when unknown.
    attrs: dict[str, Any] = field(default_factory=dict)
    error: str | None = None  # Why the raw value could not be converted.


KEEP = FieldUpdate(keep=True)


def evaluate_field(
    spec: ResultField, result: dict[str, Any] | None, received_at: datetime, event: str = "run"
) -> FieldUpdate:
    """Return what a report (``event`` "run" or "data") does to a field."""
    if spec.on not in ("both", event):
        return KEEP
    if spec.only_if is not None and not spec.only_if.evaluate(result):
        return KEEP
    if spec.source == "received_at":
        raw: Any = received_at.isoformat()
        found = True
    elif spec.when is not None:
        found = any(read_path(result, path)[0] for path in spec.when.paths())
        raw = spec.when.evaluate(result) if found else None
    else:
        found, raw = spec.read(result)
        if found and spec.type is FieldType.TIMESTAMP and is_empty_timestamp(raw):
            found = False  # 0 or "": no time, like a missing value.
    if not found:
        if spec.missing is Missing.KEEP:
            return KEEP
        raw = spec.default if spec.missing is Missing.DEFAULT else None
    attrs = spec.attributes(result)
    try:
        value = spec.convert(raw)
    except ValueError as err:
        return FieldUpdate(keep=False, raw=raw, attrs=attrs, error=str(err))
    return FieldUpdate(keep=False, raw=raw, value=value, attrs=attrs)


class FieldSpecError(ValueError):
    """Why a field of ``result.fields`` or ``result.binary`` is refused."""


COMMON_OPTIONS = frozenset(
    {"path", "from", "missing", "default", "icon", "attrs", "object_id", "only_if", "on", "name"}
)
SENSOR_OPTIONS = COMMON_OPTIONS | {"class", "state", "precision", "scale"}
BINARY_OPTIONS = COMMON_OPTIONS | {"when"}
RESERVED_ATTRIBUTES = frozenset({"received_at", "items", "error"})
ATTRIBUTE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def _path_option(name: str, text: str) -> tuple[str | int, ...]:
    path = parse_path(text)
    if path is None:
        raise FieldSpecError(f"{name}: invalid path '{text}'")
    return path


def _expression_option(name: str, key: str, text: str) -> Expression:
    try:
        return Expression(text)
    except ValueError as err:
        raise FieldSpecError(f"{name}: invalid {key} expression: {err}") from err


def _attrs_option(name: str, text: str) -> tuple[tuple[str, tuple[str | int, ...]], ...]:
    attrs: list[tuple[str, tuple[str | int, ...]]] = []
    for item in text.split(","):
        label, sep, where = item.strip().partition("=")
        if not sep:
            label, where = "", label
        path = _path_option(name, where.strip())
        label = label.strip() or str(next(p for p in reversed(path) if isinstance(p, str)))
        if not ATTRIBUTE_NAME.match(label) or label in RESERVED_ATTRIBUTES:
            raise FieldSpecError(f"{name}: invalid attribute name '{label}'")
        if label in (a for a, _ in attrs):
            raise FieldSpecError(f"{name}: attribute '{label}' given twice")
        attrs.append((label, path))
    return tuple(attrs)


def _base_spec(name: str, base: str) -> tuple[FieldType, str | None, tuple[str, ...], dict]:
    """Parse ``type[: options][, unit]``."""
    spec = [part.strip() for part in base.split(",")]
    if not spec[0] or len(spec) > 2:
        raise FieldSpecError(f"{name}: expected (type[: options][, unit])")
    type_text, _, options_text = spec[0].partition(":")
    try:
        field_type = FieldType(type_text.strip().lower())
    except ValueError as err:
        raise FieldSpecError(f"{name}: unknown type '{type_text.strip()}'") from err
    unit = spec[1] if len(spec) == 2 and spec[1] else None
    options: list[str] = []
    outcomes: dict[str, Outcome] = {}
    if field_type is FieldType.ENUM:
        for option in options_text.split("|"):
            value, _, meaning = option.strip().partition("=")
            value = value.strip()
            if not value or value in options:
                raise FieldSpecError(f"{name}: empty or repeated enum value")
            options.append(value)
            if name == "status":
                try:
                    outcomes[value] = Outcome((meaning or value).strip().lower())
                except ValueError as err:
                    raise FieldSpecError(f"{name}: unknown outcome '{meaning.strip()}'") from err
        if not options:
            raise FieldSpecError(f"{name}: an enum needs values")
    elif options_text.strip():
        raise FieldSpecError(f"{name}: only an enum takes values")
    return field_type, unit, tuple(options), outcomes


def _check_class(name: str, values: dict[str, Any]) -> None:
    """Check the device class, unit, state class, precision and scale of a sensor."""
    field_type: FieldType = values["type"]
    numeric = field_type in NUMERIC_TYPES
    device_class = values.get("device_class")
    unit = values.get("unit")
    state_class = values.get("state_class")
    if not numeric:
        for key, label in (
            ("state_class", "state"),
            ("precision", "precision"),
            ("scale", "scale"),
        ):
            if values.get(key) is not None:
                raise FieldSpecError(f"{name}: '{label}' needs a number or integer field")
    if device_class is None:
        return
    if device_class not in DEVICE_CLASSES:
        raise FieldSpecError(f"{name}: unknown class '{device_class}'")
    if device_class in TEXT_CLASSES:
        if field_type.value not in TEXT_CLASSES[device_class]:
            allowed = " or ".join(TEXT_CLASSES[device_class])
            raise FieldSpecError(f"{name}: class '{device_class}' needs a {allowed} field")
        if unit is not None:
            raise FieldSpecError(f"{name}: class '{device_class}' takes no unit")
        return
    if not numeric:
        raise FieldSpecError(f"{name}: class '{device_class}' needs a number or integer field")
    units, state_classes = DEVICE_CLASSES[device_class]
    if units is not None and unit not in units:
        shown = ", ".join(sorted(u for u in units if u is not None))
        raise FieldSpecError(
            f"{name}: unit '{unit or ''}' is not valid for class '{device_class}' ({shown})"
        )
    if state_class not in (None, "none") and state_classes and state_class not in state_classes:
        shown = ", ".join(sorted(state_classes))
        raise FieldSpecError(
            f"{name}: state '{state_class}' is not valid for class '{device_class}' ({shown})"
        )


def parse_field(item: str, binary: bool = False) -> ResultField:  # noqa: PLR0912, PLR0915
    """Parse one field: ``name(type[: options][, unit][; option: value]...)``.

    For ``result.binary`` the part before the first ``;`` is the device class
    (or nothing). Raise :class:`FieldSpecError` with the reason when invalid.
    """
    match = FIELD_SPEC.match(item.strip())
    if not match:
        raise FieldSpecError(f"expected name(...): '{item.strip()}'")
    name = match["name"]
    base, *rest = match["spec"].split(";")
    values: dict[str, Any] = {"name": name}
    if binary:
        values["type"] = FieldType.BOOLEAN
        values["binary"] = True
        device_class = base.strip().lower() or None
        if device_class is not None and device_class not in BINARY_CLASSES:
            raise FieldSpecError(f"{name}: unknown binary class '{device_class}'")
        values["device_class"] = device_class
    else:
        values["type"], values["unit"], values["options"], values["outcomes"] = _base_spec(
            name, base
        )
    allowed = BINARY_OPTIONS if binary else SENSOR_OPTIONS
    seen: set[str] = set()
    for part in rest:
        key, sep, text = part.partition(":")
        key, text = key.strip().lower(), text.strip()
        if not key and not text:
            continue
        base_key, _, language = key.partition(".")
        translated = base_key == "name" and LANGUAGE.match(language) is not None
        if not sep or (key not in allowed and not translated):
            raise FieldSpecError(f"{name}: unknown option '{key or part.strip()}'")
        if key in seen:
            raise FieldSpecError(f"{name}: option '{key}' given twice")
        seen.add(key)
        if not text:
            raise FieldSpecError(f"{name}: option '{key}' needs a value")
        match key:
            case "path":
                values["path"] = _path_option(name, text)
            case "from":
                if text.lower() != "received_at":
                    raise FieldSpecError(f"{name}: 'from' only takes received_at")
                values["source"] = "received_at"
            case "missing":
                try:
                    values["missing"] = Missing(text.lower())
                except ValueError as err:
                    raise FieldSpecError(
                        f"{name}: missing must be keep, unknown or default"
                    ) from err
            case "name":
                values.setdefault("names", {})[""] = text
            case _ if translated:
                values.setdefault("names", {})[language] = text
            case "default":
                values["default"] = text
            case "icon":
                if not ICON.match(text):
                    raise FieldSpecError(f"{name}: invalid icon '{text}' (mdi:name)")
                values["icon"] = text
            case "attrs":
                values["attrs"] = _attrs_option(name, text)
            case "object_id":
                if not OBJECT_ID.match(text):
                    raise FieldSpecError(f"{name}: object_id must be lowercase, digits and _")
                values["object_id"] = text
            case "only_if" | "when":
                values[key] = _expression_option(name, key, text)
            case "on":
                if text.lower() not in ("run", "data", "both"):
                    raise FieldSpecError(f"{name}: 'on' must be run, data or both")
                values["on"] = text.lower()
            case "class":
                values["device_class"] = text.lower()
            case "state":
                if text.lower() not in STATE_CLASSES:
                    raise FieldSpecError(f"{name}: unknown state '{text}'")
                values["state_class"] = text.lower()
            case "precision":
                if not text.isdigit() or int(text) > 10:
                    raise FieldSpecError(f"{name}: precision must be 0 to 10")
                values["precision"] = int(text)
            case "scale":
                try:
                    values["scale"] = float(text)
                except ValueError as err:
                    raise FieldSpecError(f"{name}: scale must be a number") from err

    sources = [key for key in ("path", "source", "when") if key in values]
    if len(sources) > 1:
        raise FieldSpecError(f"{name}: give only one of path, from and when")
    if "default" in values:
        if values.setdefault("missing", Missing.DEFAULT) is not Missing.DEFAULT:
            raise FieldSpecError(f"{name}: 'default' goes with missing: default")
    elif values.get("missing") is Missing.DEFAULT:
        raise FieldSpecError(f"{name}: missing: default needs a 'default' value")
    if values.get("source") and values["type"] is not FieldType.TIMESTAMP:
        raise FieldSpecError(f"{name}: from: received_at needs a timestamp field")
    if not binary:
        _check_class(name, values)
    spec = ResultField(**values)
    if spec.default is not None:
        try:
            spec.convert(spec.default)
        except ValueError as err:
            raise FieldSpecError(f"{name}: invalid default: {err}") from err
    return spec


def parse_fields(text: str, binary: bool = False) -> tuple[ResultField, ...]:
    """Parse a ``result.fields`` or ``result.binary`` line; raise FieldSpecError."""
    items = _split_top_level(text)
    if not items:
        raise FieldSpecError("no field")
    return tuple(parse_field(item, binary) for item in items)


def parse_result_fields(text: str) -> tuple[ResultField, ...] | None:
    """Parse ``status(enum: ok|partial|failure|no_disk=skipped), duration_s(number, s)``."""
    try:
        fields = parse_fields(text)
    except FieldSpecError:
        return None
    names = [spec.name for spec in fields]
    return fields if len(set(names)) == len(names) else None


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
    repeated: dict[str, list[tuple[str, int]]] = {}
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
            repeated.setdefault(key, []).append((value, number))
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
    cron_values = repeated.get("cron", [])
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
    result_fields: list[ResultField] = []
    names: set[str] = set()
    object_ids: set[str] = set()
    for key in ("result.fields", "result.binary"):
        for value, number in repeated.get(key, []):
            try:
                parsed = parse_fields(value, binary=key == "result.binary")
            except FieldSpecError as err:
                result.errors.append(
                    HeaderError(ErrorCode.INVALID_RESULT_FIELDS, number, key, str(err))
                )
                continue
            for spec in parsed:
                problem = None
                if spec.name in names:
                    problem = f"{spec.name}: name given twice"
                elif spec.object_id and spec.object_id in object_ids:
                    problem = f"{spec.name}: object_id '{spec.object_id}' given twice"
                if problem:
                    result.errors.append(
                        HeaderError(ErrorCode.INVALID_RESULT_FIELDS, number, key, problem)
                    )
                    continue
                names.add(spec.name)
                if spec.object_id:
                    object_ids.add(spec.object_id)
                result_fields.append(spec)
    if (repeated.get("result.fields") or repeated.get("result.binary")) and (
        result_kind is not ResultKind.JSON
    ):
        error(ErrorCode.INVALID_VALUE, "result")

    severity = Severity.WARNING
    if "severity" in raw:
        try:
            severity = Severity(raw["severity"][0].lower())
        except ValueError:
            error(ErrorCode.INVALID_VALUE, "severity")
    if "docs" in raw and not URL.match(raw["docs"][0]):
        error(ErrorCode.INVALID_VALUE, "docs")
    for key, kind in (("overlap", Overlap), ("entity_names", EntityNames)):
        if key in raw:
            try:
                values[key] = kind(raw[key][0].strip().lower())
            except ValueError:
                error(ErrorCode.INVALID_VALUE, key)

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
        result_fields=tuple(f for f in result_fields if not f.binary),
        binary_fields=tuple(f for f in result_fields if f.binary),
        severity=severity,
        tags=tuple(tag.strip() for tag in raw.get("tags", ("",))[0].split(",") if tag.strip()),
        owner=raw.get("owner", (None,))[0] or None,
        docs=raw.get("docs", (None,))[0] or None,
        overlap=values.get("overlap", Overlap.ALLOW),  # type: ignore[arg-type]
        entity_names=values.get("entity_names", EntityNames.FULL),  # type: ignore[arg-type]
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


def _load_sample(name: str) -> dict[str, Any]:
    source = sys.stdin.read() if name == "-" else Path(name).read_text(encoding="utf-8")
    data = json.loads(source)
    if not isinstance(data, dict):
        return {"value": data}
    # Like the webhook: the report is "result", or the whole body.
    result = data.get("result")
    return result if isinstance(result, dict) else data


def _show_sample(header: Header, sample: dict[str, Any], event: str) -> list[str]:
    """Return one line per field: the value it takes from the sample report."""
    lines = []
    now = datetime.now(UTC)
    for spec in header.all_fields:
        update = evaluate_field(spec, sample, now, event)
        kind = "binary" if spec.binary else spec.type.value
        if update.keep:
            shown = "(not updated: kept from the previous report)"
        elif update.error:
            shown = f"unknown: {update.error}"
        elif update.value is None:
            shown = "unknown"
        else:
            value = update.value
            if isinstance(value, bool):
                value = "on" if value else "off"
            elif isinstance(value, float):
                value = (
                    f"{value:.{spec.precision}f}" if spec.precision is not None else f"{value:g}"
                )
            shown = f"{value}{' ' + spec.unit if spec.unit else ''}"
        lines.append(f"  {spec.name} ({kind}) = {shown}")
        lines.extend(
            f"    {name}: {json.dumps(value)[:80]}" for name, value in update.attrs.items()
        )
    return lines


def entity_label(header: Header, spec: ResultField, language: str | None) -> str:
    """Return the name of the entity of a field, as Home Assistant shows it (without device)."""
    label = spec.display_name(language) or spec.name.replace("_", " ")
    if header.entity_names is EntityNames.SHORT:
        return label
    title = header.text("title", language) or header.id
    return f"{title} {label}"


def duplicate_names(header: Header) -> list[tuple[str, str, str]]:
    """Return (language, name, fields) for the entities of a header that share a name."""
    languages = sorted({""} | {lang for spec in header.all_fields for lang in spec.names})
    problems = []
    for language in languages:
        seen: dict[str, list[str]] = {}
        for spec in header.all_fields:
            key = entity_label(header, spec, language or None).casefold()
            seen.setdefault(key, []).append(spec.name)
        problems.extend(
            (
                language,
                entity_label(header, header_field(header, names[0]), language or None),
                ", ".join(names),
            )
            for names in seen.values()
            if len(names) > 1
        )
    return problems


def header_field(header: Header, name: str) -> ResultField:
    """Return the field of a header by name."""
    return next(spec for spec in header.all_fields if spec.name == name)


def _check(args: argparse.Namespace) -> int:  # noqa: PLR0912, PLR0915
    sample = None
    if args.sample:
        try:
            sample = _load_sample(args.sample)
        except (OSError, ValueError) as err:
            print(f"{args.sample}: cannot read the sample report: {err}")
            return 1
    crontab: list[CronLine] | None = None
    if args.crontab:
        source = sys.stdin.read() if args.crontab == "-" else Path(args.crontab).read_text()
        crontab = parse_crontab(source, args.crontab_user)
    failed = False
    ids: dict[str, str] = {}
    object_ids: dict[str, str] = {}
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
        for spec in header.all_fields:
            if spec.object_id is None:
                continue
            key = f"{'binary_sensor' if spec.binary else 'sensor'}.{spec.object_id}"
            if key in object_ids:
                print(
                    f"{name}:{header.line}: error: object_id {key} is also used by "
                    f"{object_ids[key]}"
                )
                failed = True
            object_ids[key] = f"{name} ({spec.name})"
        for language, label, names in duplicate_names(header):
            where = f" ({language})" if language else ""
            print(
                f"{name}:{header.line}: warning: fields {names} have the same name{where}: {label}"
            )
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
        if sample is not None:
            for line in _show_sample(header, sample, args.event):
                print(line)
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
    check.add_argument(
        "--sample",
        help="JSON report to read the result fields from ('-' for stdin): shows their values",
    )
    check.add_argument(
        "--event",
        choices=("run", "data"),
        default="run",
        help="the sample is the report of a run (default) or a data report",
    )
    args = parser.parse_args(argv)
    return _check(args)


if __name__ == "__main__":
    sys.exit(main())
