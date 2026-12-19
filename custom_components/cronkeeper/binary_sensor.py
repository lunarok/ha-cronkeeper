"""Binary sensors: a problem per script and probe, silent hosts, heartbeat, "all good"."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import (
    CronkeeperEntity,
    ProbeEntity,
    ResultEntity,
    ScriptEntity,
    global_device,
    host_device,
)
from .manager import host_key, hosts_of

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import CronkeeperConfigEntry
    from .header import ResultField
    from .heartbeat import Heartbeat
    from .hub import Hub
    from .manager import ScriptManager
    from .probe_manager import ProbeManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CronkeeperConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the binary sensors."""
    data = entry.runtime_data
    manager = data.manager
    entities: list[BinarySensorEntity] = [AllGoodSensor(manager, data.hub)]
    entities += [ProblemSensor(manager, script_id) for script_id in manager.scripts]
    entities += [
        ResultBinarySensor(manager, script_id, spec)
        for script_id, item in manager.scripts.items()
        for spec in item.header.binary_fields
    ]
    entities += [ProbeProblemSensor(manager, data.probes, pid) for pid in data.probes.probes]
    entities += [HostSilentSensor(manager, host) for host in hosts_of(manager.scripts)]
    if data.heartbeat is not None:
        entities.append(HeartbeatSensor(manager, data.heartbeat))
    async_add_entities(entities)


class ProblemSensor(ScriptEntity, BinarySensorEntity):
    """On while the script is late, failed, partial or too long."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, manager: ScriptManager, script_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, script_id, "problem")

    @property
    def is_on(self) -> bool | None:
        """Return True on a problem."""
        return self.item.is_problem if self.item else None


class ResultBinarySensor(ResultEntity, BinarySensorEntity):
    """A binary sensor of ``result.binary``: a boolean of the result, or a condition."""

    _platform_domain = "binary_sensor"

    def __init__(self, manager: ScriptManager, script_id: str, field: ResultField) -> None:
        """Create the binary sensor of a field."""
        super().__init__(manager, script_id, field, f"binary_{field.name}", "result_binary")
        if field.device_class is not None:
            self._attr_device_class = BinarySensorDeviceClass(field.device_class)

    @property
    def is_on(self) -> bool | None:
        """Return the value from the last report."""
        return self.value()

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return when the value was received and the chosen attributes."""
        return self.base_attributes() or None


class ProbeProblemSensor(ProbeEntity, BinarySensorEntity):
    """On while the probe is down."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, probes, probe_id, "problem")

    @property
    def is_on(self) -> bool | None:
        """Return True while down."""
        return self.item.is_problem if self.item else None


class HostSilentSensor(CronkeeperEntity, BinarySensorEntity):
    """On while every recent script of a host missed its run: the host is likely down."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "host_silent"

    def __init__(self, manager: ScriptManager, host: str) -> None:
        """Create the sensor of a host."""
        super().__init__(manager)
        self.host = host
        self._attr_unique_id = f"{manager.entry.entry_id}_{host_key(host)}_silent"
        self._attr_device_info = host_device(manager.entry, host)

    @property
    def is_on(self) -> bool:
        """Return True while the host is silent."""
        return self.host in self.manager.silent_hosts

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the late scripts of the host."""
        return {"late": self.manager.silent_hosts.get(self.host, [])}


class AllGoodSensor(CronkeeperEntity, BinarySensorEntity):
    """On when no script or probe has a problem."""

    _attr_translation_key = "all_good"

    def __init__(self, manager: ScriptManager, hub: Hub) -> None:
        """Create the sensor."""
        super().__init__(manager)
        self.hub = hub
        self._attr_unique_id = f"{manager.entry.entry_id}_all_good"
        self._attr_device_info = global_device(manager.entry)

    @property
    def is_on(self) -> bool:
        """Return True when nothing is wrong."""
        return not self.hub.problems()


class HeartbeatSensor(CronkeeperEntity, BinarySensorEntity):
    """On while the outgoing heartbeat gets through."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "heartbeat"

    def __init__(self, manager: ScriptManager, heartbeat: Heartbeat) -> None:
        """Create the sensor."""
        super().__init__(manager)
        self.heartbeat = heartbeat
        self._attr_unique_id = f"{manager.entry.entry_id}_heartbeat"
        self._attr_device_info = global_device(manager.entry)

    @property
    def is_on(self) -> bool | None:
        """Return True when the last call succeeded."""
        return self.heartbeat.ok

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return when it was last sent, and the last error (never the URL)."""
        return {
            "last_ping": _iso(self.heartbeat.last_ping),
            "last_success": _iso(self.heartbeat.last_success),
            "last_error": self.heartbeat.last_error,
        }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
