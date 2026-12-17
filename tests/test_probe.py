"""Probe definitions, their validation, and the state of a probe."""

from datetime import UTC, datetime, time, timedelta

import pytest

from custom_components.cronkeeper.header import Severity
from custom_components.cronkeeper.probe import (
    CheckError,
    CheckResult,
    HttpMethod,
    InvalidProbe,
    ProbeState,
    ProbeStatus,
    ProbeType,
    RecordType,
    parse_headers,
    parse_probe,
    parse_status_ranges,
    parse_window,
    probe_to_dict,
)

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

WEBSITE = {
    "id": "website",
    "type": "http",
    "target": "https://example.com/health",
    "title": "Website",
    "title.fr": "Site web",
    "keyword": "ok",
    "expected_status": "200-299, 301",
    "headers": {"Authorization": "Bearer abc"},
    "tags": "web, public",
    "maintenance": "23:30-00:30",
    "severity": "critical",
}


def test_full_http_probe():
    probe = parse_probe(WEBSITE)
    assert probe.type is ProbeType.HTTP
    assert probe.text("fr") == "Site web"
    assert probe.text("de") == "Website"
    assert probe.expected_status == ((200, 299), (301, 301))
    assert probe.headers == (("Authorization", "Bearer abc"),)
    assert probe.tags == ("web", "public")
    assert probe.severity is Severity.CRITICAL
    assert probe.method is HttpMethod.GET
    assert probe.host == "example.com"
    assert probe.device == "example.com"
    assert probe.maintenance == (time(23, 30), time(0, 30))


def test_round_trip():
    probe = parse_probe(WEBSITE)
    assert parse_probe(probe_to_dict(probe)) == probe
    tls = parse_probe({"id": "cert", "type": "tls", "target": "example.com", "group": "web"})
    assert tls.port == 443
    assert tls.device == "web"
    assert parse_probe(probe_to_dict(tls)) == tls


@pytest.mark.parametrize(
    ("change", "key"),
    [
        ({"id": "Not_Valid"}, "id"),
        ({"id": None}, "id"),
        ({"type": None}, "type"),
        ({"type": "smtp"}, "type"),
        ({"target": "ftp://example.com"}, "target"),
        ({"target": None}, "target"),
        ({"interval": 5}, "interval"),
        ({"interval": "often"}, "interval"),
        ({"timeout": True}, "timeout"),
        ({"expected_status": "abc"}, "expected_status"),
        ({"expected_status": "700"}, "expected_status"),
        ({"maintenance": "02:00"}, "maintenance"),
        ({"maintenance": "02:00-02:00"}, "maintenance"),
        ({"json_value": "ok"}, "json_path"),
        ({"docs": "example.com"}, "docs"),
        ({"follow_redirects": "maybe"}, "follow_redirects"),
        ({"severity": "huge"}, "severity"),
        ({"headers": "no colon here"}, "headers"),
        ({"surprise": 1}, "surprise"),
        ({"title.french": "x"}, "title.french"),
    ],
)
def test_invalid(change, key):
    with pytest.raises(InvalidProbe) as err:
        parse_probe({**WEBSITE, **change})
    assert err.value.key == key


def test_other_types():
    tcp = parse_probe({"id": "ssh", "type": "TCP", "target": "192.0.2.10", "port": "22"})
    assert (tcp.type, tcp.port) == (ProbeType.TCP, 22)
    with pytest.raises(InvalidProbe, match="port"):
        parse_probe({"id": "ssh", "type": "tcp", "target": "192.0.2.10"})
    with pytest.raises(InvalidProbe, match="target"):
        parse_probe({"id": "ssh", "type": "tcp", "target": "bad host", "port": 22})
    dns = parse_probe({"id": "dns", "type": "dns", "target": "example.com", "record_type": "aaaa"})
    assert dns.record_type is RecordType.AAAA
    with pytest.raises(InvalidProbe):
        parse_probe("not a mapping")


def test_helpers():
    assert parse_status_ranges("200") == ((200, 200),)
    with pytest.raises(ValueError):
        parse_status_ranges("299-200")
    assert parse_window("2:00 - 3:30") == (time(2), time(3, 30))
    assert parse_headers("A: 1\n\nB:2") == (("A", "1"), ("B", "2"))
    assert parse_headers(None) == ()


def test_maintenance_window():
    night = parse_probe(WEBSITE)
    assert night.in_maintenance(datetime(2026, 12, 16, 23, 45))
    assert night.in_maintenance(datetime(2026, 12, 17, 0, 15))
    assert not night.in_maintenance(datetime(2026, 12, 17, 0, 30))
    day = parse_probe({**WEBSITE, "maintenance": "02:00-03:00"})
    assert day.in_maintenance(datetime(2026, 12, 16, 2, 30))
    assert not day.in_maintenance(datetime(2026, 12, 16, 3, 0))
    assert not parse_probe({**WEBSITE, "maintenance": None}).in_maintenance(NOW)


def test_state_down_after_failures_and_back():
    probe = parse_probe({**WEBSITE, "failures": 2, "successes": 2})
    state = ProbeState(known_since=NOW)
    assert state.status(NOW) == (ProbeStatus.UNKNOWN, "never_checked")
    failure = CheckResult(CheckError.TIMEOUT, "> 10 s")
    state.apply(failure, probe, NOW)
    assert state.status(NOW)[0] is ProbeStatus.UNKNOWN  # One failure is not enough.
    state.apply(failure, probe, NOW + timedelta(minutes=5))
    assert state.status(NOW) == (ProbeStatus.DOWN, CheckError.TIMEOUT)
    assert state.down_since == NOW + timedelta(minutes=5)
    state.acknowledged = True
    state.apply(CheckResult(response_time=12), probe, NOW + timedelta(minutes=10))
    assert state.status(NOW)[0] is ProbeStatus.DOWN  # Needs two successes.
    state.apply(CheckResult(response_time=11), probe, NOW + timedelta(minutes=15))
    assert state.status(NOW) == (ProbeStatus.OK, "check_ok")
    assert not state.acknowledged
    assert state.response_time == 11


def test_state_pause_and_storage():
    state = ProbeState(known_since=NOW, paused=True, paused_until=NOW + timedelta(hours=1))
    assert state.status(NOW)[0] is ProbeStatus.PAUSED
    assert not state.is_paused(NOW + timedelta(hours=2))
    state.last_error = CheckError.HTTP_STATUS
    assert ProbeState.from_dict({**state.as_dict(), "unknown_key": 1}) == state
