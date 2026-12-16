"""Cronkeeper: health of scheduled jobs and services, inside Home Assistant.

One config entry holds the integration. Each folder of scripts is a
"repository" config subentry; scripts declare their schedule in a normalized
header (see ``header.py``) and report their runs to a webhook each. The
manager (``manager.py``) keeps their states; the platforms show them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, SUBENTRY_REPOSITORY
from .coordinator import RepositoryCoordinator
from .manager import ScriptManager
from .notifier import Notifier
from .services import async_setup_services

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

PLATFORMS = (Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH)

# Unique id suffixes of the entities that belong to no script.
GLOBAL_KEYS = frozenset({"problems", "late", "all_good", "notifications"})

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass(slots=True)
class CronkeeperData:
    """What a loaded entry holds."""

    manager: ScriptManager
    coordinators: dict[str, RepositoryCoordinator]
    notifier: Notifier


type CronkeeperConfigEntry = ConfigEntry[CronkeeperData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CronkeeperConfigEntry) -> bool:
    """Set up Cronkeeper: restore the scripts, read every folder, then create entities."""
    manager = ScriptManager(hass, entry)
    await manager.async_load()
    coordinators = {
        subentry_id: RepositoryCoordinator(hass, entry, subentry)
        for subentry_id, subentry in entry.subentries.items()
        if subentry.subentry_type == SUBENTRY_REPOSITORY
    }
    for subentry_id, coordinator in coordinators.items():
        # A missing folder is a repair, not a reason to stop the other folders.
        await coordinator.async_refresh()
        if coordinator.last_update_success:
            manager.async_update_repository(subentry_id, coordinator.data)
    notifier = Notifier(hass, entry, manager)
    entry.runtime_data = CronkeeperData(
        manager=manager, coordinators=coordinators, notifier=notifier
    )
    _remove_orphan_entities(hass, entry, manager)
    # Listen before the first evaluation: problems found at start-up are notified.
    notifier.async_start()
    manager.async_start()

    for subentry_id, coordinator in coordinators.items():
        entry.async_on_unload(
            coordinator.async_add_listener(_listener(hass, entry, subentry_id, coordinator))
        )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


def _listener(
    hass: HomeAssistant,
    entry: CronkeeperConfigEntry,
    subentry_id: str,
    coordinator: RepositoryCoordinator,
):
    @callback
    def updated() -> None:
        if not coordinator.last_update_success or coordinator.data is None:
            return
        if entry.runtime_data.manager.async_update_repository(subentry_id, coordinator.data):
            hass.config_entries.async_schedule_reload(entry.entry_id)

    return updated


@callback
def _remove_orphan_entities(
    hass: HomeAssistant, entry: CronkeeperConfigEntry, manager: ScriptManager
) -> None:
    """Remove the entities of scripts whose folder was removed from the integration."""
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_"
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        rest = entity.unique_id.removeprefix(prefix)
        script_id, _, key = rest.partition("_")
        if rest not in GLOBAL_KEYS and key and script_id not in manager.scripts:
            registry.async_remove(entity.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: CronkeeperConfigEntry) -> bool:
    """Unload the config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.notifier.async_stop()
        for coordinator in entry.runtime_data.coordinators.values():
            await coordinator.async_shutdown()
        await entry.runtime_data.manager.async_stop()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: CronkeeperConfigEntry) -> None:
    """Reload when a repository is added, changed or removed."""
    await hass.config_entries.async_reload(entry.entry_id)
