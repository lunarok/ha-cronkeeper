"""Rich result fields: paths, missing values, sensor types, binary sensors, data reports."""
# ruff: noqa: E501 - header lines are long on purpose, as in real scripts

from datetime import UTC, datetime
from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor.const import (
    DEVICE_CLASS_STATE_CLASSES,
    DEVICE_CLASS_UNITS,
    SensorDeviceClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronkeeper.adopt import compatibility_problem
from custom_components.cronkeeper.const import DOMAIN
from custom_components.cronkeeper.diagnostics import async_get_config_entry_diagnostics
from custom_components.cronkeeper.header import (
    BINARY_CLASSES,
    DEVICE_CLASSES,
    MAX_ATTRIBUTE_LENGTH,
    ErrorCode,
    Expression,
    FieldSpecError,
    FieldType,
    Missing,
    evaluate_field,
    main,
    parse_field,
    parse_header,
    parse_path,
    read_path,
)
from custom_components.cronkeeper.state import Event, ScriptState, Signal
from tests.common import SECRET, entity_id, state

DISK = """#!/usr/bin/env bash
# --- cronkeeper ---
# id: disk-health
# title: Disk health
# title.fr: Santé des disques
# cron: 17 6 * * * root /opt/scripts/disk-health.sh >> /var/log/cron-jobs.log 2>&1
# host: backup-host
# result: json
# result.fields: status(enum: ok|failure), nvme_temp(number, °C; path: disks.nvme0.temp; class: temperature; precision: 0)
# result.fields: nvme_wear(number, %; path: disks.nvme0.used; icon: mdi:harddisk; attrs: disks.nvme0, first=items[0])
# result.fields: nvme_hours(number, h; path: disks.nvme0.hours; class: duration; state: total_increasing)
# result.fields: sda_temp(number, °C; path: disks.sda.temp; class: temperature; object_id: sda_temperature)
# result.fields: used_mb(number, MB; path: bytes; scale: 0.000001; class: data_size; missing: unknown)
# result.fields: errors(integer; missing: default; default: 0; on: data)
# result.fields: last_success(timestamp; from: received_at; only_if: status == "ok")
# result.binary: nvme_problem(problem; when: disks.nvme0.passed != true or disks.nvme0.errors > 0)
# result.binary: sda_problem(problem; when: disks.sda.passed != true or disks.sda.errors > 0)
# result.binary: reboot_required(update; path: reboot_required; object_id: backup_host_reboot)
# severity: warning
# --- end ---
"""
REPORT = {
    "status": "ok",
    "disks": {
        "nvme0": {"temp": 41, "used": 3, "hours": 8123, "passed": True, "errors": 0},
        "sda": {"temp": 35, "passed": True, "errors": 0},
    },
    "bytes": 2500000,
    "items": ["a", "b"],
    "reboot_required": "on",
}
NOW = datetime(2026, 12, 16, 6, 17, tzinfo=UTC)


def fields(text: str = DISK):
    parsed = parse_header(text)
    assert parsed.errors == []
    return {spec.name: spec for spec in parsed.header.all_fields}


# --- Paths and expressions ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("temp", ("temp",)),
        ("disks.nvme0.temp", ("disks", "nvme0", "temp")),
        ("items[0].name", ("items", 0, "name")),
        ("grid[1][2]", ("grid", 1, 2)),
        ("a-b.c_d", ("a-b", "c_d")),
    ],
)
def test_parse_path(text, expected):
    assert parse_path(text) == expected


@pytest.mark.parametrize("text", ["", ".a", "a.", "a..b", "[0]", "a[x]", "a b", "a[0]b"])
def test_invalid_path(text):
    assert parse_path(text) is None


