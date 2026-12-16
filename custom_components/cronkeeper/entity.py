"""Base classes of Cronkeeper entities."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .manager import ScriptManager, Watched, signal_update

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry


def global_device(entry: ConfigEntry) -> DeviceInfo:
    """Return the device of the entities that sum up every script."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        entry_type=DeviceEntryType.SERVICE,
    )


def script_device(entry: ConfigEntry, item: Watched) -> DeviceInfo:
    """Return the device of a script: its host, or else its folder."""
    if item.header.host:
        return DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_host_{item.header.host}")},
            name=item.header.host,
            entry_type=DeviceEntryType.SERVICE,
            via_device=(DOMAIN, entry.entry_id),
        )
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_folder_{item.repository}")},
        name=entry.subentries[item.repository].title,
        entry_type=DeviceEntryType.SERVICE,
        via_device=(DOMAIN, entry.entry_id),
    )


class CronkeeperEntity(Entity):
    """An entity updated by the manager."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, manager: ScriptManager) -> None:
        """Keep the manager."""
        self.manager = manager

    async def async_added_to_hass(self) -> None:
        """Follow the manager's updates."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_update(self.manager.entry.entry_id), self._async_updated
            )
        )

    @callback
    def _async_updated(self) -> None:
        self.async_write_ha_state()


class ScriptEntity(CronkeeperEntity):
    """An entity of one script."""

    def __init__(self, manager: ScriptManager, script_id: str, key: str) -> None:
        """Name the entity after its translation key and the script's title."""
        super().__init__(manager)
        self.script_id = script_id
        entry = manager.entry
        item = manager.scripts[script_id]
        self._attr_translation_key = key
        self._attr_translation_placeholders = {"script": manager.title(item)}
        self._attr_unique_id = f"{entry.entry_id}_{script_id}_{key}"
        self._attr_device_info = script_device(entry, item)

    @property
    def item(self) -> Watched | None:
        """Return the watched script, or None once forgotten."""
        return self.manager.scripts.get(self.script_id)

    @property
    def available(self) -> bool:
        """Return False once the script is forgotten."""
        return self.item is not None
