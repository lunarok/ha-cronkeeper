"""Scripts inside Home Assistant: webhooks, statuses, entities, actions, restart, removal."""

from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.cronkeeper.const import (
    DOMAIN,
    EVENT_RUN_FINISHED,
    EVENT_STATUS_CHANGED,
)
from tests.common import BACKUP, GPU, SECRET, entity_id, state


async def call(client, script_id, token=SECRET, **kwargs):
    headers = {"X-Cronkeeper-Token": token} if token else {}
    return await client.post(f"/api/webhook/cronkeeper_{script_id}", headers=headers, **kwargs)


async def test_entities_created(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    status = state(hass, loaded, "nightly-backup", "status")
    assert status.state == "unknown"
    assert status.entity_id == "sensor.backup_host_nightly_backup_status"
    assert status.attributes["reason"] == "never_seen"
    assert status.attributes["cron"] == ["0 3 * * * root /opt/nightly-backup.sh"]
    assert state(hass, loaded, "nightly-backup", "problem").state == "off"
    assert state(hass, loaded, "nightly-backup", "next_run").state == "2026-12-16T02:00:00+00:00"
    size = state(hass, loaded, "nightly-backup", "result_size")
    assert size.attributes["unit_of_measurement"] == "GB"
    assert size.entity_id == "sensor.backup_host_nightly_backup_size"
    # Without host, the device is the folder.
    assert state(hass, loaded, "gpu-watch", "status").entity_id == "sensor.cron_gpu_watch_status"
    assert hass.states.get("binary_sensor.cronkeeper_all_good").state == "on"
    assert hass.states.get("sensor.cronkeeper_problems").state == "0"


async def test_run_through_webhook(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    hass_client_no_auth,
    freezer: FrozenDateTimeFactory,
) -> None:
    client = await hass_client_no_auth()
    finished = async_capture_events(hass, EVENT_RUN_FINISHED)
    changed = async_capture_events(hass, EVENT_STATUS_CHANGED)

    freezer.move_to("2026-12-16 02:00:01+00:00")
    response = await call(client, "nightly-backup", params={"event": "start", "run_id": "r1"})
    assert response.status == 200
    await hass.async_block_till_done()
    assert state(hass, loaded, "nightly-backup", "status").state == "running"

    freezer.move_to("2026-12-16 02:10:01+00:00")
    report = {"run_id": "r1", "status": "partial", "size": 12.5, "failed": ["usb"]}
    response = await call(client, "nightly-backup", json=report)
    assert response.status == 200
    await hass.async_block_till_done()

    assert state(hass, loaded, "nightly-backup", "status").state == "partial"
    assert state(hass, loaded, "nightly-backup", "problem").state == "on"
    assert state(hass, loaded, "nightly-backup", "duration").state == "600.0"
    assert state(hass, loaded, "nightly-backup", "result_size").state == "12.5"
    assert state(hass, loaded, "nightly-backup", "result_status").state == "partial"
    failed = state(hass, loaded, "nightly-backup", "result_failed")
    assert (failed.state, failed.attributes["items"]) == ("1", ["usb"])
    assert hass.states.get("binary_sensor.cronkeeper_all_good").state == "off"
    problems = hass.states.get("sensor.cronkeeper_problems")
    assert problems.state == "1"
    assert problems.attributes["problems"][0]["id"] == "nightly-backup"

    assert [e.data["outcome"] for e in finished] == ["partial"]
    assert [(e.data["old_status"], e.data["new_status"]) for e in changed] == [
        ("unknown", "running"),
        ("running", "partial"),
    ]


async def test_webhook_refuses_bad_requests(
    hass: HomeAssistant, loaded: MockConfigEntry, hass_client_no_auth
) -> None:
    client = await hass_client_no_auth()
    assert (await call(client, "nightly-backup", token=None)).status == 401
    assert (await call(client, "nightly-backup", token="wrong-secret-xxxxxxxx")).status == 401
    assert (await call(client, "nightly-backup", params={"event": "boom"})).status == 400
    assert (await call(client, "nightly-backup", data=b"x" * (64 * 1024 + 1))).status == 413
    # Token in the query string, for scripts that can only change their URL.
    response = await client.get(f"/api/webhook/cronkeeper_gpu-watch?token={SECRET}")
    assert response.status == 200
    await hass.async_block_till_done()
    assert state(hass, loaded, "gpu-watch", "status").state == "ok"


async def test_late_without_signal(
    hass: HomeAssistant, loaded: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    # Due at 03:00 Paris (02:00 UTC), grace 30 min.
    freezer.move_to("2026-12-16 02:29:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, loaded, "nightly-backup", "status").state == "unknown"
    freezer.move_to("2026-12-16 02:31:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    status = state(hass, loaded, "nightly-backup", "status")
    assert (status.state, status.attributes["reason"]) == ("late", "missed_run")
    assert hass.states.get("sensor.cronkeeper_late_scripts").state == "1"


async def test_pause_resume_acknowledge(
    hass: HomeAssistant, loaded: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    status_id = entity_id(hass, loaded, "nightly-backup", "status")
    freezer.move_to("2026-12-16 02:31:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "acknowledge", {"entity_id": status_id}, blocking=True)
    assert hass.states.get(status_id).attributes["acknowledged"] is True

    await hass.services.async_call(
        DOMAIN, "pause", {"entity_id": status_id, "duration": {"hours": 1}}, blocking=True
    )
    assert hass.states.get(status_id).state == "paused"
    switch = entity_id(hass, loaded, "nightly-backup", "monitoring")
    assert hass.states.get(switch).state == "off"

    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    # Runs missed while paused are not held against the script.
    assert hass.states.get(status_id).state == "unknown"
    assert hass.states.get(switch).state == "on"

    # The pause ends by itself.
    await hass.services.async_call(
        DOMAIN, "pause", {"entity_id": status_id, "duration": {"minutes": 5}}, blocking=True
    )
    freezer.move_to("2026-12-16 02:37:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(status_id).state != "paused"
    assert hass.states.get(switch).state == "on"


async def test_action_on_other_entity(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "pause", {"entity_id": "sensor.cronkeeper_problems"}, blocking=True
        )


async def test_restart_keeps_states(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    hass_client_no_auth,
    freezer: FrozenDateTimeFactory,
) -> None:
    client = await hass_client_no_auth()
    freezer.move_to("2026-12-16 02:05:00+00:00")
    await call(client, "nightly-backup", json={"status": "ok"})
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(loaded.entry_id)

    # Back the next morning, well after the grace: the run of the day was received.
    freezer.move_to("2026-12-16 09:00:00+00:00")
    assert await hass.config_entries.async_setup(loaded.entry_id)
    await hass.async_block_till_done()
    status = state(hass, loaded, "nightly-backup", "status")
    assert status.state == "ok"
    assert state(hass, loaded, "nightly-backup", "last_success").state == (
        "2026-12-16T02:05:00+00:00"
    )


async def test_new_script_reloads_entities(
    hass: HomeAssistant, loaded: MockConfigEntry, folder: Path
) -> None:
    (folder / "smart.sh").write_text(
        BACKUP.replace("nightly-backup", "smart").replace("Nightly backup", "SMART")
    )
    await hass.services.async_call(DOMAIN, "reload_repository", blocking=True)
    await hass.async_block_till_done()
    assert state(hass, loaded, "smart", "status").state == "unknown"


async def test_removed_script_is_retired_then_forgotten(
    hass: HomeAssistant, loaded: MockConfigEntry, folder: Path, hass_client
) -> None:
    (folder / "gpu-watch.py").unlink()
    await hass.services.async_call(DOMAIN, "reload_repository", blocking=True)
    await hass.async_block_till_done()
    status_id = entity_id(hass, loaded, "gpu-watch", "status")
    assert hass.states.get(status_id).state == "retired"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "script_retired_gpu-watch")
    assert issue is not None and issue.is_fixable

    client = await hass_client()
    response = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue.issue_id}
    )
    flow = await response.json()
    assert flow["step_id"] == "confirm"
    response = await client.post(f"/api/repairs/issues/fix/{flow['flow_id']}", json={})
    assert (await response.json())["type"] == "create_entry"
    await hass.async_block_till_done()
    assert er.async_get(hass).async_get(status_id) is None
    assert ir.async_get(hass).async_get_issue(DOMAIN, "script_retired_gpu-watch") is None
    assert "gpu-watch" not in loaded.runtime_data.manager.scripts


async def test_script_back_before_confirmation(
    hass: HomeAssistant, loaded: MockConfigEntry, folder: Path
) -> None:
    script = folder / "gpu-watch.py"
    script.unlink()
    await hass.services.async_call(DOMAIN, "reload_repository", blocking=True)
    await hass.async_block_till_done()
    script.write_text(GPU)
    await hass.services.async_call(DOMAIN, "reload_repository", blocking=True)
    await hass.async_block_till_done()
    assert state(hass, loaded, "gpu-watch", "status").state == "unknown"
    assert ir.async_get(hass).async_get_issue(DOMAIN, "script_retired_gpu-watch") is None


async def test_french_names(
    hass: HomeAssistant, mock_entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    hass.config.language = "fr"
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    status = state(hass, mock_entry, "nightly-backup", "status")
    assert status.attributes["title"] == "Sauvegarde nocturne"