def test_read_path():
    data = {"a": {"b": [10, {"c": None}]}}
    assert read_path(data, ("a", "b", 0)) == (True, 10)
    assert read_path(data, ("a", "b", 5)) == (False, None)
    assert read_path(data, ("a", "x")) == (False, None)
    assert read_path(data, ("a", "b", 1, "c")) == (False, None)  # null is missing
    assert read_path(None, ("a",)) == (False, None)
    assert read_path({"a": 1}, ("a", "b")) == (False, None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("disk.passed != true or disk.errors > 0", False),
        ("disk.passed == true and disk.errors == 0", True),
        ("not disk.passed", False),
        ("not not disk.passed", True),
        ("disk.errors >= 0 and disk.temp < 50", True),
        ("disk.temp <= 40", False),
        ('status == "ok"', True),
        ("status == 'failure'", False),
        ("status != null", True),
        ("missing == null", True),
        ("missing > 0", False),
        ("missing != true", True),
        ("text_number > 9", True),  # "10" is read as a number
        ("status > 1", False),  # a text and a number cannot be ordered
        # "and" binds tighter than "or".
        ("true or false and false", True),
        ("false and false or true", True),
        ("not false and false", False),
        ("disk.flag == true", True),  # "on" counts as true
        ("list[1] == 2", True),
        ("-1 < 0", True),
        ("1.5 > 1", True),
    ],
)
def test_expression(text, expected):
    result = {
        "status": "ok",
        "disk": {"passed": True, "errors": 0, "temp": 41, "flag": "on"},
        "text_number": "10",
        "list": [1, 2],
    }
    assert Expression(text).evaluate(result) is expected


@pytest.mark.parametrize(
    "text", ["", "a ==", "== a", "a = 1", "a and", "(a)", "a b", "status == ok or", "a > {"]
)
def test_invalid_expression(text):
    with pytest.raises(ValueError):
        Expression(text)


def test_expression_paths():
    assert Expression("a.b > 1 or not c[0]").paths() == [("a", "b"), ("c", 0)]


# --- Field options ------------------------------------------------------------------------------


def test_field_options():
    spec = parse_field(
        "temp(number, °C; path: disks.nvme0.temp; class: temperature; state: measurement; "
        "precision: 1; icon: mdi:harddisk; scale: 0.1; missing: unknown; object_id: nvme_temp; "
        "attrs: disks.nvme0, model=info.models[0]; on: run)"
    )
    assert spec.where == ("disks", "nvme0", "temp")
    assert (spec.device_class, spec.state_class, spec.precision) == (
        "temperature",
        "measurement",
        1,
    )
    assert (spec.icon, spec.scale, spec.missing) == ("mdi:harddisk", 0.1, Missing.UNKNOWN)
    assert spec.object_id == "nvme_temp"
    assert spec.attrs == (("nvme0", ("disks", "nvme0")), ("model", ("info", "models", 0)))
    assert spec.on == "run"


def test_field_defaults():
    spec = parse_field("size(number, GB)")
    assert spec.where == ("size",)
    assert spec.missing is Missing.KEEP
    assert (spec.device_class, spec.state_class, spec.object_id, spec.on) == (
        None,
        None,
        None,
        "both",
    )


def test_binary_field():
    spec = parse_field("problem(problem; when: a > 0)", binary=True)
    assert spec.binary
    assert spec.device_class == "problem"
    assert spec.when == Expression("a > 0")
    plain = parse_field("reboot(; path: reboot_required)", binary=True)
    assert plain.device_class is None
    assert plain.where == ("reboot_required",)


@pytest.mark.parametrize(
    ("text", "binary", "reason"),
    [
        ("a(number, MB; class: temperature)", False, "not valid for class"),
        ("a(number; class: colour)", False, "unknown class"),
        ("a(string; class: temperature)", False, "needs a number"),
        ("a(number, °C; class: timestamp)", False, "needs a timestamp"),
        ("a(timestamp, s; class: timestamp)", False, "takes no unit"),
        ("a(number, kWh; class: energy; state: measurement)", False, "not valid for class"),
        ("a(number; state: weird)", False, "unknown state"),
        ("a(string; state: measurement)", False, "needs a number"),
        ("a(string; precision: 1)", False, "needs a number"),
        ("a(number; precision: x)", False, "precision"),
        ("a(string; scale: 2)", False, "needs a number"),
        ("a(number; scale: x)", False, "scale"),
        ("a(number; icon: harddisk)", False, "invalid icon"),
        ("a(number; path: a..b)", False, "invalid path"),
        ("a(number; path: a; from: received_at)", False, "only one of"),
        ("a(number; from: received_at)", False, "needs a timestamp"),
        ("a(timestamp; from: now)", False, "only takes received_at"),
        ("a(number; missing: later)", False, "missing must be"),
        ("a(number; missing: default)", False, "needs a 'default'"),
        ("a(number; missing: keep; default: 1)", False, "goes with missing: default"),
        ("a(number; default: x)", False, "invalid default"),
        ("a(number; object_id: Sensor.A)", False, "object_id"),
        ("a(number; attrs: items=b, items=c)", False, "invalid attribute name"),
        ("a(number; attrs: x=b, x=c)", False, "given twice"),
        ("a(number; on: sometimes)", False, "'on' must be"),
        ("a(number; only_if: a ==)", False, "invalid only_if"),
        ("a(number; when: a > 1)", False, "unknown option 'when'"),
        ("a(number; path: a; path: b)", False, "given twice"),
        ("a(number; colour: red)", False, "unknown option"),
        ("a(number; path)", False, "unknown option"),
        ("a(number; path: )", False, "needs a value"),
        ("a(lamp; path: a)", True, "unknown binary class"),
        ("a(problem; class: problem)", True, "unknown option"),
        ("a(problem; path: a; when: a)", True, "only one of"),
        ("a(problem; when: a >)", True, "invalid when"),
    ],
)
def test_invalid_field(text, binary, reason):
    with pytest.raises(FieldSpecError, match=reason):
        parse_field(text, binary)


