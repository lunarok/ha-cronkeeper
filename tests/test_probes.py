"""Probes inside Home Assistant: subentries, the probes file, checks, entities, actions."""

from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant import config_entries
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.cronkeeper.const import (
    CONF_NOTIFY_SCRIPT,
    DOMAIN,
    EVENT_STATUS_CHANGED,
    SUBENTRY_PROBE,
)
from custom_components.cronkeeper.diagnostics import async_get_config_entry_diagnostics
from custom_components.cronkeeper.probe import CheckError, CheckResult
from tests.common import REPO_ID, entity_id, state

WEBSITE = {
    "id": "website",
    "type": "http",
    "target": "https://example.com/",
    "title": "Website",
    "title.fr": "Site web",
    "interval": 60,
    "failures": 2,
    "headers": {"Authorization": "Bearer secret-value"},
    "tags": ["web"],
    "severity": "critical",
}
PROBES_FILE = """
probes:
  - id: nas-ping
    type: icmp
    target: 192.0.2.10
    title: NAS
    group: backup-host
  - id: certificate
    type: tls
    target: example.com
    days: 20
"""
OK = CheckResult(detail="HTTP 200", response_time=42.0)
DOWN = CheckResult(CheckError.HTTP_STATUS, "HTTP 503", response_time=12.0)


@pytest.fixture
def check():
    with patch(
        "custom_components.cronkeeper.probe_manager.async_check", AsyncMock(return_value=OK)
    ) as mock:
        yield mock


@pytest.fixture
def mock_entry(mock_entry: MockConfigEntry, hass: HomeAssistant) -> MockConfigEntry:
    hass.config_entries.async_add_subentry(
        mock_entry,
        config_entries.ConfigSubentry(
            data=WEBSITE,
            subentry_id="probe1",
            subentry_type=SUBENTRY_PROBE,
            title="Website",
            unique_id="website",
        ),
    )
    return mock_entry


@pytest.fixture
def folder(folder: Path) -> Path:
    (folder / "cronkeeper.yaml").write_text(PROBES_FILE)
    return folder


async def tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: int) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_entities_and_first_checks(
    hass: HomeAssistant, check, loaded: MockConfigEntry, freezer
) -> None:
    status = state(hass, loaded, "probe:website", "probe_status")
    assert status.state == "unknown"
    assert status.attributes["reason"] == "never_checked"
    assert status.attributes["type"] == "http"
    # Spread: each probe starts within its first minute.
    await tick(hass, freezer, 61)
    await tick(hass, freezer, 6)
    assert state(hass, loaded, "probe:website", "probe_status").state == "ok"
    assert state(hass, loaded, "probe:website", "response_time").state == "42.0"
    assert state(hass, loaded, "probe:website", "problem").state == "off"
    assert state(hass, loaded, "probe:certificate", "days_left") is not None
    assert state(hass, loaded, "probe:nas-ping", "packet_loss") is not None
    assert hass.states.get("sensor.cronkeeper_probes_down").state == "0"
    # The probe of group backup-host sits with the scripts of that host.
    nas = entity_id(hass, loaded, "probe:nas-ping", "probe_status")
    backup = entity_id(hass, loaded, "nightly-backup", "status")
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    registry = er.async_get(hass)
    assert registry.async_get(nas).device_id == registry.async_get(backup).device_id
    device = dr.async_get(hass).async_get(registry.async_get(nas).device_id)
    assert device.name == "backup-host"


