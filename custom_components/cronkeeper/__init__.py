"""Cronkeeper: health of scheduled jobs and services, inside Home Assistant.

One config entry holds the integration. Each folder of scripts is a
"repository" config subentry; scripts declare their schedule in a normalized
header (see ``header.py``) and report their runs to a webhook each. The
manager (``manager.py``) keeps their states. Active probes are "probe"
subentries, or entries of a ``cronkeeper.yaml`` file in a folder of scripts;
``probe_manager.py`` checks them. The hub (``hub.py``) puts both together for
notifications, the report and the totals; the platforms show them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import async_get_integration

from .const import (
    CONF_HEARTBEAT_INTERVAL,
    CONF_HEARTBEAT_URL,
    DEFAULT_HEARTBEAT_INTERVAL_MIN,
    DOMAIN,
    SUBENTRY_REPOSITORY,
)
from .coordinator import RepositoryCoordinator
from .heartbeat import Heartbeat
from .hub import Hub
from .manager import ScriptManager, host_key, hosts_of
from .notifier import Notifier
from .probe_manager import ProbeManager
from .services import async_setup_services
from .websocket import async_setup_websocket

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)

PLATFORMS = (Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR, Platform.SWITCH)

# Unique id suffixes of the entities that belong to no script.
GLOBAL_KEYS = frozenset(
    {"problems", "late", "probes_down", "all_good", "notifications", "heartbeat"}
)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# The card, served by Home Assistant and loaded on every dashboard.
CARD_URL = f"/{DOMAIN}/cronkeeper-card.js"
CARD_FILE = Path(__file__).parent / "frontend" / "cronkeeper-card.js"


@dataclass(slots=True)
class CronkeeperData:
    """What a loaded entry holds."""

    manager: ScriptManager
    coordinators: dict[str, RepositoryCoordinator]
    notifier: Notifier
    probes: ProbeManager
    hub: Hub
    heartbeat: Heartbeat | None = None


type CronkeeperConfigEntry = ConfigEntry[CronkeeperData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, the websocket commands and the card."""
    async_setup_services(hass)
    async_setup_websocket(hass)
    await async_register_card(hass)
    return True


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the card and load it on every dashboard (no resource to add by hand).

    The version in its address makes browsers fetch it again after an update.
    """
    if hass.http is None or "frontend" not in hass.config.components:
        return
    integration = await async_get_integration(hass, DOMAIN)
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_URL, str(CARD_FILE), cache_headers=True)]
        )
    except RuntimeError:
        _LOGGER.debug("The card is already served")  # Integration set up again.
    add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")


async def async_setup_entry(hass: HomeAssistant, entry: CronkeeperConfigEntry) -> bool:
    """Set up Cronkeeper: restore the scripts, read every folder, then create entities."""
    manager = ScriptManager(hass, entry)
    await manager.async_load()
    probes = ProbeManager(hass, entry)
    await probes.async_load()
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
            probes.async_update_file(subentry_id, coordinator.data)
    hub = Hub(hass, manager, probes)
    notifier = Notifier(hass, entry, hub)
    heartbeat = None
    if url := entry.options.get(CONF_HEARTBEAT_URL):
        minutes = entry.options.get(CONF_HEARTBEAT_INTERVAL, DEFAULT_HEARTBEAT_INTERVAL_MIN)
        heartbeat = Heartbeat(hass, entry, url, timedelta(minutes=int(minutes)))
    entry.runtime_data = CronkeeperData(
        manager=manager,
        coordinators=coordinators,
        notifier=notifier,
        probes=probes,
        hub=hub,
        heartbeat=heartbeat,
    )
    _remove_orphan_entities(hass, entry, hub)
    # Listen before the first evaluation: problems found at start-up are notified.
    notifier.async_start()
    manager.async_start()
    probes.async_start()
    if heartbeat is not None:
        heartbeat.async_start()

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
        data = entry.runtime_data
        scripts_changed = data.manager.async_update_repository(subentry_id, coordinator.data)
        probes_changed = data.probes.async_update_file(subentry_id, coordinator.data)
        if scripts_changed or probes_changed:
            hass.config_entries.async_schedule_reload(entry.entry_id)

    return updated


@callback
def _remove_orphan_entities(hass: HomeAssistant, entry: CronkeeperConfigEntry, hub: Hub) -> None:
    """Remove the entities of scripts, probes and hosts no longer watched.

    Scripts removed from their folder stay until confirmed (repair); this only
    removes those of folders removed from the integration, and removed probes.
    """
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_"
    owners = set(hub.items())
    owners.update(host_key(host) for host in hosts_of(hub.scripts.scripts))
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        rest = entity.unique_id.removeprefix(prefix)
        owner, _, key = rest.partition("_")
        if rest not in GLOBAL_KEYS and key and owner not in owners:
            registry.async_remove(entity.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: CronkeeperConfigEntry) -> bool:
    """Unload the config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        entry.runtime_data.notifier.async_stop()
        if entry.runtime_data.heartbeat is not None:
            entry.runtime_data.heartbeat.async_stop()
        await entry.runtime_data.probes.async_stop()
        for coordinator in entry.runtime_data.coordinators.values():
            await coordinator.async_shutdown()
        await entry.runtime_data.manager.async_stop()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: CronkeeperConfigEntry) -> None:
    """Reload when a subentry or the options change."""
    await hass.config_entries.async_reload(entry.entry_id)
