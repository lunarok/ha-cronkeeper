"""Fix flows of repairs: confirm the removal of a script gone from its folder."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.data_entry_flow import FlowResult


class RetiredScriptFlow(RepairsFlow):
    """Confirm that a script removed from its folder can be forgotten."""

    def __init__(self, entry_id: str, script_id: str) -> None:
        """Keep which script."""
        self.entry_id = entry_id
        self.script_id = script_id

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Start with the confirmation."""
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Forget the script and remove its entities once confirmed."""
        if user_input is not None:
            entry = self.hass.config_entries.async_get_entry(self.entry_id)
            if entry is not None and getattr(entry, "runtime_data", None) is not None:
                await entry.runtime_data.manager.async_forget(self.script_id)
            return self.async_create_entry(data={})
        return self.async_show_form(step_id="confirm", data_schema=vol.Schema({}))


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Create the fix flow of a repair."""
    assert data is not None
    return RetiredScriptFlow(data["entry_id"], data["script_id"])
