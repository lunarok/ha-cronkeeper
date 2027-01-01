"""Corrections of 0.4: long runs, Unix timestamps, field names, adopt in batch, forms."""
# ruff: noqa: E501 - header lines are long on purpose, as in real scripts

import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronkeeper import header as header_module
from custom_components.cronkeeper.const import DOMAIN
from custom_components.cronkeeper.header import (
    EntityNames,
    ErrorCode,
    Overlap,
    entity_label,
    evaluate_field,
    main,
    parse_field,
    parse_header,
    to_datetime,
)
from custom_components.cronkeeper.schedule import Schedule
from custom_components.cronkeeper.state import Event, Reason, ScriptState, Signal, Status
from tests.common import SECRET, entity_id, state

PARIS = ZoneInfo("Europe/Paris")


def header(extra: str = "", fields: str = ""):
    text = (
        "# --- cronkeeper ---\n# id: copy\n# title: Copy\n# title.fr: Copie\n"
        "# cron: */10 * * * * root /opt/copy.sh\n# max_duration: 6h\n"
        f"{extra}{fields}# --- end ---\n"
    )
    parsed = parse_header(text)
    assert parsed.blocking == [], parsed.errors
    return parsed.header


# --- 2. A long run is not late for the times due while it goes on ---------------------------


def _at(minutes: int) -> datetime:
    return datetime(2026, 12, 16, 3, 0, tzinfo=PARIS) + timedelta(minutes=minutes)


@pytest.mark.parametrize("overlap", ["", "# overlap: allow\n"])
def test_long_run_is_running_not_late(overlap):
    current = header(overlap)
    assert current.overlap is Overlap.ALLOW
    schedule = Schedule.of(current, PARIS)
    state = ScriptState(known_since=_at(-60))
    state.apply(Signal(Event.START, _at(0)), current)
    for minutes in range(0, 121, 5):  # 2 hours, on a 10 minute schedule
        assert state.status(_at(minutes), schedule) == (Status.RUNNING, Reason.RUNNING)
    # Beyond max_duration: too long.
    assert state.status(_at(6 * 60 + 1), schedule) == (Status.TOO_LONG, Reason.MAX_DURATION)


def test_after_a_long_run_the_next_time_is_expected():
    current = header()
    schedule = Schedule.of(current, PARIS)
    state = ScriptState(known_since=_at(-60))
    state.apply(Signal(Event.START, _at(0)), current)
    state.apply(Signal(Event.OK, _at(120)), current)
    assert state.status(_at(125), schedule) == (Status.OK, Reason.RUN_OK)
    # Next time due 02:10 after the start (05:10), grace 2 minutes: late at 05:12.
    assert state.status(_at(131), schedule) == (Status.OK, Reason.RUN_OK)
    assert state.status(_at(132), schedule) == (Status.LATE, Reason.MISSED_RUN)


def test_overlap_late_keeps_the_old_behaviour():
    current = header("# overlap: late\n")
    assert current.overlap is Overlap.LATE
    schedule = Schedule.of(current, PARIS)
    state = ScriptState(known_since=_at(-60))
    state.apply(Signal(Event.START, _at(0)), current)
    assert state.status(_at(5), schedule) == (Status.RUNNING, Reason.RUNNING)
    assert state.status(_at(12), schedule) == (Status.LATE, Reason.MISSED_RUN)


def test_without_max_duration_a_run_without_end_becomes_late():
    """No bound: a run that never reports its end must not hide the script forever."""
    text = (
        "# --- cronkeeper ---\n# id: copy\n# title: Copy\n"
        "# cron: */10 * * * * root /opt/copy.sh\n# --- end ---\n"
    )
    current = parse_header(text).header
    schedule = Schedule.of(current, PARIS)
    state = ScriptState(known_since=_at(-60))
    state.apply(Signal(Event.START, _at(0)), current)
    assert state.status(_at(12), schedule) == (Status.LATE, Reason.MISSED_RUN)


def test_invalid_overlap_and_entity_names():
    for extra in ("# overlap: maybe\n", "# entity_names: tiny\n"):
        parsed = parse_header(
            "# --- cronkeeper ---\n# id: copy\n# title: Copy\n"
            f"# cron: */10 * * * * root /opt/copy.sh\n{extra}# --- end ---\n"
        )
        assert [error.code for error in parsed.errors] == [ErrorCode.INVALID_VALUE]


