"""Silent hosts (every script of a host stopped reporting) and the outgoing heartbeat."""

from datetime import timedelta
from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.cronkeeper.const import (
    CONF_HEARTBEAT_INTERVAL,
    CONF_HEARTBEAT_URL,
    CONF_NOTIFY_SCRIPT,
    DOMAIN,
    EVENT_HOST_STATUS_CHANGED,
)
from custom_components.cronkeeper.diagnostics import async_get_config_entry_diagnostics
from tests.common import SECRET, state

HOST_SCRIPT = """#!/bin/sh
# --- cronkeeper ---
# id: {id}
# title: {title}
# schedule: every {every}
# host: media-host
# --- end ---
"""
HEARTBEAT = "https://hc.example.com/ping/0123"


@pytest.fixture
def folder(folder: Path) -> Path:
    for script_id, title, every in (
        ("media-index", "Media index", "5m"),
        ("media-clean", "Media clean", "15m"),
        ("media-sync", "Media sync", "1h"),
    ):
        (folder / f"{script_id}.sh").write_text(
            HOST_SCRIPT.format(id=script_id, title=title, every=every)
        )
    return folder


async def call(client, script_id: str) -> None:
    response = await client.post(
        f"/api/webhook/cronkeeper_{script_id}", headers={"X-Cronkeeper-Token": SECRET}
    )
    assert response.status == 200


async def tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: int) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_silent_host_one_message(
    hass: HomeAssistant, loaded: MockConfigEntry, hass_client_no_auth, freezer
) -> None:
    calls = async_mock_service(hass, "script", "turn_on")
    hass.config_entries.async_update_entry(loaded, options={CONF_NOTIFY_SCRIPT: "script.n"})
    await hass.async_block_till_done()
    events = async_capture_events(hass, EVENT_HOST_STATUS_CHANGED)
    client = await hass_client_no_auth()
    for script_id in ("media-index", "media-clean", "media-sync"):
        await call(client, script_id)
    await hass.async_block_till_done()
    silent = state(hass, loaded, "host:media-host", "silent")
    assert silent.state == "off"

    # The host goes down. The 5-minute script misses a run, but nothing else of the host
    # reports: it may be restarting, so nothing is said yet.
    await tick(hass, freezer, 10 * 60)
    await tick(hass, freezer, 31)
    assert state(hass, loaded, "media-index", "status").state == "ok"
    assert state(hass, loaded, "media-index", "status").attributes["excused_reason"] == "host_down"
    assert calls == []

    # After the startup delay, it is late alone: a host with a single late script is not
    # silent (it may be the script).
    await tick(hass, freezer, 5 * 60)
    await tick(hass, freezer, 31)
    assert state(hass, loaded, "media-index", "status").state == "late"
    assert state(hass, loaded, "host:media-host", "silent").state == "off"
    assert [c.data["variables"]["title"] for c in calls] == ["Cronkeeper: Media index Late"]

    # Then the 15-minute one: the host is silent, one message for it.
    await tick(hass, freezer, 5 * 60)
    await tick(hass, freezer, 31)
    assert state(hass, loaded, "host:media-host", "silent").state == "on"
    assert events[-1].data == {
        "host": "media-host",
        "silent": True,
        "late": ["media-clean", "media-index"],
    }
    last = calls[-1].data["variables"]
    assert last["title"] == "Cronkeeper: media-host is silent"
    assert last["message"].startswith(
        "media-host: no news, 2 scripts late (Media clean, Media index)"
    )
    assert last["actions"] == [{"action": "CRONKEEPER_ACK_host:media-host", "title": "Acknowledge"}]
    response = await hass.services.async_call(
        DOMAIN, "get_report", {"host": "media-host"}, blocking=True, return_response=True
    )
    assert response["silent_hosts"] == ["media-host"]
    assert "• media-host: no news, 2 scripts late" in response["text"]

    # The hourly one is late too: still the same silent host, no new message.
    count = len(calls)
    await tick(hass, freezer, 50 * 60)
    await tick(hass, freezer, 31)
    assert state(hass, loaded, "media-sync", "status").state == "late"
    assert len(calls) == count

    # Acknowledge the host from the phone: its late scripts are acknowledged.
    hass.bus.async_fire(
        "mobile_app_notification_action", {"action": "CRONKEEPER_ACK_host:media-host"}
    )
    await hass.async_block_till_done()
    assert state(hass, loaded, "media-index", "status").attributes["acknowledged"]

    # The host is back.
    await call(client, "media-index")
    await tick(hass, freezer, 31)
    assert state(hass, loaded, "host:media-host", "silent").state == "off"
    titles = [c.data["variables"]["title"] for c in calls[count:]]
    assert "Cronkeeper: media-host reports again" in titles


async def test_heartbeat(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    result = await hass.config_entries.options.async_init(loaded.entry_id)
    bad = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HEARTBEAT_URL: "hc.example.com", CONF_HEARTBEAT_INTERVAL: 5}
    )
    assert bad["errors"] == {CONF_HEARTBEAT_URL: "invalid_url"}
    aioclient_mock.get(HEARTBEAT, status=200)
    done = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HEARTBEAT_URL: HEARTBEAT, CONF_HEARTBEAT_INTERVAL: 5}
    )
    assert done["type"] == "create_entry"
    await hass.async_block_till_done()
    heartbeat = hass.states.get("binary_sensor.cronkeeper_heartbeat")
    assert heartbeat.state == "on"
    assert HEARTBEAT not in str(heartbeat.attributes)
    assert aioclient_mock.call_count == 1

    aioclient_mock.clear_requests()
    aioclient_mock.get(HEARTBEAT, status=500)
    await tick(hass, freezer, 5 * 60)
    heartbeat = hass.states.get("binary_sensor.cronkeeper_heartbeat")
    assert heartbeat.state == "off"
    assert heartbeat.attributes["last_error"] == "HTTP 500"

    aioclient_mock.clear_requests()
    aioclient_mock.get(HEARTBEAT, exc=TimeoutError())
    await tick(hass, freezer, 5 * 60)
    assert hass.states.get("binary_sensor.cronkeeper_heartbeat").attributes["last_error"] == (
        "timeout"
    )
    diagnostics = await async_get_config_entry_diagnostics(hass, loaded)
    assert HEARTBEAT not in str(diagnostics)
    assert diagnostics["heartbeat"]["last_error"] == "timeout"
