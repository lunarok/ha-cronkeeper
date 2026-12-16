"""Switch: monitoring of a script (pause and resume, without touching the script)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory

from .entity import ScriptEntity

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
    """Create a monitoring switch per script."""
    manager = entry.runtime_data.manager
    async_add_entities(MonitoringSwitch(manager, script_id) for script_id in manager.scripts)


class MonitoringSwitch(ScriptEntity, SwitchEntity):
    """On while the script is watched; off pauses it until switched on again."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, manager: ScriptManager, script_id: str) -> None:
        """Create the switch."""
        super().__init__(manager, script_id, "monitoring")

    @property
    def is_on(self) -> bool | None:
        """Return True while monitored."""
        return not self.item.state.paused if self.item else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Resume monitoring."""
        self.manager.async_resume(self.script_id)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Pause monitoring, without end."""
        self.manager.async_pause(self.script_id, None)