# --- 5. Timestamps in Unix seconds ----------------------------------------------------------

STAMP = datetime(2025, 12, 18, 23, 20, tzinfo=UTC)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1766100000, STAMP),
        ("1766100000", STAMP),
        (" 1766100000 ", STAMP),
        (1766100000123, STAMP + timedelta(milliseconds=123)),
        (1766100000.5, STAMP + timedelta(milliseconds=500)),
        ("1766100000.5", STAMP + timedelta(milliseconds=500)),
        ("2025-12-18T23:20:00+00:00", STAMP),
        ("2025-12-18T23:20:00Z", STAMP),
        ("2025-12-19T00:20:00", STAMP),  # Without time zone: the default one (Paris).
        (0, None),
        ("0", None),
        ("", None),
        (None, None),
    ],
)
def test_to_datetime(value, expected):
    with patch.object(header_module, "_timezone", PARIS):
        assert to_datetime(value) == expected


@pytest.mark.parametrize("value", [True, "yesterday", 10**20, [1]])
def test_to_datetime_refused(value):
    with pytest.raises(ValueError):
        to_datetime(value)


def test_timestamp_field_values():
    spec = parse_field("done(timestamp; missing: unknown)")
    kept = parse_field("kept(timestamp)")
    for value in (1766100000, "1766100000", 1766100000123):
        update = evaluate_field(spec, {"done": value}, STAMP)
        assert update.error is None
        assert update.value.replace(microsecond=0) == STAMP
    # 0, null and "" are absent: they follow ``missing``.
    for value in (0, None, ""):
        assert evaluate_field(spec, {"done": value}, STAMP).value is None
        assert evaluate_field(spec, {"done": value}, STAMP).keep is False
        assert evaluate_field(kept, {"kept": value}, STAMP).keep is True


def test_date_class_from_unix_seconds():
    spec = parse_field("day(timestamp; class: date)")
    with patch.object(header_module, "_timezone", PARIS):
        assert spec.convert(1766100000) == date(2025, 12, 19)  # 00:20 in Paris
        assert spec.convert("2025-12-18T23:20:00Z") == date(2025, 12, 18)


def test_cli_sample_shows_the_date(tmp_path: Path, capsys):
    script = tmp_path / "copy.sh"
    script.write_text(
        "# --- cronkeeper ---\n# id: copy\n# title: Copy\n"
        "# cron: */10 * * * * root /opt/copy.sh\n# result: json\n"
        "# result.fields: done(timestamp)\n# --- end ---\n"
    )
    sample = tmp_path / "report.json"
    sample.write_text('{"done": 1766100000}')
    assert main(["check", "--sample", str(sample), str(script)]) == 0
    assert "done (timestamp) = 2025-12-18 23:20:00+00:00" in capsys.readouterr().out


# --- 6. Entity names from the header ------------------------------------------------------

NAMED = (
    "# result: json\n"
    "# result.fields: nvme_temp(number, °C; path: disks.nvme0.temp; class: temperature; "
    "name: NVMe temperature; name.fr: Température du NVMe)\n"
    "# result.fields: last_ok(timestamp; from: received_at)\n"
    "# result.binary: hot(problem; when: disks.nvme0.temp > 60; "
    "name: Too hot; name.fr: Trop chaud)\n"
)


def test_field_names():
    current = header(fields=NAMED)
    temp, last_ok, hot = current.all_fields
    assert temp.names == {"": "NVMe temperature", "fr": "Température du NVMe"}
    assert temp.display_name("fr") == "Température du NVMe"
    assert temp.display_name("de") == "NVMe temperature"
    assert last_ok.display_name("fr") is None
    assert hot.display_name(None) == "Too hot"
    assert entity_label(current, temp, "fr") == "Copie Température du NVMe"
    assert entity_label(current, last_ok, "en") == "Copy last ok"
    short = header("# entity_names: short\n", NAMED)
    assert short.entity_names is EntityNames.SHORT
    assert entity_label(short, temp, "fr") == "Température du NVMe"
    assert entity_label(short, last_ok, "fr") == "last ok"


