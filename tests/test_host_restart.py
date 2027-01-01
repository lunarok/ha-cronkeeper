"""A restart of the host of the scripts excuses the runs that could not happen."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.cronkeeper.const import (
    CONF_NOTIFY_SCRIPT,
    CONF_STARTUP_GRACE,
    EVENT_HOST_RESTARTED,
    EVENT_STATUS_CHANGED,
)
from custom_components.cronkeeper.diagnostics import async_get_config_entry_diagnostics
from custom_components.cronkeeper.logbook import async_describe_events
from custom_components.cronkeeper.outage import HostState, Source, silence_needed
from tests.common import SECRET, state

SCRIPT = """#!/bin/sh
# --- cronkeeper ---
# id: {id}
# title: {id}
# cron: {cron} root /opt/{id}.sh
# host: {host}
# --- end ---
"""
BOOT = """#!/bin/sh
# --- cronkeeper ---
# id: {id}
# title: Start of the host
# cron: @reboot root /opt/boot.sh
# host: {host}
# result: json
# result.fields: boot(timestamp; class: uptime)
# --- end ---
"""
SCRIPTS = (
    ("sync", "*/5 * * * *", "media-host"),
    ("index", "15 * * * *", "media-host"),
    ("alone", "*/5 * * * *", "small-host"),
)


@pytest.fixture
def folder(folder: Path) -> Path:
    for script_id, cron, host in SCRIPTS:
        text = SCRIPT.format(id=script_id, cron=cron, host=host)
        (folder / f"{script_id}.sh").write_text(text)
    for host in ("media", "small"):
        text = BOOT.format(id=f"{host}-boot", host=f"{host}-host")
        (folder / f"{host}-boot.sh").write_text(text)
    return folder


def at(clock: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-16T{clock}+00:00")


class Day:
    """Plays a day: time goes on by steps of 30 s, and scripts report."""

    def __init__(self, hass, entry, client, freezer) -> None:
        self.hass, self.entry, self.client, self.freezer = hass, entry, client, freezer
        self.calls = async_mock_service(hass, "script", "turn_on")
        self.restarts = async_capture_events(hass, EVENT_HOST_RESTARTED)
        self.changes = async_capture_events(hass, EVENT_STATUS_CHANGED)

    def leave_out(self, *scripts: str) -> None:
        """Pause the scripts that a test does not play."""
        for script_id in scripts:
            self.entry.runtime_data.manager.async_pause(script_id, None)

    async def until(self, clock: str) -> None:
        target = at(clock)
        while (now := datetime.now(UTC)) < target:
            self.freezer.move_to(min(target, now + timedelta(seconds=30)))
            async_fire_time_changed(self.hass)
            await self.hass.async_block_till_done()

    async def report(self, clock: str, *scripts: str, **data) -> None:
        await self.until(clock)
        for script_id in scripts:
            response = await self.client.post(
                f"/api/webhook/cronkeeper_{script_id}",
                headers={"X-Cronkeeper-Token": SECRET},
                json=data,
            )
            assert response.status == 200
        await self.hass.async_block_till_done()

    @property
    def titles(self) -> list[str]:
        return [call.data["variables"]["title"] for call in self.calls]

    def status(self, script_id: str):
        return state(self.hass, self.entry, script_id, "status")

    def missed(self, script_id: str) -> int:
        manager = self.entry.runtime_data.manager
        return manager.stats(manager.scripts[script_id]).missed


@pytest.fixture
async def day(hass: HomeAssistant, loaded, hass_client_no_auth, freezer) -> Day:
    hass.config_entries.async_update_entry(loaded, options={CONF_NOTIFY_SCRIPT: "script.n"})
    await hass.async_block_till_done()
    freezer.move_to(at("07:09:30"))
    for item in loaded.runtime_data.manager.scripts.values():
        item.state.known_since = at("07:09:30")
    return Day(hass, loaded, await hass_client_no_auth(), freezer)


async def test_restart_told_by_uptime(hass: HomeAssistant, day: Day) -> None:
    await day.report("07:10:03", "sync", "index", "alone")
    await day.report("07:15:12", "media-boot", boot="2026-12-16T07:15:09+00:00")
    await day.until("07:18:00")
    for script_id in ("sync", "index"):
        attributes = day.status(script_id).attributes
        assert attributes["excused_until"] == "2026-12-16T07:25:09+00:00"
        assert attributes["excused_reason"] == "host_down"
    await day.report("07:20:03", "sync", "alone")
    assert day.status("sync").attributes["excused_until"] is None
    await day.report("07:25:03", "sync", "alone")
    await day.report("07:30:03", "sync", "alone")
    # The hourly script is excused until its next run, at 8:15.
    assert day.status("index").state == "ok"
    assert day.status("index").attributes["excused_reason"] is None
    assert day.titles == []
    assert [day.missed(s) for s in ("sync", "index", "alone")] == [0, 0, 0]
    (event,) = day.restarts
    assert event.data == {
        "host": "media-host",
        "started": "2026-12-16T07:15:09+00:00",
        "down_since": "2026-12-16T07:10:03+00:00",
        "excused_until": "2026-12-16T07:25:09+00:00",
        "source": "uptime",
    }
    hosts = (await async_get_config_entry_diagnostics(hass, day.entry))["hosts"]
    assert hosts["media-host"]["restarts"][-1]["source"] == "uptime"
    assert hosts["small-host"]["restarts"] == []

    # The logbook line, in local time.
    described = {}
    async_describe_events(hass, lambda domain, name, describe: described.update({name: describe}))
    assert described[EVENT_HOST_RESTARTED](event)["message"] == (
        "media-host restarted at 08:15: missed runs excused until 08:25."
    )


async def test_restart_guessed_from_silence(hass: HomeAssistant, day: Day) -> None:
    day.leave_out("alone")
    await day.report("07:10:03", "sync", "index")
    await day.report("07:20:02", "sync")
    (event,) = day.restarts
    assert (event.data["source"], event.data["excused_until"]) == (
        "silence",
        "2026-12-16T07:30:02+00:00",
    )
    assert day.status("index").attributes["excused_reason"] == "host_down"
    await day.report("07:25:03", "sync")
    await day.report("07:30:03", "sync")
    assert day.titles == []
    assert (day.missed("sync"), day.missed("index")) == (0, 0)
    # The start time comes at last: it replaces the guess, with no second line.
    await day.report("07:30:10", "media-boot", boot="2026-12-16T07:15:09+00:00")
    assert len(day.restarts) == 1
    (restart,) = day.entry.runtime_data.manager.hosts["media-host"].restarts
    assert (restart.source, restart.until) == (Source.UPTIME, at("07:25:09"))
    assert restart.down_since == at("07:10:03")


async def test_short_stop_of_a_host_with_one_script(day: Day) -> None:
    day.leave_out("sync", "index")
    await day.report("07:10:03", "alone")
    await day.report("07:20:03", "alone")
    assert day.titles == []
    assert day.missed("alone") == 0
    # A single script that stops for long is a broken script: its runs are missed.
    await day.report("08:20:03", "alone")
    assert day.titles == ["Cronkeeper: alone Late"]
    assert day.missed("alone") == 11
    assert day.restarts == []


async def test_start_time_received_after_a_script(day: Day) -> None:
    day.leave_out("sync", "index")
    await day.report("07:10:03", "alone")
    await day.report("08:20:03", "alone")
    assert day.missed("alone") == 13
    await day.report("08:20:30", "small-boot", boot="2026-12-16T08:19:30+00:00")
    assert day.missed("alone") == 0
    assert day.restarts[-1].data["down_since"] == "2026-12-16T07:10:03+00:00"


async def test_long_stop_one_message_for_the_host(hass: HomeAssistant, day: Day) -> None:
    day.leave_out("alone")
    await day.report("07:10:03", "sync", "index")
    await day.until("07:24:30")
    assert day.titles == []
    await day.until("07:40:00")
    assert day.titles == ["Cronkeeper: media-host is silent"]
    assert state(hass, day.entry, "host:media-host", "silent").state == "on"
    assert day.missed("sync") > 0
    await day.report("07:42:00", "media-boot", boot=int(at("07:41:30").timestamp()))
    await day.report("07:45:03", "sync")
    await day.until("07:50:02")
    assert day.titles[1:] == ["Cronkeeper: media-host reports again"]
    assert (day.missed("sync"), day.missed("index")) == (0, 0)


async def test_script_that_does_not_resume_is_late_after_the_delay(day: Day) -> None:
    await day.report("07:10:03", "alone", "sync")
    await day.report("07:15:12", "small-boot", "media-boot", boot="2026-12-16T07:15:09+00:00")
    await day.until("07:31:30")
    assert day.status("alone").state == "ok"
    await day.until("07:32:30")
    assert day.status("alone").state == "late"
    assert day.missed("alone") == 1


async def test_without_startup_grace_nothing_is_excused(
    hass: HomeAssistant, day: Day, loaded: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        loaded, options={CONF_NOTIFY_SCRIPT: "script.n", CONF_STARTUP_GRACE: 0}
    )
    await hass.async_block_till_done()
    await day.report("07:10:03", "sync")
    await day.report("07:15:12", "media-boot", boot="2026-12-16T07:15:09+00:00")
    await day.until("07:17:30")
    assert day.status("sync").state == "late"
    assert day.status("sync").attributes["excused_until"] is None
    assert day.restarts == []


async def test_restart_of_home_assistant_is_no_restart_of_the_hosts(
    hass: HomeAssistant, day: Day, loaded: MockConfigEntry, freezer
) -> None:
    await day.report("07:10:03", "sync", "index", "alone")
    assert await hass.config_entries.async_unload(loaded.entry_id)
    freezer.move_to(at("07:58:00"))  # Signals were lost meanwhile.
    assert await hass.config_entries.async_setup(loaded.entry_id)
    await hass.async_block_till_done()
    await day.report("08:00:03", "sync", "alone")
    assert day.restarts == []
    # As before: late since a run due long ago, then back to normal.
    changes = [(e.data["id"], e.data["new_status"]) for e in day.changes]
    assert changes.count(("sync", "late")) == 1
    assert day.status("sync").state == "ok"


async def test_restarts_survive_home_assistant(
    hass: HomeAssistant, day: Day, loaded: MockConfigEntry
) -> None:
    day.leave_out("alone")
    await day.report("07:10:03", "sync", "index")
    await day.report("07:15:12", "media-boot", boot="2026-12-16T07:15:09+00:00")
    assert await hass.config_entries.async_reload(loaded.entry_id)
    await hass.async_block_till_done()
    await day.report("07:20:03", "sync")
    await day.report("07:25:03", "sync")
    assert day.status("index").state == "ok"
    assert day.titles == []


async def test_one_host_does_not_excuse_another(day: Day) -> None:
    await day.report("07:10:03", "sync", "index", "alone")
    await day.report("07:15:12", "media-boot", boot="2026-12-16T07:15:09+00:00")
    await day.report("07:20:03", "sync")
    await day.until("07:25:30")
    assert day.status("sync").state == "ok"
    assert day.status("alone").state == "late"


async def test_a_script_late_on_a_live_host_is_not_held(day: Day) -> None:
    await day.report("07:10:03", "sync", "index")
    await day.report("07:15:03", "index")
    await day.until("07:17:30")
    assert day.status("sync").state == "late"


async def test_same_start_reported_again(day: Day) -> None:
    await day.report("07:10:03", "sync", "index")
    await day.report("07:15:12", "media-boot", boot="2026-12-16T07:15:09+00:00")
    await day.report("07:16:12", "media-boot", boot="2026-12-16T07:15:10+00:00")
    assert len(day.restarts) == 1
    # Only the network was down: the host says that it did not restart.
    await day.report("07:45:00", "media-boot", boot="2026-12-16T07:15:09+00:00")
    assert len(day.restarts) == 1


def test_host_state_round_trip() -> None:
    host = HostState(last_signal=at("07:20:00"))
    host.guess_start(at("07:20:00"), timedelta(minutes=10), at("07:10:00"))
    assert HostState.from_dict(host.as_dict()) == host
    assert silence_needed(timedelta(minutes=5)) == timedelta(minutes=9)