def test_header_with_several_field_lines():
    by_name = fields()
    assert list(by_name) == [
        "status",
        "nvme_temp",
        "nvme_wear",
        "nvme_hours",
        "sda_temp",
        "used_mb",
        "errors",
        "last_success",
        "nvme_problem",
        "sda_problem",
        "reboot_required",
    ]
    header = parse_header(DISK).header
    assert [f.name for f in header.binary_fields] == [
        "nvme_problem",
        "sda_problem",
        "reboot_required",
    ]
    assert header.status_field.name == "status"


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        ("# result.fields: nvme_temp(number)\n", "name given twice"),
        ("# result.binary: nvme_temp(problem; path: x)\n", "name given twice"),
        ("# result.fields: other(number; object_id: sda_temperature)\n", "given twice"),
        ("# result.fields: broken(number; class: colour)\n", "unknown class"),
    ],
)
def test_header_field_errors(extra, reason):
    text = DISK.replace("# severity:", f"{extra}# severity:")
    parsed = parse_header(text)
    (error,) = parsed.errors
    assert error.code is ErrorCode.INVALID_RESULT_FIELDS
    assert reason in error.value
    assert error.line == text.splitlines().index(extra.strip()) + 1
    assert error.field in ("result.fields", "result.binary")


def test_binary_needs_json():
    text = DISK.replace("# result: json\n", "")
    parsed = parse_header(text)
    assert [e.code for e in parsed.errors] == [ErrorCode.INVALID_VALUE]


def test_version_0_2_headers_are_unchanged():
    """A header of version 0.2 gives the same fields, read at the top level."""
    header = parse_header(
        "# --- cronkeeper ---\n# id: a\n# title: A\n# cron: 0 3 * * * root /a.sh\n"
        "# result: json\n"
        "# result.fields: status(enum: ok|partial|failure), size(number, GB), failed(list)\n"
        "# --- end ---\n"
    ).header
    status, size, failed = header.result_fields
    assert (size.name, size.type, size.unit, size.where) == (
        "size",
        FieldType.NUMBER,
        "GB",
        ("size",),
    )
    assert size.device_class is None
    assert status.options == ("ok", "partial", "failure")
    assert failed.type is FieldType.LIST
    assert header.binary_fields == ()


def test_device_classes_follow_home_assistant():
    """Every class, unit and state class accepted here is accepted by Home Assistant."""
    for name, (units, state_classes) in DEVICE_CLASSES.items():
        device_class = SensorDeviceClass(name)
        if units is not None:
            assert units <= {
                str(u) if u is not None else None for u in DEVICE_CLASS_UNITS[device_class]
            }
        assert state_classes <= {s.value for s in DEVICE_CLASS_STATE_CLASSES[device_class]}
    assert {c.value for c in BinarySensorDeviceClass} >= BINARY_CLASSES


# --- What a report does to a field --------------------------------------------------------------


def test_evaluate_fields():
    by_name = fields()
    values = {name: evaluate_field(spec, REPORT, NOW, "run") for name, spec in by_name.items()}
    assert values["nvme_temp"].value == 41.0
    assert values["used_mb"].value == pytest.approx(2.5)
    assert values["nvme_wear"].attrs == {"nvme0": REPORT["disks"]["nvme0"], "first": "a"}
    assert values["errors"].keep  # Only data reports update it.
    assert values["last_success"].value == NOW
    assert values["nvme_problem"].value is False
    assert values["reboot_required"].value is True


