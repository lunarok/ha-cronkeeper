"""Long statistics of scripts, the card's websocket commands, the crontab action, the card."""

import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.cronkeeper import CARD_FILE, CARD_URL, async_register_card
from custom_components.cronkeeper.const import DOMAIN
from custom_components.cronkeeper.state import Event, Signal
from tests.common import state

ROOT = Path(__file__).parents[1]


def receive(entry: MockConfigEntry, script_id: str, event: Event, **values) -> None:
    signal = Signal(event=event, at=dt_util.utcnow(), **values)
    entry.runtime_data.manager.async_receive(script_id, signal)


async def later(hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: str) -> None:
    freezer.move_to(when)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_success_rate_counts_missed_runs(
    hass: HomeAssistant, loaded: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    # Due at 03:00 Paris (02:00 UTC) every day, grace 30 minutes.
    await later(hass, freezer, "2026-12-16 02:01:00+00:00")
    receive(loaded, "nightly-backup", Event.OK, duration=100.0)
    await later(hass, freezer, "2026-12-17 02:02:00+00:00")
    receive(loaded, "nightly-backup", Event.FAIL, duration=300.0)
    # No run on the 18th nor on the 19th: late from the 18th.
    await later(hass, freezer, "2026-12-18 02:31:00+00:00")
    assert state(hass, loaded, "nightly-backup", "status").state == "late"
    await later(hass, freezer, "2026-12-19 02:40:00+00:00")
    await later(hass, freezer, "2026-12-19 02:45:00+00:00")  # Sensors poll every 5 minutes.
    rate = state(hass, loaded, "nightly-backup", "success_rate")
    # 1 success out of 1 + 1 failure + 2 missed (18th and 19th, a period going on).
    assert float(rate.state) == 25.0
    assert rate.attributes["missed"] == 2
    assert rate.attributes["runs"] == 2
    assert rate.attributes["since"] == "2026-12-16"

    # The script comes back: the period ends; the run due today is not missed.
    await later(hass, freezer, "2026-12-20 02:05:00+00:00")
    receive(loaded, "nightly-backup", Event.OK, duration=200.0)
    await hass.async_block_till_done()
    history = loaded.runtime_data.manager.scripts["nightly-backup"].history
    assert history.open_period is None
    (period,) = history.periods
    assert period[2] == "missed"
    await later(hass, freezer, "2026-12-20 02:10:00+00:00")
    rate = state(hass, loaded, "nightly-backup", "success_rate")
    assert rate.attributes["missed"] == 2
    assert float(rate.state) == 40.0  # 2 out of 5.
    average = state(hass, loaded, "nightly-backup", "average_duration")
    assert float(average.state) == 200.0
    assert average.attributes["max"] == 300.0


async def test_history_survives_a_restart(
    hass: HomeAssistant, loaded: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    await later(hass, freezer, "2026-12-16 02:01:00+00:00")
    receive(loaded, "nightly-backup", Event.OK, duration=100.0)
    await hass.config_entries.async_reload(loaded.entry_id)
    await hass.async_block_till_done()
    history = loaded.runtime_data.manager.scripts["nightly-backup"].history
    assert [run[2] for run in history.runs] == ["ok"]


async def test_overview(
    hass: HomeAssistant, loaded: MockConfigEntry, hass_ws_client, freezer
) -> None:
    client = await hass_ws_client(hass)  # Before moving on: its token lasts 30 minutes.
    freezer.move_to("2026-12-16 01:10:00+00:00")
    receive(loaded, "nightly-backup", Event.OK, duration=60.0)
    await client.send_json_auto_id({"type": "cronkeeper/overview", "hours": 24})
    response = await client.receive_json()
    assert response["success"], response
    result = response["result"]
    assert result["entry_id"] == loaded.entry_id
    assert result["folders"] == [{"id": "repo1", "title": "cron", "scripts": 2}]
    items = {item["key"]: item for item in result["items"]}
    backup = items["nightly-backup"]
    assert backup["title"] == "Nightly backup"
    assert backup["status"] == "ok"  # Ran before its due time: fine.
    assert backup["host"] == "backup-host"
    assert backup["entity_id"] == "sensor.backup_host_nightly_backup_status"
    assert backup["stats"]["rate"] == 100.0
    assert backup["runs"] == [[dt_util.utcnow().timestamp(), 60.0, "ok"]]
    assert backup["folder_title"] == "cron"
    assert items["gpu-watch"]["status"] == "unknown"

    # Every key the card reads is there.
    card = CARD_FILE.read_text(encoding="utf-8")
    for key in set(re.findall(r"\bitem\.([a-z_]+)", card)):
        assert key in backup, key
    for key in set(re.findall(r"\bstats\.([a-z_]+)", card)):
        assert key in backup["stats"], key

    await client.send_json_auto_id({"type": "cronkeeper/overview", "entry_id": "nope"})
    response = await client.receive_json()
    assert response["error"]["code"] == "not_loaded"


async def test_crontab_command_and_action(
    hass: HomeAssistant, loaded: MockConfigEntry, hass_ws_client
) -> None:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "cronkeeper/crontab", "folder": "cron"})
    response = await client.receive_json()
    assert response["success"], response
    (folder,) = response["result"]["folders"]
    assert folder["id"] == "repo1"
    assert folder["scripts"] == 2
    system = folder["text"]["system"]
    assert "0 3 * * * root /opt/nightly-backup.sh\n" in system
    assert "# Nightly backup (nightly-backup.sh)\n" in system
    assert "# ===== Host backup-host =====\n" in system
    assert "No cron line: expected every 5m." in system
    assert "0 3 * * * /opt/nightly-backup.sh\n" in folder["text"]["user"]

    result = await hass.services.async_call(
        DOMAIN, "get_crontab", {"layout": "user"}, blocking=True, return_response=True
    )
    assert result["layout"] == "user"
    assert "# --- crontab of root (crontab -u root -e) ---\n" in result["text"]
    assert result["folders"][0]["text"] == result["text"]
    assert result["folders"][0]["lines"][0]["script_id"] == "gpu-watch"
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "get_crontab", {"folder": "elsewhere"}, blocking=True, return_response=True
        )