@pytest.mark.parametrize(
    "text", ["x(number; name.french: X)", "x(number; name: A; name: B)", "x(number; name:)"]
)
def test_invalid_field_names(text):
    with pytest.raises(header_module.FieldSpecError):
        parse_field(text)


def test_cli_warns_about_same_names(tmp_path: Path, capsys):
    script = tmp_path / "copy.sh"
    script.write_text(
        "# --- cronkeeper ---\n# id: copy\n# title: Copy\n"
        "# cron: */10 * * * * root /opt/copy.sh\n# result: json\n"
        "# result.fields: a(number; name: Size; name.fr: Taille), b(number; name: Size)\n"
        "# result.fields: c(number; name.fr: Taille)\n"
        "# --- end ---\n"
    )
    assert main(["check", str(script)]) == 0  # A warning, not an error.
    out = capsys.readouterr().out
    assert "warning: fields a, b have the same name: Copy Size" in out
    assert "warning: fields a, c have the same name (fr): Copy Taille" in out


DISK = """#!/usr/bin/env bash
# --- cronkeeper ---
# id: disk-health
# title: Disk health
# title.fr: Santé des disques
# cron: 17 6 * * * root /opt/scripts/disk-health.sh
# host: backup-host
# max_duration: 1h
{extra}# result: json
# result.fields: nvme_temp(number, °C; path: disks.nvme0.temp; class: temperature; name: NVMe temperature; name.fr: Température du NVMe)
# result.fields: plain_field(number)
# result.binary: hot(problem; when: disks.nvme0.temp > 60; name: Too hot; name.fr: Trop chaud)
{fields}# --- end ---
"""