def test_missing_values():
    by_name = fields()
    report = {"status": "ok", "disks": {"nvme0": {"temp": 40, "errors": 2}}}
    assert evaluate_field(by_name["sda_temp"], report, NOW).keep  # keep (default)
    unknown = evaluate_field(by_name["used_mb"], report, NOW)
    assert (unknown.keep, unknown.value) == (False, None)
    default = evaluate_field(by_name["errors"], report, NOW, "data")
    assert (default.keep, default.value) == (False, 0)
    # No path of the condition in the report: the binary sensor keeps its value.
    assert evaluate_field(by_name["sda_problem"], report, NOW).keep
    # One path present is enough: the others are null.
    assert evaluate_field(by_name["nvme_problem"], report, NOW).value is True


def test_only_if():
    spec = fields()["last_success"]
    assert evaluate_field(spec, {"status": "failure"}, NOW).keep
    assert evaluate_field(spec, {"status": "ok"}, NOW).raw == NOW.isoformat()


def test_conversion_error():
    spec = fields()["nvme_temp"]
    update = evaluate_field(spec, {"disks": {"nvme0": {"temp": "hot"}}}, NOW)
    assert (update.keep, update.value) == (False, None)
    assert "hot" in update.error


def test_attribute_limit():
    spec = parse_field("a(number; attrs: big, small)")
    update = evaluate_field(spec, {"a": 1, "big": {"x": "y" * 5000}, "small": [1, 2]}, NOW)
    assert len(update.attrs["big"]) == MAX_ATTRIBUTE_LENGTH
    assert update.attrs["big"].endswith("…")
    assert update.attrs["small"] == [1, 2]


@pytest.mark.parametrize(
    ("value", "expected"),
    [(True, True), ("true", True), (1, True), ("on", True), ("off", False), (0, False)],
)
def test_binary_path_values(value, expected):
    spec = parse_field("r(update; path: r)", binary=True)
    assert evaluate_field(spec, {"r": value}, NOW).value is expected


def test_binary_path_unreadable():
    spec = parse_field("r(update; path: r)", binary=True)
    assert evaluate_field(spec, {"r": "maybe"}, NOW).error


def test_date_class():
    spec = parse_field("d(string; class: date)")
    assert str(evaluate_field(spec, {"d": "2026-12-01T10:00:00"}, NOW).value) == "2026-12-01"


# --- The saved state ----------------------------------------------------------------------------


def test_data_report_keeps_run_state():
    header = parse_header(DISK).header
    run_state = ScriptState(known_since=NOW)
    run_state.apply(Signal(Event.OK, NOW, result=REPORT), header)
    later = datetime(2026, 12, 16, 7, 0, tzinfo=UTC)
    finished = run_state.apply(
        Signal(Event.DATA, later, result={"disks": {"sda": {"temp": 30}}, "errors": 2}), header
    )
    assert not finished
    assert (run_state.last_signal, run_state.last_end, run_state.last_success) == (NOW, NOW, NOW)
    assert run_state.last_result == REPORT
    assert run_state.fields["sda_temp"]["value"] == 30
    assert run_state.fields["sda_temp"]["at"] == later.isoformat()
    assert run_state.fields["errors"]["value"] == 2
    assert run_state.fields["nvme_temp"]["value"] == 41  # untouched


def test_fields_survive_storage():
    header = parse_header(DISK).header
    saved = ScriptState(known_since=NOW)
    saved.apply(Signal(Event.OK, NOW, result=REPORT), header)
    restored = ScriptState.from_dict(saved.as_dict())
    assert restored.fields == saved.fields


def test_state_of_version_0_2_gets_fields():
    """A state saved by 0.2 has a last result but no fields: they are seeded from it."""
    header = parse_header(DISK).header
    old = ScriptState(known_since=NOW).as_dict()
    old.pop("fields")
    old.update(last_end=NOW.isoformat(), last_result=REPORT)
    restored = ScriptState.from_dict(old)
    restored.seed_fields(header)
    assert restored.fields["nvme_temp"]["value"] == 41
    assert "last_success" not in restored.fields  # from: received_at is not guessed
    # A field removed from the header is forgotten.
    restored.fields["gone"] = {"value": 1}
    restored.seed_fields(header)
    assert "gone" not in restored.fields


