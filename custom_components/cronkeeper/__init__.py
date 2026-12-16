"""Cronkeeper: health of scheduled jobs and services, inside Home Assistant.

One config entry holds the integration. Each folder of scripts is a
"repository" config subentry; scripts declare their schedule in a normalized
header that the integration reads (see ``header.py``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, SUBENTRY_REPOSITORY
from .coordinator import RepositoryCoordinator
from .services import async_setup_services

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

    type CronkeeperConfigEntry = ConfigEntry[dict[str, RepositoryCoordinator]]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CronkeeperConfigEntry) -> bool:
    """Set up Cronkeeper: read every folder of scripts."""
    coordinators = {
        subentry_id: RepositoryCoordinator(hass, entry, subentry)
        for subentry_id, subentry in entry.subentries.items()
        if subentry.subentry_type == SUBENTRY_REPOSITORY
    }
    for coordinator in coordinators.values():
        # A missing folder is a repair, not a reason to stop the other folders.
        await coordinator.async_refresh()
    entry.runtime_data = coordinators
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CronkeeperConfigEntry) -> bool:
    """Unload the config entry."""
    for coordinator in entry.runtime_data.values():
        await coordinator.async_shutdown()
    return True


async def _async_reload(hass: HomeAssistant, entry: CronkeeperConfigEntry) -> None:
    """Reload when a repository is added, changed or removed."""
    await hass.config_entries.async_reload(entry.entry_id)
