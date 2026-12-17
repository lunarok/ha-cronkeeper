"""Button: check a probe now."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonEntity

from .entity import ProbeEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import CronkeeperConfigEntry
    from .manager import ScriptManager
    from .probe_manager import ProbeManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CronkeeperConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a "check now" button per probe."""
    manager = entry.runtime_data.manager
    probes = entry.runtime_data.probes
    async_add_entities(CheckNowButton(manager, probes, probe_id) for probe_id in probes.probes)


class CheckNowButton(ProbeEntity, ButtonEntity):
    """Check the probe now, without waiting for its interval."""

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str) -> None:
        """Create the button."""
        super().__init__(manager, probes, probe_id, "check_now")

    async def async_press(self) -> None:
        """Run the check."""
        await self.probes.async_check_now([self.probe_id])