async def test_down_after_failures_then_back(
    hass: HomeAssistant, check, loaded: MockConfigEntry, freezer
) -> None:
    calls = async_mock_service(hass, "script", "turn_on")
    hass.config_entries.async_update_entry(loaded, options={CONF_NOTIFY_SCRIPT: "script.n"})
    await hass.async_block_till_done()
    events = async_capture_events(hass, EVENT_STATUS_CHANGED)
    check.return_value = DOWN
    await tick(hass, freezer, 61)
    await tick(hass, freezer, 6)
    status = state(hass, loaded, "probe:website", "probe_status")
    assert status.state == "unknown"  # One failure: not down yet.
    assert status.attributes["failures_in_a_row"] == 1
    await tick(hass, freezer, 60)
    status = state(hass, loaded, "probe:website", "probe_status")
    assert status.state == "down"
    assert status.attributes["reason"] == "http_status"
    assert status.attributes["detail"] == "HTTP 503"
    assert state(hass, loaded, "probe:website", "problem").state == "on"
    assert hass.states.get("sensor.cronkeeper_probes_down").state == "1"
    assert hass.states.get("binary_sensor.cronkeeper_all_good").state == "off"
    problems = hass.states.get("sensor.cronkeeper_problems")
    assert problems.attributes["problems"][0]["id"] == "probe:website"
    assert problems.attributes["problems"][0]["kind"] == "probe"
    assert any(e.data["kind"] == "probe" and e.data["new_status"] == "down" for e in events)

    await tick(hass, freezer, 31)
    sent = [c.data["variables"] for c in calls]
    website = [v for v in sent if "Website" in v["title"]]
    assert website[0]["title"] == "Cronkeeper: Website Down"
    assert "Website: Down (Unexpected HTTP status) — HTTP 503" in website[0]["message"]
    assert website[0]["actions"][0]["action"] == "CRONKEEPER_ACK_probe:website"

    # Acknowledge from the phone, then back up.
    hass.bus.async_fire(
        "mobile_app_notification_action", {"action": "CRONKEEPER_ACK_probe:website"}
    )
    await hass.async_block_till_done()
    assert state(hass, loaded, "probe:website", "probe_status").attributes["acknowledged"]
    check.return_value = OK
    await tick(hass, freezer, 60)
    assert state(hass, loaded, "probe:website", "probe_status").state == "ok"
    await tick(hass, freezer, 31)
    assert calls[-1].data["variables"]["title"] == "Cronkeeper: Website back to normal"


async def test_check_now_button_and_action(
    hass: HomeAssistant, check, loaded: MockConfigEntry
) -> None:
    button = entity_id(hass, loaded, "probe:website", "check_now")
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert check.await_count == 1
    assert state(hass, loaded, "probe:website", "probe_status").state == "ok"

    await hass.services.async_call(DOMAIN, "check_now", {"tag": "web"}, blocking=True)
    assert check.await_count == 2
    await hass.services.async_call(DOMAIN, "check_now", {}, blocking=True)
    assert check.await_count == 5  # All three probes.
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "check_now",
            {"entity_id": entity_id(hass, loaded, "nightly-backup", "status")},
            blocking=True,
        )


async def test_pause_by_device_and_switch(
    hass: HomeAssistant, check, loaded: MockConfigEntry, freezer
) -> None:
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    registry = er.async_get(hass)
    device_id = registry.async_get(entity_id(hass, loaded, "nightly-backup", "status")).device_id
    await hass.services.async_call(
        DOMAIN, "pause", {"device_id": device_id, "duration": {"hours": 1}}, blocking=True
    )
    await hass.async_block_till_done()
    # The whole host: its script and the probe of its group.
    assert state(hass, loaded, "nightly-backup", "status").state == "paused"
    assert state(hass, loaded, "probe:nas-ping", "probe_status").state == "paused"
    assert state(hass, loaded, "probe:website", "probe_status").state == "unknown"
    await tick(hass, freezer, 120)
    assert all(c.args[0].id != "nas-ping" for c in check.await_args_list)

    await hass.services.async_call(DOMAIN, "resume", {"device_id": device_id}, blocking=True)
    assert state(hass, loaded, "probe:nas-ping", "probe_status").state == "unknown"
    await tick(hass, freezer, 6)
    assert any(c.args[0].id == "nas-ping" for c in check.await_args_list)

    switch = entity_id(hass, loaded, "probe:website", "monitoring")
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert state(hass, loaded, "probe:website", "probe_status").state == "paused"
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert hass.states.get(switch).state == "on"


