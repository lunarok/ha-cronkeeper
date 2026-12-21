"""Active probes: their settings, validation and state. Pure Python (no Home Assistant).

A probe is checked by Home Assistant itself at an interval (see ``checks.py``).
Probes come from "probe" config subentries or from a ``cronkeeper.yaml`` file at
the root of a folder of scripts; both use the same keys (see :func:`parse_probe`).
After ``failures`` failed checks in a row a probe is down; after ``successes``
good checks in a row it is up again.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, time, timedelta
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from .header import ID, LANGUAGE, URL, Severity
from .history import History

DEFAULT_INTERVAL = 300
MIN_INTERVAL = 30
MAX_INTERVAL = 86400
DEFAULT_TIMEOUT = 10
MAX_TIMEOUT = 120
DEFAULT_FAILURES = 2
DEFAULT_SUCCESSES = 1
MAX_COUNT = 20
DEFAULT_DAYS = 14
DEFAULT_PING_COUNT = 3
DEFAULT_EXPECTED_STATUS = "200-399"
MAX_HEADERS = 20

HOST = re.compile(r"^[A-Za-z0-9._:\-\[\]]+$")
STATUS_RANGE = re.compile(r"^\s*(\d{3})(?:\s*-\s*(\d{3}))?\s*$")
WINDOW = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")
HEADER_LINE = re.compile(r"^\s*([A-Za-z0-9!#$%&'*+.^_`|~-]+)\s*:\s*(.*?)\s*$")


class ProbeType(StrEnum):
    """What a probe checks."""

    HTTP = "http"
    TLS = "tls"
    TCP = "tcp"
    ICMP = "icmp"
    DNS = "dns"


class HttpMethod(StrEnum):
    """HTTP methods a probe may use."""

    GET = "GET"
    HEAD = "HEAD"


class RecordType(StrEnum):
    """DNS record types a probe may query."""

    A = "A"
    AAAA = "AAAA"
    CNAME = "CNAME"
    MX = "MX"
    NS = "NS"
    TXT = "TXT"


class ProbeStatus(StrEnum):
    """Status of a probe, as shown by its status sensor."""

    OK = "ok"
    DOWN = "down"
    PAUSED = "paused"
    UNKNOWN = "unknown"


class CheckError(StrEnum):
    """Why a check failed (also the ``reason`` of a down probe)."""

    TIMEOUT = "timeout"
    CONNECTION = "connection"
    NAME_NOT_RESOLVED = "name_not_resolved"
    HTTP_STATUS = "http_status"
    KEYWORD_MISSING = "keyword_missing"
    KEYWORD_FOUND = "keyword_found"
    JSON_MISMATCH = "json_mismatch"
    TOO_SLOW = "too_slow"
    TLS_ERROR = "tls_error"
    CERT_EXPIRED = "cert_expired"
    CERT_EXPIRING = "cert_expiring"
    CERT_NAME = "cert_name"
    NO_REPLY = "no_reply"
    NOT_PERMITTED = "not_permitted"
    UNEXPECTED_ANSWER = "unexpected_answer"
    UNKNOWN = "unknown"


class ProbeReason(StrEnum):
    """Why a probe has its status, besides the check errors."""

    NEVER_CHECKED = "never_checked"
    CHECK_OK = "check_ok"
    PAUSED = "paused"


class InvalidProbe(ValueError):
    """A probe definition is not valid: which key and why."""

    def __init__(self, key: str, value: Any = None) -> None:
        """Keep the key and the value at fault."""
        super().__init__(f"{key}: {value!r}")
        self.key = key
        self.value = "" if value is None else str(value)[:200]


@dataclass(frozen=True, slots=True)
class Probe:
    """A valid probe definition."""

    id: str
    type: ProbeType
    target: str  # URL (http), host name or address (others), name (dns).
    title: dict[str, str] = field(default_factory=dict)  # "" is the default language.
    port: int | None = None
    interval: int = DEFAULT_INTERVAL  # Seconds.
    timeout: int = DEFAULT_TIMEOUT  # Seconds.
    failures: int = DEFAULT_FAILURES
    successes: int = DEFAULT_SUCCESSES
    severity: Severity = Severity.WARNING
    group: str | None = None
    tags: tuple[str, ...] = ()
    docs: str | None = None
    maintenance: tuple[time, time] | None = None
    # HTTP
    method: HttpMethod = HttpMethod.GET
    expected_status: tuple[tuple[int, int], ...] = ((200, 399),)
    keyword: str | None = None
    keyword_absent: str | None = None
    json_path: str | None = None
    json_value: str | None = None
    follow_redirects: bool = True
    verify_ssl: bool = True
    max_response_time: int | None = None  # Milliseconds.
    headers: tuple[tuple[str, str], ...] = ()
    # TLS
    days: int = DEFAULT_DAYS
    # ICMP
    count: int = DEFAULT_PING_COUNT
    # DNS
    record_type: RecordType = RecordType.A
    expected: str | None = None
    nameserver: str | None = None

    def text(self, language: str | None) -> str:
        """Return the title in a language, or the default one, or the id."""
        if language and language in self.title:
            return self.title[language]
        return self.title.get("") or self.id

    @property
    def host(self) -> str:
        """Return the host name the probe talks to."""
        if self.type is ProbeType.HTTP:
            return urlsplit(self.target).hostname or self.target
        return self.target

    @property
    def device(self) -> str:
        """Return the name of the device of the probe: its group, or its host."""
        return self.group or self.host

    def in_maintenance(self, local: datetime) -> bool:
        """Return True when ``local`` (in Home Assistant's time zone) is in the window."""
        if self.maintenance is None:
            return False
        start, end = self.maintenance
        now = local.time().replace(tzinfo=None)
        if start <= end:
            return start <= now < end
        return now >= start or now < end  # The window goes past midnight.


# --- Parsing ------------------------------------------------------------------------------------


def _int(data: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = data.get(key)
    if value in (None, ""):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError) as err:
        raise InvalidProbe(key, value) from err
    if not low <= number <= high or isinstance(value, bool):
        raise InvalidProbe(key, value)
    return number


def _bool(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "yes", "on", "1"):
        return True
    if text in ("false", "no", "off", "0"):
        return False
    raise InvalidProbe(key, value)


def _text(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _choice[E: StrEnum](data: dict[str, Any], key: str, kind: type[E], default: E) -> E:
    value = _text(data, key)
    if value is None:
        return default
    for member in kind:
        if member.value.lower() == value.lower():
            return member
    raise InvalidProbe(key, value)


def parse_status_ranges(text: str) -> tuple[tuple[int, int], ...]:
    """Parse ``200-299, 301`` into ranges; raise ValueError when invalid."""
    ranges = []
    for part in text.split(","):
        match = STATUS_RANGE.match(part)
        if not match:
            raise ValueError(part)
        low = int(match.group(1))
        high = int(match.group(2) or low)
        if not 100 <= low <= high <= 599:
            raise ValueError(part)
        ranges.append((low, high))
    if not ranges:
        raise ValueError(text)
    return tuple(ranges)


def format_status_ranges(ranges: tuple[tuple[int, int], ...]) -> str:
    """Return ranges as text, the way :func:`parse_status_ranges` reads them."""
    return ", ".join(str(low) if low == high else f"{low}-{high}" for low, high in ranges)


def parse_window(text: str) -> tuple[time, time]:
    """Parse ``02:00-03:30``; raise ValueError when invalid."""
    match = WINDOW.match(text)
    if not match:
        raise ValueError(text)
    start_h, start_m, end_h, end_m = (int(part) for part in match.groups())
    start, end = time(start_h, start_m), time(end_h, end_m)
    if start == end:
        raise ValueError(text)
    return start, end


def parse_headers(value: Any) -> tuple[tuple[str, str], ...]:
    """Read HTTP headers from a mapping or from ``Name: value`` lines."""
    if value in (None, ""):
        return ()
    if isinstance(value, dict):
        pairs = [(str(k).strip(), str(v).strip()) for k, v in value.items()]
    else:
        pairs = []
        for line in str(value).splitlines():
            if not line.strip():
                continue
            match = HEADER_LINE.match(line)
            if not match:
                raise InvalidProbe("headers", line)
            pairs.append((match.group(1), match.group(2)))
    if len(pairs) > MAX_HEADERS or any(not name or "\n" in v for name, v in pairs):
        raise InvalidProbe("headers")
    return tuple(pairs)


def format_headers(headers: tuple[tuple[str, str], ...]) -> str:
    """Return headers as ``Name: value`` lines."""
    return "\n".join(f"{name}: {value}" for name, value in headers)


def _titles(data: dict[str, Any]) -> dict[str, str]:
    titles: dict[str, str] = {}
    for key, value in data.items():
        if key == "title" or key.startswith("title."):
            language = key.partition(".")[2]
            if language and not LANGUAGE.match(language):
                raise InvalidProbe(key, value)
            if str(value or "").strip():
                titles[language] = str(value).strip()
    return titles


def _tags(value: Any) -> tuple[str, ...]:
    if value in (None, ""):
        return ()
    items = value if isinstance(value, list) else str(value).split(",")
    return tuple(dict.fromkeys(str(item).strip() for item in items if str(item).strip()))


def _target(kind: ProbeType, data: dict[str, Any]) -> str:
    target = _text(data, "target")
    if target is None:
        raise InvalidProbe("target")
    if kind is ProbeType.HTTP:
        parts = urlsplit(target)
        if parts.scheme not in ("http", "https") or not parts.hostname or " " in target:
            raise InvalidProbe("target", target)
        return target
    if not HOST.match(target):
        raise InvalidProbe("target", target)
    return target


KNOWN_KEYS = frozenset(
    {
        "id",
        "type",
        "target",
        "port",
        "interval",
        "timeout",
        "failures",
        "successes",
        "severity",
        "group",
        "tags",
        "docs",
        "maintenance",
        "method",
        "expected_status",
        "keyword",
        "keyword_absent",
        "json_path",
        "json_value",
        "follow_redirects",
        "verify_ssl",
        "max_response_time",
        "headers",
        "days",
        "count",
        "record_type",
        "expected",
        "nameserver",
    }
)


def parse_probe(data: Any) -> Probe:  # noqa: PLR0912
    """Validate a probe definition (a mapping); raise :class:`InvalidProbe`."""
    if not isinstance(data, dict):
        raise InvalidProbe("probe", data)
    data = {str(key): value for key, value in data.items()}
    for key in data:
        if key not in KNOWN_KEYS and key != "title" and not key.startswith("title."):
            raise InvalidProbe(key, data[key])
    probe_id = _text(data, "id")
    if probe_id is None or not ID.match(probe_id):
        raise InvalidProbe("id", probe_id)
    kind = _choice(data, "type", ProbeType, ProbeType.HTTP)
    if _text(data, "type") is None:
        raise InvalidProbe("type")
    target = _target(kind, data)
    port: int | None = None
    if kind is ProbeType.TCP:
        if data.get("port") in (None, ""):
            raise InvalidProbe("port")
        port = _int(data, "port", 0, 1, 65535)
    elif kind is ProbeType.TLS:
        port = _int(data, "port", 443, 1, 65535)
    docs = _text(data, "docs")
    if docs is not None and not URL.match(docs):
        raise InvalidProbe("docs", docs)
    maintenance = None
    if (window := _text(data, "maintenance")) is not None:
        try:
            maintenance = parse_window(window)
        except ValueError as err:
            raise InvalidProbe("maintenance", window) from err
    expected_status = ((200, 399),)
    if (status_text := _text(data, "expected_status")) is not None:
        try:
            expected_status = parse_status_ranges(status_text)
        except ValueError as err:
            raise InvalidProbe("expected_status", status_text) from err
    json_path, json_value = _text(data, "json_path"), _text(data, "json_value")
    if json_value is not None and json_path is None:
        raise InvalidProbe("json_path")
    max_response_time = _int(data, "max_response_time", 0, 0, 600000) or None
    nameserver = _text(data, "nameserver")
    if nameserver is not None and not HOST.match(nameserver):
        raise InvalidProbe("nameserver", nameserver)
    failures = _int(data, "failures", DEFAULT_FAILURES, 1, MAX_COUNT)
    return Probe(
        id=probe_id,
        type=kind,
        target=target,
        title=_titles(data),
        port=port,
        interval=_int(data, "interval", DEFAULT_INTERVAL, MIN_INTERVAL, MAX_INTERVAL),
        timeout=_int(data, "timeout", DEFAULT_TIMEOUT, 1, MAX_TIMEOUT),
        failures=failures,
        successes=_int(data, "successes", DEFAULT_SUCCESSES, 1, MAX_COUNT),
        severity=_choice(data, "severity", Severity, Severity.WARNING),
        group=_text(data, "group"),
        tags=_tags(data.get("tags")),
        docs=docs,
        maintenance=maintenance,
        method=_choice(data, "method", HttpMethod, HttpMethod.GET),
        expected_status=expected_status,
        keyword=_text(data, "keyword"),
        keyword_absent=_text(data, "keyword_absent"),
        json_path=json_path,
        json_value=json_value,
        follow_redirects=_bool(data, "follow_redirects", True),
        verify_ssl=_bool(data, "verify_ssl", True),
        max_response_time=max_response_time,
        headers=parse_headers(data.get("headers")),
        days=_int(data, "days", DEFAULT_DAYS, 0, 365),
        count=_int(data, "count", DEFAULT_PING_COUNT, 1, 10),
        record_type=_choice(data, "record_type", RecordType, RecordType.A),
        expected=_text(data, "expected"),
        nameserver=nameserver,
    )


def probe_to_dict(probe: Probe) -> dict[str, Any]:
    """Return a definition that :func:`parse_probe` reads back into the same probe."""
    data: dict[str, Any] = {
        "id": probe.id,
        "type": probe.type.value,
        "target": probe.target,
        "interval": probe.interval,
        "timeout": probe.timeout,
        "failures": probe.failures,
        "successes": probe.successes,
        "severity": probe.severity.value,
        "method": probe.method.value,
        "expected_status": format_status_ranges(probe.expected_status),
        "follow_redirects": probe.follow_redirects,
        "verify_ssl": probe.verify_ssl,
        "days": probe.days,
        "count": probe.count,
        "record_type": probe.record_type.value,
    }
    for language, text in probe.title.items():
        data[f"title.{language}" if language else "title"] = text
    optional = {
        "port": probe.port,
        "group": probe.group,
        "tags": list(probe.tags) or None,
        "docs": probe.docs,
        "keyword": probe.keyword,
        "keyword_absent": probe.keyword_absent,
        "json_path": probe.json_path,
        "json_value": probe.json_value,
        "max_response_time": probe.max_response_time,
        "headers": dict(probe.headers) or None,
        "expected": probe.expected,
        "nameserver": probe.nameserver,
    }
    if probe.maintenance is not None:
        start, end = probe.maintenance
        optional["maintenance"] = f"{start:%H:%M}-{end:%H:%M}"
    data.update({key: value for key, value in optional.items() if value is not None})
    return data


# --- Results and state --------------------------------------------------------------------------


@dataclass(slots=True)
class CheckResult:
    """The outcome of one check."""

    error: CheckError | None = None
    detail: str | None = None  # What was found, for the user (status code, answer…).
    response_time: float | None = None  # Milliseconds.
    days_left: float | None = None  # TLS only.
    packet_loss: float | None = None  # ICMP only, percent.

    @property
    def ok(self) -> bool:
        """Return True when the check succeeded."""
        return self.error is None


@dataclass(slots=True)
class ProbeState:
    """What is known of a probe's checks. Saved between restarts."""

    known_since: datetime
    last_check: datetime | None = None
    last_ok: datetime | None = None
    last_error: CheckError | None = None
    last_detail: str | None = None
    response_time: float | None = None
    days_left: float | None = None
    packet_loss: float | None = None
    failures: int = 0  # Failed checks in a row.
    successes: int = 0  # Good checks in a row.
    down: bool = False
    down_since: datetime | None = None
    paused: bool = False
    paused_until: datetime | None = None
    acknowledged: bool = False
    # Daily counts of good and failed checks, and the periods down.
    history: History = field(default_factory=History)

    def apply(self, result: CheckResult, probe: Probe, now: datetime) -> None:
        """Record the result of a check."""
        self.last_check = now
        self.last_error = result.error
        self.last_detail = result.detail[:300] if result.detail else None
        self.response_time = result.response_time
        if result.days_left is not None or probe.type is ProbeType.TLS:
            self.days_left = result.days_left
        self.packet_loss = result.packet_loss
        if result.ok:
            self.last_ok = now
            self.failures = 0
            self.successes += 1
            if self.down and self.successes >= probe.successes:
                self.down = False
                self.down_since = None
                self.acknowledged = False
        else:
            self.successes = 0
            self.failures += 1
            if not self.down and self.failures >= probe.failures:
                self.down = True
                self.down_since = now

    def is_paused(self, now: datetime) -> bool:
        """Return True while monitoring is paused."""
        if not self.paused:
            return False
        return not (self.paused_until is not None and now >= self.paused_until)

    def status(self, now: datetime) -> tuple[ProbeStatus, str]:
        """Return the status of the probe and why."""
        if self.is_paused(now):
            return ProbeStatus.PAUSED, ProbeReason.PAUSED
        if self.down:
            return ProbeStatus.DOWN, self.last_error or CheckError.UNKNOWN
        if self.last_ok is None:
            return ProbeStatus.UNKNOWN, ProbeReason.NEVER_CHECKED
        return ProbeStatus.OK, ProbeReason.CHECK_OK

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly dict, for storage."""
        data = asdict(self)
        for key, value in data.items():
            if isinstance(value, datetime):
                data[key] = value.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProbeState:
        """Rebuild a state saved by :meth:`as_dict`; unknown keys are ignored."""
        known = set(cls.__dataclass_fields__)
        values = {key: value for key, value in data.items() if key in known}
        for key in ("known_since", "last_check", "last_ok", "down_since", "paused_until"):
            if values.get(key):
                values[key] = datetime.fromisoformat(values[key])
        if values.get("last_error"):
            values["last_error"] = CheckError(values["last_error"])
        values["history"] = History.from_dict(values.get("history"))
        return cls(**values)


def interval_of(probe: Probe) -> timedelta:
    """Return the interval of a probe."""
    return timedelta(seconds=probe.interval)
