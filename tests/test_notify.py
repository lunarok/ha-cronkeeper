"""Notifications, options and the report."""

from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.cronkeeper.const import (
    CONF_FIELD_MESSAGE,
    CONF_NOTIFY_SCRIPT,
    CONF_NOTIFY_SERVICE,
    CONF_REMINDER_HOURS,
    DOMAIN,
)
from tests.common import SECRET, entity_id


async def call(client, script_id, **kwargs):
    response = await client.post(
        f"/api/webhook/cronkeeper_{script_id}",
        headers={"X-Cronkeeper-Token": SECRET},
        **kwargs,
    )
    assert response.status == 200


async def settle(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: int = 31) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def set_options(hass: HomeAssistant, entry: MockConfigEntry, options: dict) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], options)
    assert result["type"] == "create_entry", result
    await hass.async_block_till_done()


@pytest.fixture
async def script_calls(hass: HomeAssistant, loaded: MockConfigEntry):
    calls = async_mock_service(hass, "script", "turn_on")
    await set_options(
        hass, loaded, {CONF_NOTIFY_SCRIPT: "script.notify_me", CONF_FIELD_MESSAGE: "text"}
    )
    return calls


async def test_options_flow_checks_the_action(hass: HomeAssistant, loaded: MockConfigEntry):
    result = await hass.config_entries.options.async_init(loaded.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_NOTIFY_SERVICE: "notify.nowhere"}
    )
    assert result["errors"] == {CONF_NOTIFY_SERVICE: "unknown_service"}


async def test_problems_are_grouped_then_recovery(
    hass: HomeAssistant, loaded, script_calls, hass_client_no_auth, freezer
) -> None:
    client = await hass_client_no_auth()
    await call(client, "nightly-backup", json={"event": "fail", "message": "disk full"})
    await call(client, "gpu-watch", params={"event": "fail"})
    await hass.async_block_till_done()
    assert script_calls == []  # Waits for other problems.
    await settle(hass, freezer)
    (sent,) = script_calls
    variables = sent.data["variables"]
    assert sent.data["entity_id"] == "script.notify_me"
    assert variables["title"] == "Cronkeeper: 2 problems"
    assert "Nightly backup: Failed (The script reported a failure) — disk full" in variables["text"]
    assert [a["action"] for a in variables["actions"]] == [
        "CRONKEEPER_ACK_nightly-backup",
        "CRONKEEPER_ACK_gpu-watch",
    ]
    assert variables["clear"] is False

    await call(client, "nightly-backup", json={"status": "ok"})
    await settle(hass, freezer)
    recovered = script_calls[-1].data["variables"]
    assert recovered["title"] == "Cronkeeper: Nightly backup back to normal"
    assert recovered["clear"] is True


async def test_acknowledge_from_mobile_app_and_reminders(
    hass: HomeAssistant, loaded, script_calls, hass_client_no_auth, freezer
) -> None:
    await set_options(
        hass, loaded, {CONF_NOTIFY_SCRIPT: "script.notify_me", CONF_REMINDER_HOURS: 2}
    )
    client = await hass_client_no_auth()
    await call(client, "nightly-backup", params={"event": "fail"})
    await call(client, "gpu-watch", params={"event": "fail"})
    await settle(hass, freezer)
    assert len(script_calls) == 1

    hass.bus.async_fire(
        "mobile_app_notification_action", {"action": "CRONKEEPER_ACK_nightly-backup"}
    )
    await hass.async_block_till_done()
    status = hass.states.get(entity_id(hass, loaded, "nightly-backup", "status"))
    assert status.attributes["acknowledged"] is True

    # Two hours later: a reminder for the problem not acknowledged only.
    await settle(hass, freezer, 2 * 3600 + 300)
    titles = [sent.data["variables"]["title"] for sent in script_calls[1:]]
    assert titles[-1].startswith("Cronkeeper (reminder): GPU watch")
    assert not any("Nightly" in title for title in titles)


async def test_switch_off_and_info_severity(
    hass: HomeAssistant, loaded, script_calls, hass_client_no_auth, freezer
) -> None:
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.cronkeeper_notifications"}, blocking=True
    )
    client = await hass_client_no_auth()
    await call(client, "nightly-backup", params={"event": "fail"})
    await settle(hass, freezer)
    assert script_calls == []


async def test_notify_action(hass: HomeAssistant, loaded, hass_client_no_auth, freezer) -> None:
    calls = async_mock_service(hass, "notify", "phone")
    await set_options(hass, loaded, {CONF_NOTIFY_SERVICE: "notify.phone"})
    client = await hass_client_no_auth()
    await call(client, "gpu-watch", params={"event": "fail"})
    await settle(hass, freezer)
    (sent,) = calls
    assert sent.data["title"] == "Cronkeeper: GPU watch Failed"
    assert sent.data["data"]["actions"][0]["action"] == "CRONKEEPER_ACK_gpu-watch"


async def test_report(hass: HomeAssistant, loaded, hass_client_no_auth) -> None:
    response = await hass.services.async_call(
        DOMAIN, "get_report", {}, blocking=True, return_response=True
    )
    assert response["count"] == 2
    assert response["problems"] == 0
    assert response["text"] == "All 2 scripts are fine."

    client = await hass_client_no_auth()
    await call(client, "nightly-backup", params={"event": "fail"})
    await hass.async_block_till_done()
    response = await hass.services.async_call(
        DOMAIN, "get_report", {"host": "backup-host"}, blocking=True, return_response=True
    )
    assert response["count"] == 1
    assert response["text"].splitlines() == [
        "1 problem(s) among 1 scripts:",
        "• Nightly backup: Failed (The script reported a failure)",
    ]


async def test_report_in_french(hass: HomeAssistant, mock_entry, freezer) -> None:
    hass.config.language = "fr"
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    response = await hass.services.async_call(
        DOMAIN, "get_report", {}, blocking=True, return_response=True
    )
    assert response["text"] == "Les 2 scripts vont bien."
