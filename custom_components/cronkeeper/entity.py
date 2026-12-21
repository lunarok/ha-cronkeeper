"""Base classes of Cronkeeper entities."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .header import EntityNames, ResultField, entity_label
from .manager import ScriptManager, Watched, signal_update
from .probe_manager import ProbeManager, WatchedProbe, probe_key

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry


def global_device(entry: ConfigEntry) -> DeviceInfo:
    """Return the device of the entities that sum up every script."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        entry_type=DeviceEntryType.SERVICE,
    )


def host_device(entry: ConfigEntry, host: str) -> DeviceInfo:
    """Return the device of a host: its scripts, and the probes of the same name or group."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_host_{host}")},
        name=host,
        entry_type=DeviceEntryType.SERVICE,
    )


def script_device(entry: ConfigEntry, item: Watched) -> DeviceInfo:
    """Return the device of a script: its host, or else its folder."""
    if item.header.host:
        return host_device(entry, item.header.host)
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_folder_{item.repository}")},
        name=entry.subentries[item.repository].title,
        entry_type=DeviceEntryType.SERVICE,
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


class ResultEntity(ScriptEntity):
    """A sensor or binary sensor of a field of the result, read from the saved fields."""

    _platform_domain = "sensor"

    def __init__(
        self, manager: ScriptManager, script_id: str, field: ResultField, key: str, name_key: str
    ) -> None:
        """Name the entity after the field; suggest its entity id when asked."""
        super().__init__(manager, script_id, key)
        self.field = field
        self._attr_translation_key = name_key
        self._attr_translation_placeholders = {
            **self._attr_translation_placeholders,
            "field": field.name.replace("_", " "),
        }
        header = manager.scripts[script_id].header
        if field.names or header.entity_names is EntityNames.SHORT:
            # A name from the header; a name given in Home Assistant still wins over it.
            self._attr_name = entity_label(header, field, manager.language)
        if field.icon:
            self._attr_icon = field.icon
        if field.object_id:
            # Only a suggestion: once registered, the registry keeps its entity id.
            self.entity_id = f"{self._platform_domain}.{field.object_id}"

    def stored(self) -> dict[str, Any]:
        """Return the saved data of the field (empty before its first value)."""
        item = self.item
        if item is None:
            return {}
        return item.state.fields.get(self.field.name) or {}

    def value(self) -> Any:
        """Return the converted value, or None when unknown or unreadable."""
        data = self.stored()
        if not data or data.get("error"):
            return None
        try:
            return self.field.convert(data.get("value"))
        except ValueError:
            return None

    def base_attributes(self) -> dict[str, Any]:
        """Return the time the value was received and the chosen attributes."""
        data = self.stored()
        attributes: dict[str, Any] = dict(data.get("attrs") or {})
        if data.get("at"):
            attributes["received_at"] = data["at"]
        return attributes


class ProbeEntity(CronkeeperEntity):
    """An entity of one probe."""

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str, key: str):
        """Name the entity after its translation key and the probe's title."""
        super().__init__(manager)
        self.probes = probes
        self.probe_id = probe_id
        entry = manager.entry
        item = probes.probes[probe_id]
        self._attr_translation_key = key
        self._attr_translation_placeholders = {"script": probes.title(item)}
        self._attr_unique_id = f"{entry.entry_id}_{probe_key(probe_id)}_{key}"
        self._attr_device_info = host_device(entry, item.probe.device)

    @property
    def item(self) -> WatchedProbe | None:
        """Return the probe, or None once removed."""
        return self.probes.probes.get(self.probe_id)

    @property
    def available(self) -> bool:
        """Return False once the probe is removed."""
        return self.item is not None