# --- In Home Assistant --------------------------------------------------------------------------


@pytest.fixture
async def disk(
    hass: HomeAssistant, folder: Path, mock_entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> MockConfigEntry:
    (folder / "disk-health.sh").write_text(DISK)
    await hass.config.async_set_time_zone("Europe/Paris")
    freezer.move_to("2026-12-16 06:00:00+00:00")
    assert await async_setup_component(hass, "repairs", {})
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    return mock_entry


async def send(hass, hass_client_no_auth, body, **params):
    client = await hass_client_no_auth()
    response = await client.post(
        "/api/webhook/cronkeeper_disk-health",
        headers={"X-Cronkeeper-Token": SECRET},
        json=body,
        params=params,
    )
    assert response.status == 200
    await hass.async_block_till_done()


async def test_rich_entities(hass: HomeAssistant, disk: MockConfigEntry, hass_client_no_auth):
    registry = er.async_get(hass)
    temp = state(hass, disk, "disk-health", "result_nvme_temp")
    assert temp.attributes["device_class"] == "temperature"
    assert temp.attributes["state_class"] == "measurement"
    assert temp.attributes["unit_of_measurement"] == "°C"
    assert registry.async_get(temp.entity_id).options["sensor"] == {
        "suggested_display_precision": 0
    }
    hours = state(hass, disk, "disk-health", "result_nvme_hours")
    assert (hours.attributes["device_class"], hours.attributes["state_class"]) == (
        "duration",
        "total_increasing",
    )
    wear = state(hass, disk, "disk-health", "result_nvme_wear")
    assert wear.attributes["icon"] == "mdi:harddisk"
    assert entity_id(hass, disk, "disk-health", "result_sda_temp") == "sensor.sda_temperature"
    assert (
        entity_id(hass, disk, "disk-health", "binary_reboot_required")
        == "binary_sensor.backup_host_reboot"
    )
    problem = state(hass, disk, "disk-health", "binary_nvme_problem")
    assert (problem.state, problem.attributes["device_class"]) == ("unknown", "problem")
    assert problem.entity_id == "binary_sensor.backup_host_disk_health_nvme_problem"

    await send(hass, hass_client_no_auth, REPORT)
    temp = state(hass, disk, "disk-health", "result_nvme_temp")
    assert temp.state == "41.0"
    assert temp.attributes["received_at"] == "2026-12-16T06:00:00+00:00"
    assert state(hass, disk, "disk-health", "result_used_mb").state == "2.5"
    assert state(hass, disk, "disk-health", "binary_nvme_problem").state == "off"
    assert state(hass, disk, "disk-health", "binary_reboot_required").state == "on"
    wear = state(hass, disk, "disk-health", "result_nvme_wear")
    assert wear.attributes["nvme0"]["hours"] == 8123
    assert wear.attributes["first"] == "a"
    assert state(hass, disk, "disk-health", "result_last_success").state == (
        "2026-12-16T06:00:00+00:00"
    )


async def test_missing_keeps_value_across_restart(
    hass: HomeAssistant,
    disk: MockConfigEntry,
    hass_client_no_auth,
    freezer: FrozenDateTimeFactory,
):
    await send(hass, hass_client_no_auth, REPORT)
    freezer.move_to("2026-12-17 06:00:00+00:00")
    # The SATA disk sleeps: absent from the report.
    await send(
        hass,
        hass_client_no_auth,
        {"status": "failure", "disks": {"nvme0": {"temp": 45, "passed": False, "errors": 1}}},
    )
    assert state(hass, disk, "disk-health", "result_sda_temp").state == "35.0"
    assert state(hass, disk, "disk-health", "binary_sda_problem").state == "off"
    assert state(hass, disk, "disk-health", "binary_nvme_problem").state == "on"
    assert state(hass, disk, "disk-health", "result_used_mb").state == "unknown"
    # Not a success: the last success stays.
    assert state(hass, disk, "disk-health", "result_last_success").state == (
        "2026-12-16T06:00:00+00:00"
    )

    assert await hass.config_entries.async_unload(disk.entry_id)
    assert await hass.config_entries.async_setup(disk.entry_id)
    await hass.async_block_till_done()
    sda = state(hass, disk, "disk-health", "result_sda_temp")
    assert sda.state == "35.0"
    assert sda.attributes["received_at"] == "2026-12-16T06:00:00+00:00"
    assert state(hass, disk, "disk-health", "result_nvme_temp").state == "45.0"


async def test_data_report(
    hass: HomeAssistant, disk: MockConfigEntry, hass_client_no_auth, freezer
):
    status = state(hass, disk, "disk-health", "status")
    await send(
        hass, hass_client_no_auth, {"disks": {"sda": {"temp": 30}}, "errors": 3}, event="data"
    )
    assert state(hass, disk, "disk-health", "result_sda_temp").state == "30.0"
    assert state(hass, disk, "disk-health", "result_errors").state == "3"
    after = state(hass, disk, "disk-health", "status")
    assert (after.state, after.attributes["reason"]) == (status.state, status.attributes["reason"])
    assert state(hass, disk, "disk-health", "last_run").state == "unknown"

    # The run of the next morning is missed: a data report does not hide it.
    freezer.move_to("2026-12-17 09:00:00+00:00")
    await send(hass, hass_client_no_auth, {"errors": 0}, event="data")
    assert state(hass, disk, "disk-health", "status").state == "late"
    # A data report without the field: its default.
    await send(hass, hass_client_no_auth, {}, event="data")
    assert state(hass, disk, "disk-health", "result_errors").state == "0"


async def test_unreadable_field_repair(
    hass: HomeAssistant, disk: MockConfigEntry, hass_client_no_auth
):
    issues = ir.async_get(hass)
    issue_id = "invalid_field_disk-health__nvme_temp"
    await send(hass, hass_client_no_auth, {"disks": {"nvme0": {"temp": "hot"}}})
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue.translation_placeholders["field"] == "nvme_temp"
    assert issue.translation_placeholders["script"] == "Disk health"
    assert "hot" in issue.translation_placeholders["reason"]
    assert state(hass, disk, "disk-health", "result_nvme_temp").state == "unknown"
    # Still wrong: still one repair.
    await send(hass, hass_client_no_auth, {"disks": {"nvme0": {"temp": "hotter"}}})
    assert (
        len([i for (d, i) in issues.issues if d == DOMAIN and i.startswith("invalid_field")]) == 1
    )
    await send(hass, hass_client_no_auth, {"disks": {"nvme0": {"temp": 40}}})
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert state(hass, disk, "disk-health", "result_nvme_temp").state == "40.0"


async def test_diagnostics_hide_values(
    hass: HomeAssistant, disk: MockConfigEntry, hass_client_no_auth
):
    await send(hass, hass_client_no_auth, {"disks": {"nvme0": {"temp": "hot"}}})
    diagnostics = await async_get_config_entry_diagnostics(hass, disk)
    nvme = diagnostics["states"]["disk-health"]["fields"]["nvme_temp"]
    assert set(nvme) == {"at", "error"}
    assert "hot" in nvme["error"]


# --- Taking over the history of an old entity ---------------------------------------------------


async def test_adopt_entity(hass: HomeAssistant, disk: MockConfigEntry):
    registry = er.async_get(hass)
    target = entity_id(hass, disk, "disk-health", "result_nvme_temp")
    old = registry.async_get_or_create(
        "sensor", "template", "nvme-temp", suggested_object_id="nvme_temperature"
    )
    # Still provided by its integration: refused.
    hass.states.async_set(old.entity_id, "40", {"unit_of_measurement": "°C"})
    with pytest.raises(ServiceValidationError, match="still provided") as refused:
        await hass.services.async_call(
            DOMAIN, "adopt_entity", {"source": old.entity_id, "target": target}, blocking=True
        )
    assert refused.value.translation_key == "adopt_source_provided"

    # Removed from the configuration: only a restored state is left.
    hass.states.async_set(old.entity_id, "unavailable", {"restored": True})
    response = await hass.services.async_call(
        DOMAIN,
        "adopt_entity",
        {"source": old.entity_id, "target": target},
        blocking=True,
        return_response=True,
    )
    assert response == {"entity_id": "sensor.nvme_temperature"}
    await hass.async_block_till_done()
    assert entity_id(hass, disk, "disk-health", "result_nvme_temp") == "sensor.nvme_temperature"
    entry = registry.async_get("sensor.nvme_temperature")
    assert entry.platform == DOMAIN


@pytest.mark.parametrize(
    ("source", "key"),
    [
        ("sensor.nothing_here", "adopt_not_ours"),
        ("binary_sensor.old", "adopt_domain"),
    ],
)
async def test_adopt_entity_refused(hass: HomeAssistant, disk: MockConfigEntry, source, key):
    target = entity_id(hass, disk, "disk-health", "result_nvme_temp")
    data = (
        {"source": target, "target": source}
        if key == "adopt_not_ours"
        else {"source": source, "target": target}
    )
    with pytest.raises(ServiceValidationError) as refused:
        await hass.services.async_call(DOMAIN, "adopt_entity", data, blocking=True)
    assert refused.value.translation_key == key


async def test_adopt_entity_refuses_other_unit(hass: HomeAssistant, disk: MockConfigEntry):
    registry = er.async_get(hass)
    target = entity_id(hass, disk, "disk-health", "result_nvme_temp")
    old = registry.async_get_or_create("sensor", "template", "nvme-temp", unit_of_measurement="°F")
    with pytest.raises(ServiceValidationError) as refused:
        await hass.services.async_call(
            DOMAIN, "adopt_entity", {"source": old.entity_id, "target": target}, blocking=True
        )
    assert refused.value.translation_key == "adopt_incompatible"
    assert registry.async_get(old.entity_id) is not None  # nothing changed


@pytest.mark.parametrize(
    ("unit", "statistics", "target_unit", "target_class", "problem"),
    [
        ("°C", None, "°C", "measurement", None),
        (None, None, "°C", "measurement", None),
        ("°F", None, "°C", "measurement", "unit"),
        (
            None,
            {"unit_of_measurement": "°C", "mean_type": 1, "has_sum": False},
            "°C",
            "measurement",
            None,
        ),
        (
            None,
            {"unit_of_measurement": "kWh", "mean_type": 0, "has_sum": True},
            "kWh",
            "total_increasing",
            None,
        ),
        (
            None,
            {"unit_of_measurement": "kWh", "mean_type": 0, "has_sum": True},
            "kWh",
            "measurement",
            "total",
        ),
        (
            None,
            {"unit_of_measurement": "°C", "has_mean": True, "has_sum": False},
            "°C",
            None,
            "measurement",
        ),
        (
            None,
            {"unit_of_measurement": "°F", "mean_type": 1, "has_sum": False},
            "°C",
            "measurement",
            "unit",
        ),
    ],
)
def test_compatibility(unit, statistics, target_unit, target_class, problem):
    found = compatibility_problem(unit, statistics, target_unit, target_class)
    if problem is None:
        assert found is None
    else:
        assert problem in found


# --- Command line -------------------------------------------------------------------------------


def test_cli_sample(tmp_path: Path, capsys):
    script = tmp_path / "disk-health.sh"
    script.write_text(DISK)
    sample = tmp_path / "report.json"
    sample.write_text(
        '{"status": "ok", "disks": {"nvme0": {"temp": 41.4, "passed": true, "errors": 0}},'
        ' "items": [1], "bytes": "lots"}'
    )
    assert main(["check", "--sample", str(sample), str(script)]) == 0
    out = capsys.readouterr().out
    assert "  nvme_temp (number) = 41 °C" in out
    assert "  sda_temp (number) = (not updated" in out
    assert "  used_mb (number) = unknown: not a number" not in out
    assert "  used_mb (number) = unknown:" in out
    assert "  nvme_problem (binary) = off" in out
    assert "  errors (integer) = (not updated" in out
    assert main(["check", "--sample", str(sample), "--event", "data", str(script)]) == 0
    assert "  errors (integer) = 0" in capsys.readouterr().out


def test_cli_bad_sample(tmp_path: Path, capsys):
    script = tmp_path / "disk-health.sh"
    script.write_text(DISK)
    sample = tmp_path / "report.json"
    sample.write_text("{not json")
    assert main(["check", "--sample", str(sample), str(script)]) == 1
    assert "cannot read the sample report" in capsys.readouterr().out


def test_cli_object_id_used_twice(tmp_path: Path, capsys):
    (tmp_path / "a.sh").write_text(DISK)
    (tmp_path / "b.sh").write_text(DISK.replace("id: disk-health", "id: disk-health-2"))
    assert main(["check", "-q", str(tmp_path / "a.sh"), str(tmp_path / "b.sh")]) == 1
    assert "object_id sensor.sda_temperature is also used by" in capsys.readouterr().out