async def _setup(hass: HomeAssistant, folder: Path, entry: MockConfigEntry, text: str) -> None:
    (folder / "disk-health.sh").write_text(text)
    assert await async_setup_component(hass, "repairs", {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _name(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> str:
    return state(hass, entry, "disk-health", key).attributes["friendly_name"]


@pytest.mark.parametrize(
    ("language", "extra", "expected"),
    [
        (
            "en",
            "",
            [
                "backup-host Disk health NVMe temperature",
                "backup-host Disk health plain field",
                "backup-host Disk health Too hot",
            ],
        ),
        (
            "fr",
            "",
            [
                "backup-host Santé des disques Température du NVMe",
                "backup-host Santé des disques plain field",
                "backup-host Santé des disques Trop chaud",
            ],
        ),
        (
            "fr",
            "# entity_names: short\n",
            [
                "backup-host Température du NVMe",
                "backup-host plain field",
                "backup-host Trop chaud",
            ],
        ),
    ],
)
async def test_entity_names(  # noqa: PLR0917
    hass: HomeAssistant, folder: Path, mock_entry: MockConfigEntry, language, extra, expected
):
    hass.config.language = language
    await _setup(hass, folder, mock_entry, DISK.format(extra=extra, fields=""))
    names = [
        _name(hass, mock_entry, key)
        for key in ("result_nvme_temp", "result_plain_field", "binary_hot")
    ]
    assert names == expected


async def test_name_given_in_home_assistant_stays(
    hass: HomeAssistant, folder: Path, mock_entry: MockConfigEntry
):
    await _setup(hass, folder, mock_entry, DISK.format(extra="", fields=""))
    registry = er.async_get(hass)
    temp = entity_id(hass, mock_entry, "disk-health", "result_nvme_temp")
    registry.async_update_entity(temp, name="My disk")
    await hass.async_block_till_done()
    assert hass.states.get(temp).attributes["friendly_name"] == "My disk"
    assert await hass.config_entries.async_reload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(temp).attributes["friendly_name"] == "My disk"


# --- 3. adopt_entity: several pairs in one pass, no reload ------------------------------------

MANY = 30


async def _many(hass: HomeAssistant, folder: Path, entry: MockConfigEntry) -> list[str]:
    fields = "".join(f"# result.fields: t{index}(number, °C)\n" for index in range(MANY))
    await _setup(hass, folder, entry, DISK.format(extra="", fields=fields))
    return [entity_id(hass, entry, "disk-health", f"result_t{index}") for index in range(MANY)]


def _old(hass: HomeAssistant, index: int) -> str:
    old = er.async_get(hass).async_get_or_create(
        "sensor",
        "template",
        f"old-{index}",
        suggested_object_id=f"old_{index}",
        unit_of_measurement="°C",
    )
    hass.states.async_set(old.entity_id, "unavailable", {"restored": True})
    return old.entity_id


async def test_adopt_many_pairs(hass: HomeAssistant, folder: Path, mock_entry: MockConfigEntry):
    targets = await _many(hass, folder, mock_entry)
    sources = [_old(hass, index) for index in range(MANY)]
    pairs = [{"source": s, "target": t} for s, t in zip(sources, targets, strict=True)]
    # An invalid pair in the middle, and a target used twice.
    pairs.insert(10, {"source": "sensor.nothing", "target": "sensor.not_cronkeeper"})
    pairs.append({"source": "sensor.other_old", "target": targets[0]})
    setups = 0
    original = hass.config_entries.async_setup

    async def counting(*args, **kwargs):
        nonlocal setups
        setups += 1
        return await original(*args, **kwargs)

    start = time.monotonic()
    with patch.object(hass.config_entries, "async_setup", counting):
        response = await hass.services.async_call(
            DOMAIN, "adopt_entity", {"pairs": pairs}, blocking=True, return_response=True
        )
        await hass.async_block_till_done()
    assert time.monotonic() - start < 5
    assert setups == 0
    assert (response["adopted"], response["refused"]) == (MANY, 2)
    results = response["results"]
    assert results[10]["result"] == "refused"
    assert results[10]["code"] == "adopt_not_ours"
    assert results[10]["message"].startswith("Refused: ")
    assert results[-1]["code"] == "adopt_twice"
    assert all(r["result"] == "ok" for i, r in enumerate(results[:-1]) if i != 10)
    for index in range(MANY):
        assert entity_id(hass, mock_entry, "disk-health", f"result_t{index}") == sources[index]


async def test_adopt_refusals_show_without_response(
    hass: HomeAssistant, folder: Path, mock_entry: MockConfigEntry
):
    targets = await _many(hass, folder, mock_entry)
    source = _old(hass, 0)
    pairs = [
        {"source": source, "target": targets[0]},
        {"source": "sensor.nothing", "target": "sensor.not_cronkeeper"},
    ]
    with pytest.raises(ServiceValidationError) as refused:
        await hass.services.async_call(DOMAIN, "adopt_entity", {"pairs": pairs}, blocking=True)
    assert refused.value.translation_key == "adopt_some_refused"
    assert refused.value.translation_placeholders["refused"] == "1"
    # The valid pair is adopted anyway.
    assert entity_id(hass, mock_entry, "disk-health", "result_t0") == source


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"source": "sensor.a"},
        {
            "source": "sensor.a",
            "target": "sensor.b",
            "pairs": [{"source": "sensor.a", "target": "sensor.b"}],
        },
        {"pairs": []},
        {"pairs": [{"source": "sensor.a"}]},
    ],
)
async def test_adopt_invalid_calls(
    hass: HomeAssistant, folder: Path, mock_entry: MockConfigEntry, data
):
    await _setup(hass, folder, mock_entry, DISK.format(extra="", fields=""))
    with pytest.raises(Exception):  # noqa: B017 - voluptuous refuses the data
        await hass.services.async_call(DOMAIN, "adopt_entity", data, blocking=True)


async def test_rename_does_not_reload(
    hass: HomeAssistant, folder: Path, mock_entry: MockConfigEntry
):
    await _setup(hass, folder, mock_entry, DISK.format(extra="", fields=""))
    registry = er.async_get(hass)
    temp = entity_id(hass, mock_entry, "disk-health", "result_nvme_temp")
    with patch.object(hass.config_entries, "async_reload") as reload:
        registry.async_update_entity(temp, name="Disk")
        registry.async_update_entity(temp, new_entity_id="sensor.disk")
        await hass.async_block_till_done()
    reload.assert_not_called()
    assert hass.states.get("sensor.disk").attributes["friendly_name"] == "Disk"


# --- 4. Forms of changes show the current values ---------------------------------------------


