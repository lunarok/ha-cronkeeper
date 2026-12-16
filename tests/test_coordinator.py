"""Reading folders inside Home Assistant: repairs and the reload action."""

from pathlib import Path

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronkeeper.const import (
    CONF_INCLUDE,
    CONF_PATH,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    SUBENTRY_REPOSITORY,
)
from custom_components.cronkeeper.diagnostics import async_get_config_entry_diagnostics

GOOD = (
    "#!/bin/sh\n# --- cronkeeper ---\n# id: nightly-backup\n# title: Nightly backup\n"
    "# cron: 0 3 * * * root /opt/nightly-backup.sh\n# --- end ---\n"
)
BAD = GOOD.replace("nightly-backup", "broken").replace("# title", "# grace: soon\n# title")


@pytest.fixture
def folder(config_dir: Path) -> Path:
    path = config_dir / "scripts" / "cron"
    (path / "nightly-backup.sh").write_text(GOOD)
    return path


@pytest.fixture
async def loaded(hass: HomeAssistant, folder: Path) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Cronkeeper",
        data={},
        subentries_data=[
            ConfigSubentryData(
                data={CONF_PATH: str(folder), CONF_INCLUDE: ["*.sh"], CONF_SCAN_INTERVAL: 60},
                subentry_type=SUBENTRY_REPOSITORY,
                title="cron",
                unique_id=str(folder),
            )
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def issues(hass: HomeAssistant) -> list[ir.IssueEntry]:
    return [i for (domain, _), i in ir.async_get(hass).issues.items() if domain == DOMAIN]


async def reload(hass: HomeAssistant) -> None:
    await hass.services.async_call(DOMAIN, "reload_repository", blocking=True)
    await hass.async_block_till_done()


async def test_reads_folder(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    (coordinator,) = loaded.runtime_data.coordinators.values()
    assert list(coordinator.data.scripts) == ["nightly-backup"]
    assert issues(hass) == []


async def test_invalid_header_creates_and_clears_repair(
    hass: HomeAssistant, loaded: MockConfigEntry, folder: Path
) -> None:
    (folder / "broken.sh").write_text(BAD)
    await reload(hass)
    (issue,) = issues(hass)
    assert issue.translation_key == "header_invalid_duration"
    assert issue.translation_placeholders == {
        "folder": "cron",
        "file": "broken.sh",
        "line": "4",
        "field": "grace",
        "value": "soon",
    }
    # The other script is still read.
    (coordinator,) = loaded.runtime_data.coordinators.values()
    assert list(coordinator.data.scripts) == ["nightly-backup"]

    (folder / "broken.sh").write_text(GOOD.replace("nightly-backup", "fixed"))
    await reload(hass)
    assert issues(hass) == []
    assert sorted(coordinator.data.scripts) == ["fixed", "nightly-backup"]


async def test_missing_folder_repair(
    hass: HomeAssistant, loaded: MockConfigEntry, folder: Path
) -> None:
    moved = folder.with_name("moved")
    folder.rename(moved)
    await reload(hass)
    (issue,) = issues(hass)
    assert issue.translation_key == "repository_unreadable"
    (coordinator,) = loaded.runtime_data.coordinators.values()
    assert not coordinator.last_update_success

    moved.rename(folder)
    await reload(hass)
    assert issues(hass) == []
    assert coordinator.last_update_success


async def test_unload_removes_repairs(
    hass: HomeAssistant, loaded: MockConfigEntry, folder: Path
) -> None:
    (folder / "broken.sh").write_text(BAD)
    await reload(hass)
    assert issues(hass)
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert issues(hass) == []


async def test_reload_needs_a_loaded_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "reload_repository", blocking=True)


async def test_diagnostics_lists_scripts(
    hass: HomeAssistant, loaded: MockConfigEntry, folder: Path
) -> None:
    (folder / "broken.sh").write_text(BAD)
    await reload(hass)
    diagnostics = await async_get_config_entry_diagnostics(hass, loaded)
    (repository,) = diagnostics["repositories"].values()
    assert repository["scripts"]["nightly-backup"]["cron"] == ["0 3 * * *"]
    assert repository["problems"] == [
        {
            "file": "broken.sh",
            "line": 4,
            "code": "invalid_duration",
            "field": "grace",
            "warning": False,
        }
    ]
