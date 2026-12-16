"""Setup, unload and diagnostics."""

from homeassistant.config_entries import ConfigEntryState, ConfigSubentryData
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronkeeper.const import (
    CONF_INCLUDE,
    CONF_PATH,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    SUBENTRY_REPOSITORY,
)
from custom_components.cronkeeper.diagnostics import async_get_config_entry_diagnostics


async def test_setup_and_unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_diagnostics_masks_secrets(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Cronkeeper",
        data={},
        subentries_data=[
            ConfigSubentryData(
                data={
                    CONF_PATH: "/config/scripts",
                    CONF_INCLUDE: ["*.sh"],
                    CONF_SCAN_INTERVAL: 60,
                    "webhook_secret": "do-not-show",
                },
                subentry_type=SUBENTRY_REPOSITORY,
                title="scripts",
                unique_id="/config/scripts",
            )
        ],
    )
    entry.add_to_hass(hass)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    (repository,) = diagnostics["repositories"].values()
    assert repository["data"]["webhook_secret"] == "**REDACTED**"
    assert repository["data"][CONF_PATH] == "/config/scripts"