def _shown(result) -> dict:
    """Return what the form shows, as the frontend sends it back untouched."""
    values = {}
    for key in result["data_schema"].schema:
        suggested = (key.description or {}).get("suggested_value")
        if suggested is not None:
            values[key.schema] = suggested
        elif callable(key.default):
            values[key.schema] = key.default()
    return values


COMMON = {
    "interval": 120,
    "timeout": 7,
    "failures": 3,
    "successes": 2,
    "severity": "critical",
    "group": "backup-host",
    "tags": "web, public",
    "docs": "https://example.com/runbook",
    "maintenance": "02:00-03:30",
}
PROBES = {
    "http": {
        "target": "https://example.com/health",
        "method": "GET",
        "expected_status": "200-299, 301",
        "keyword": "ok",
        "keyword_absent": "Maintenance",
        "json_path": "checks.0.up",
        "json_value": "true",
        "max_response_time": 800,
        "follow_redirects": False,
        "verify_ssl": False,
        "headers": "X-Test: 1\nAccept: application/json",
    },
    "tls": {"target": "example.com", "port": 8443, "days": 21},
    "tcp": {"target": "192.0.2.10", "port": 22},
    "icmp": {"target": "192.0.2.10", "count": 5},
    "dns": {
        "target": "example.com",
        "record_type": "AAAA",
        "expected": "2001:db8::1",
        "nameserver": "192.0.2.53",
    },
}


@pytest.mark.parametrize("kind", list(PROBES))
async def test_probe_form_shows_current_values(hass: HomeAssistant, entry: MockConfigEntry, kind):
    from homeassistant import config_entries  # noqa: PLC0415

    from custom_components.cronkeeper.const import SUBENTRY_PROBE  # noqa: PLC0415

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_PROBE), context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": kind}
    )
    form = {"title": f"My {kind}", **PROBES[kind], **COMMON}
    done = await hass.config_entries.subentries.async_configure(result["flow_id"], form)
    assert done["type"] is FlowResultType.CREATE_ENTRY
    subentry = next(s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_PROBE)
    before = dict(subentry.data)

    result = await entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    shown = _shown(result)
    for key, value in form.items():
        assert shown.get(key) == value, key
    changed = await hass.config_entries.subentries.async_configure(result["flow_id"], shown)
    assert changed["reason"] == "reconfigure_successful"
    after = dict(entry.subentries[subentry.subentry_id].data)
    assert after == before
    # An optional value can still be emptied.
    result = await entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    shown = _shown(result)
    del shown["group"]
    await hass.config_entries.subentries.async_configure(result["flow_id"], shown)
    assert "group" not in entry.subentries[subentry.subentry_id].data


async def test_folder_form_shows_current_values(
    hass: HomeAssistant, mock_entry: MockConfigEntry, folder: Path
):
    from tests.common import REPO_ID  # noqa: PLC0415

    before = dict(mock_entry.subentries[REPO_ID].data)
    result = await mock_entry.start_subentry_reconfigure_flow(hass, REPO_ID)
    shown = _shown(result)
    assert shown["webhook_secret"] == SECRET
    changed = await hass.config_entries.subentries.async_configure(result["flow_id"], shown)
    assert changed["reason"] == "reconfigure_successful"
    assert dict(mock_entry.subentries[REPO_ID].data) == before


async def test_options_form_shows_current_values(hass: HomeAssistant, entry: MockConfigEntry):
    hass.services.async_register("notify", "phone", lambda call: None)
    options = {
        "notify_script": "script.alert",
        "notify_service": "notify.phone",
        "notify_recovery": False,
        "reminder_hours": 6,
        "startup_grace": 0,
        "field_title": "t",
        "field_message": "m",
        "field_tag": "g",
        "field_link": "l",
        "field_clear": "c",
        "field_actions": "a",
        "heartbeat_url": "https://example.com/ping",
        "heartbeat_interval": 5,
    }
    hass.config_entries.async_update_entry(entry, options=options)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    shown = _shown(result)
    assert shown == options
    with patch("custom_components.cronkeeper.async_setup_entry", return_value=True):
        done = await hass.config_entries.options.async_configure(result["flow_id"], shown)
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert dict(entry.options) == options