async def test_probes_file_changes_and_repairs(
    hass: HomeAssistant, check, loaded: MockConfigEntry, folder: Path
) -> None:
    async def reload() -> None:
        await hass.services.async_call(DOMAIN, "reload_repository", blocking=True)
        await hass.async_block_till_done()

    def issues() -> list[ir.IssueEntry]:
        return [i for (d, _), i in ir.async_get(hass).issues.items() if d == DOMAIN]

    # An invalid change keeps the former settings of the probe, with a repair.
    (folder / "cronkeeper.yaml").write_text(PROBES_FILE.replace("days: 20", "days: soon"))
    await reload()
    (issue,) = issues()
    assert issue.translation_key == "probe_file_invalid"
    assert issue.translation_placeholders["id"] == "certificate"
    assert issue.translation_placeholders["field"] == "days"
    assert state(hass, loaded, "probe:certificate", "probe_status") is not None

    # A probe of the file with the id of a subentry: the subentry wins.
    (folder / "cronkeeper.yaml").write_text(
        PROBES_FILE + "  - id: website\n    type: tcp\n    target: 192.0.2.10\n    port: 80\n"
    )
    await reload()
    assert issues() == []
    assert loaded.runtime_data.probes.probes["website"].probe.type == "http"

    # Broken YAML: one repair, probes kept.
    (folder / "cronkeeper.yaml").write_text("probes: [unclosed")
    await reload()
    assert [i.translation_key for i in issues()] == ["probe_file_syntax"]
    assert "certificate" in loaded.runtime_data.probes.probes

    # A probe removed from the file goes away with its entities.
    (folder / "cronkeeper.yaml").write_text(PROBES_FILE.split("  - id: certificate", maxsplit=1)[0])
    await reload()
    await hass.async_block_till_done()
    assert "certificate" not in loaded.runtime_data.probes.probes
    assert hass.states.get("sensor.certificate_status") is None
    assert issues() == []


async def test_restart_keeps_states_and_file_probes(
    hass: HomeAssistant, check, loaded: MockConfigEntry, folder: Path, freezer
) -> None:
    check.return_value = DOWN
    await hass.services.async_call(DOMAIN, "check_now", {}, blocking=True)
    await hass.services.async_call(DOMAIN, "check_now", {}, blocking=True)
    assert state(hass, loaded, "probe:website", "probe_status").state == "down"
    assert await hass.config_entries.async_unload(loaded.entry_id)
    (folder / "cronkeeper.yaml").unlink()
    (folder / "cronkeeper.yaml").mkdir()  # Not a file any more: no probes file now.
    assert await hass.config_entries.async_setup(loaded.entry_id)
    await hass.async_block_till_done()
    assert state(hass, loaded, "probe:website", "probe_status").state == "down"


async def test_diagnostics_and_report(
    hass: HomeAssistant, check, loaded: MockConfigEntry, hass_client
) -> None:
    check.return_value = DOWN
    await hass.services.async_call(DOMAIN, "check_now", {"tag": "web"}, blocking=True)
    await hass.services.async_call(DOMAIN, "check_now", {"tag": "web"}, blocking=True)
    diagnostics = await async_get_config_entry_diagnostics(hass, loaded)
    assert "secret-value" not in str(diagnostics)
    assert diagnostics["probes"]["website"]["status"] == "down"

    response = await hass.services.async_call(
        DOMAIN, "get_report", {}, blocking=True, return_response=True
    )
    assert response["count"] == 5
    assert response["text"].splitlines() == [
        "1 problem(s) among 5 scripts and probes:",
        "• Website: Down (Unexpected HTTP status) — HTTP 503",
    ]
    assert response["probes"][-1]["id"] == "website"
    assert response["probes"][-1]["response_time"] == 12.0
    response = await hass.services.async_call(
        DOMAIN, "get_report", {"tag": "web"}, blocking=True, return_response=True
    )
    assert response["text"].startswith("1 problem(s) among 1 probes:")


async def test_french(hass: HomeAssistant, check, mock_entry: MockConfigEntry, freezer) -> None:
    hass.config.language = "fr"
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert (
        state(hass, mock_entry, "probe:website", "probe_status").name
        == "example.com État de Site web"
    )


# --- Config flow ------------------------------------------------------------------------------


async def _start(hass: HomeAssistant, entry: MockConfigEntry, kind: str):
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_PROBE), context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": kind}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == kind
    return result


