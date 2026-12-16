"""Shared fixtures."""

from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronkeeper.const import DOMAIN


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
