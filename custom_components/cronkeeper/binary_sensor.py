"""Binary sensors: a problem per script, and "all good" for everything."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import CronkeeperEntity, ScriptEntity, global_device

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import CronkeeperConfigEntry
    from .manager import ScriptManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CronkeeperConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the binary sensors."""
    manager = entry.runtime_data.manager
    async_add_entities(
        [AllGoodSensor(manager)]
        + [ProblemSensor(manager, script_id) for script_id in manager.scripts]
    )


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


class AllGoodSensor(CronkeeperEntity, BinarySensorEntity):
    """On when no script has a problem."""

    _attr_translation_key = "all_good"

    def __init__(self, manager: ScriptManager) -> None:
        """Create the sensor."""
        super().__init__(manager)
        self._attr_unique_id = f"{manager.entry.entry_id}_all_good"
        self._attr_device_info = global_device(manager.entry)

    @property
    def is_on(self) -> bool:
        """Return True when nothing is wrong."""
        return not self.manager.problems()
