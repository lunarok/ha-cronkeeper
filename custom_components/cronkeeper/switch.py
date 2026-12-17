"""Switches: monitoring of a script or a probe (pause and resume), and notifications."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF, EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity

from .entity import CronkeeperEntity, ProbeEntity, ScriptEntity, global_device

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import CronkeeperConfigEntry
    from .manager import ScriptManager
    from .notifier import Notifier
    from .probe_manager import ProbeManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CronkeeperConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a monitoring switch per script."""
    manager = entry.runtime_data.manager
    probes = entry.runtime_data.probes
    async_add_entities(
        [NotificationsSwitch(manager, entry.runtime_data.notifier)]
        + [MonitoringSwitch(manager, script_id) for script_id in manager.scripts]
        + [ProbeMonitoringSwitch(manager, probes, probe_id) for probe_id in probes.probes]
    )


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


class ProbeMonitoringSwitch(ProbeEntity, SwitchEntity):
    """On while the probe is checked; off pauses it until switched on again."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str) -> None:
        """Create the switch."""
        super().__init__(manager, probes, probe_id, "monitoring")

    @property
    def is_on(self) -> bool | None:
        """Return True while checked."""
        return not self.item.state.paused if self.item else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Resume the probe."""
        self.probes.async_resume(self.probe_id)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Pause the probe, without end."""
        self.probes.async_pause(self.probe_id, None)


class NotificationsSwitch(CronkeeperEntity, SwitchEntity, RestoreEntity):
    """Turn every Cronkeeper notification off (entities and events go on)."""

    _attr_translation_key = "notifications"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, manager: ScriptManager, notifier: Notifier) -> None:
        """Create the switch."""
        super().__init__(manager)
        self.notifier = notifier
        self._attr_unique_id = f"{manager.entry.entry_id}_notifications"
        self._attr_device_info = global_device(manager.entry)

    async def async_added_to_hass(self) -> None:
        """Restore the last choice."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None:
            self.notifier.enabled = last.state != STATE_OFF

    @property
    def is_on(self) -> bool:
        """Return True when notifications are sent."""
        return self.notifier.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Send notifications."""
        self.notifier.enabled = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop sending notifications."""
        self.notifier.enabled = False
        self.async_write_ha_state()