async def test_crontab_in_french(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    hass.config.language = "fr"
    result = await hass.services.async_call(
        DOMAIN, "get_crontab", {"folder": "repo1"}, blocking=True, return_response=True
    )
    assert "# ===== Hôte backup-host =====" in result["text"]


async def test_card_is_served_and_loaded(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "http", {})
    hass.config.components.add("frontend")
    added = []
    with (
        patch(
            "custom_components.cronkeeper.add_extra_js_url",
            side_effect=lambda _hass, url: added.append(url),
        ),
        patch.object(hass.http, "async_register_static_paths", AsyncMock()) as register,
    ):
        await async_register_card(hass)
    version = json.loads((CARD_FILE.parent.parent / "manifest.json").read_text())["version"]
    assert added == [f"{CARD_URL}?v={version}"]
    (config,) = register.call_args.args[0]
    assert config.url_path == CARD_URL
    assert Path(config.path) == CARD_FILE


async def test_card_not_loaded_without_frontend(hass: HomeAssistant) -> None:
    with patch("custom_components.cronkeeper.add_extra_js_url") as add:
        await async_register_card(hass)
    add.assert_not_called()


def card_strings() -> dict:
    card = CARD_FILE.read_text(encoding="utf-8")
    block = card.split("/* i18n:start */", 1)[1].split("/* i18n:end */", 1)[0]
    return json.loads(block)


def test_card_texts_in_both_languages():
    strings = card_strings()
    assert set(strings) == {"en", "fr"}
    assert set(strings["en"]) == set(strings["fr"])
    placeholder = re.compile(r"\{[a-z_]+\}")
    for key, text in strings["en"].items():
        assert text and strings["fr"][key], key
        assert set(placeholder.findall(text)) == set(placeholder.findall(strings["fr"][key])), key
    # Every text the card asks for exists.
    card = CARD_FILE.read_text(encoding="utf-8")
    used = set(re.findall(r"""_t\(\s*["']([a-z0-9_]+)["']""", card))
    used |= set(re.findall(r"""translate\(lang, ["']([a-z0-9_]+)["']\)""", card))
    assert used - set(strings["en"]) == set()
    # Keys built at run time.
    for prefix, values in (
        (
            "status_",
            [
                "ok",
                "running",
                "late",
                "failed",
                "partial",
                "too_long",
                "paused",
                "retired",
                "unknown",
                "down",
            ],
        ),
        ("outcome_", ["ok", "partial", "failure", "skipped"]),
        ("group_", ["host", "tag", "folder", "none"]),
        ("period_", ["24h", "7d"]),
        ("layout_", ["system", "user"]),
        (
            "editor_",
            [
                "title",
                "entry",
                "group_by",
                "period",
                "problems_only",
                "show_probes",
                "show_timeline",
                "show_stats",
            ],
        ),
    ):
        for value in values:
            assert f"{prefix}{value}" in strings["en"], prefix + value


def test_card_version_matches_manifest():
    version = json.loads((CARD_FILE.parent.parent / "manifest.json").read_text())["version"]
    assert f'const CARD_VERSION = "{version}";' in CARD_FILE.read_text(encoding="utf-8")
