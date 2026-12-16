"""Shared fixtures."""

from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronkeeper.const import (
    CONF_INCLUDE,
    CONF_LOCAL_ONLY,
    CONF_PATH,
    CONF_SCAN_INTERVAL,
    CONF_WEBHOOK_SECRET,
    DOMAIN,
    SUBENTRY_REPOSITORY,
)
from tests.common import BACKUP, GPU, REPO_ID, SECRET


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load the integration from custom_components."""
    return


@pytest.fixture
def config_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Use a temporary configuration folder with a folder of scripts in it."""
    hass.config.config_dir = str(tmp_path)
    (tmp_path / "scripts" / "cron").mkdir(parents=True)
    return tmp_path


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    """The Cronkeeper entry, not set up."""
    config_entry = MockConfigEntry(domain=DOMAIN, title="Cronkeeper", data={})
    config_entry.add_to_hass(hass)
    return config_entry


@pytest.fixture
def folder(config_dir: Path) -> Path:
    path = config_dir / "scripts" / "cron"
    (path / "nightly-backup.sh").write_text(BACKUP)
    (path / "gpu-watch.py").write_text(GPU)
    return path


@pytest.fixture
def mock_entry(hass: HomeAssistant, folder: Path) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Cronkeeper",
        data={},
        subentries_data=[
            ConfigSubentryData(
                data={
                    CONF_PATH: str(folder),
                    CONF_INCLUDE: ["*.sh", "*.py"],
                    CONF_SCAN_INTERVAL: 60,
                    CONF_WEBHOOK_SECRET: SECRET,
                    CONF_LOCAL_ONLY: True,
                },
                subentry_id=REPO_ID,
                subentry_type=SUBENTRY_REPOSITORY,
                title="cron",
                unique_id=str(folder),
            )
        ],
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def loaded(
    hass: HomeAssistant, mock_entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> MockConfigEntry:
    await hass.config.async_set_time_zone("Europe/Paris")
    freezer.move_to("2026-12-16 01:00:00+00:00")  # 02:00 in Paris
    assert await async_setup_component(hass, "repairs", {})
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    return mock_entry