async def test_flow_add_and_change_probe(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await _start(hass, entry, "http")
    form = {
        "title": "Public site",
        "target": "https://example.com",
        "method": "GET",
        "expected_status": "200-399",
        "max_response_time": 0,
        "follow_redirects": True,
        "verify_ssl": True,
        "headers": "X-Test: 1",
        "interval": 120,
        "timeout": 10,
        "failures": 2,
        "successes": 1,
        "severity": "warning",
        "tags": "web, public",
    }
    bad = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {**form, "expected_status": "ok"}
    )
    assert bad["errors"] == {"expected_status": "invalid_status"}
    bad = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {**form, "id": "Not_Valid"}
    )
    assert bad["errors"] == {"id": "invalid_id"}
    bad = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {**form, "maintenance": "night"}
    )
    assert bad["errors"] == {"maintenance": "invalid_window"}
    done = await hass.config_entries.subentries.async_configure(result["flow_id"], form)
    assert done["type"] is FlowResultType.CREATE_ENTRY
    subentry = next(s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_PROBE)
    assert subentry.unique_id == "public-site"
    assert subentry.data["headers"] == {"X-Test": "1"}
    assert subentry.data["tags"] == ["web", "public"]

    # Same id again.
    result = await _start(hass, entry, "tcp")
    again = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "title": "Other",
            "id": "public-site",
            "target": "192.0.2.10",
            "port": 22,
            "interval": 60,
            "timeout": 5,
            "failures": 1,
            "successes": 1,
            "severity": "info",
        },
    )
    assert again["type"] is FlowResultType.ABORT
    assert again["reason"] == "already_configured"

    # Change it: same form, values kept, id kept.
    result = await entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    assert result["step_id"] == "http"
    changed = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {**form, "title": "Renamed", "interval": 300}
    )
    assert changed["reason"] == "reconfigure_successful"
    subentry = entry.subentries[subentry.subentry_id]
    assert (subentry.title, subentry.unique_id, subentry.data["interval"]) == (
        "Renamed",
        "public-site",
        300,
    )


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        ("tls", {"target": "example.com", "port": 443, "days": 14}),
        ("icmp", {"target": "192.0.2.10", "count": 3}),
        ("dns", {"target": "example.com", "record_type": "A", "expected": "192.0.2.10"}),
    ],
)
async def test_flow_other_types(hass: HomeAssistant, entry: MockConfigEntry, kind, values) -> None:
    result = await _start(hass, entry, kind)
    common = {"interval": 300, "timeout": 10, "failures": 2, "successes": 1, "severity": "warning"}
    done = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"title": f"My {kind}", **values, **common}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["data"]["type"] == kind


def test_subentry_data_type() -> None:
    # Subentries are created with plain data: nothing in them must need conversion.
    assert ConfigSubentryData(data=WEBSITE, subentry_type=SUBENTRY_PROBE, title="x", unique_id="y")
    assert REPO_ID


async def test_availability_and_down_periods(
    hass: HomeAssistant, check, loaded: MockConfigEntry, freezer
) -> None:
    await tick(hass, freezer, 61)  # First check: good.
    check.return_value = DOWN
    await tick(hass, freezer, 60)
    await tick(hass, freezer, 60)  # Two failures: down.
    assert state(hass, loaded, "probe:website", "probe_status").state == "down"
    check.return_value = OK
    await tick(hass, freezer, 60)
    assert state(hass, loaded, "probe:website", "probe_status").state == "ok"
    await tick(hass, freezer, 300)  # Statistics sensors poll every 5 minutes.

    availability = state(hass, loaded, "probe:website", "availability")
    assert availability.attributes["unit_of_measurement"] == "%"
    item = loaded.runtime_data.probes.probes["website"]
    checks = item.state.history.stats(dt_util.utcnow(), dt_util.get_default_time_zone())
    assert (checks.ok, checks.failure) == (checks.runs - 2, 2)
    assert float(availability.state) == checks.rate
    assert availability.attributes["failed_checks"] == 2
    average = state(hass, loaded, "probe:website", "average_response_time")
    assert average.attributes["unit_of_measurement"] == "ms"
    assert float(average.state) == checks.average
    (period,) = item.state.history.periods
    assert period[2] == "down"
    assert period[1] is not None  # Back up: the period is over.
