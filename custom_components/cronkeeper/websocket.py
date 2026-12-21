"""Websocket commands of the card: the overview, and the crontab of the folders."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .views import MAX_HOURS, async_crontabs, find_folders, overview

if TYPE_CHECKING:
    from . import CronkeeperConfigEntry

ERR_NOT_LOADED = "not_loaded"


@callback
def async_setup_websocket(hass: HomeAssistant) -> None:
    """Register the commands."""
    websocket_api.async_register_command(hass, ws_overview)
    websocket_api.async_register_command(hass, ws_crontab)


def _entry(hass: HomeAssistant, entry_id: str | None) -> CronkeeperConfigEntry | None:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED and entry_id in (None, entry.entry_id):
            return entry
    return None


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/overview",
        vol.Optional("entry_id"): str,
        vol.Optional("hours", default=24): vol.All(int, vol.Range(min=1, max=MAX_HOURS)),
    }
)
@callback
def ws_overview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the scripts and probes, their statuses, statistics and recent runs."""
    entry = _entry(hass, msg.get("entry_id"))
    if entry is None:
        connection.send_error(msg["id"], ERR_NOT_LOADED, "Cronkeeper is not loaded")
        return
    connection.send_result(msg["id"], overview(hass, entry, msg["hours"]))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/crontab",
        vol.Optional("entry_id"): str,
        vol.Optional("folder"): str,
    }
)
@websocket_api.async_response
async def ws_crontab(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the crontab of one folder of scripts, or of all of them."""
    entry = _entry(hass, msg.get("entry_id"))
    if entry is None:
        connection.send_error(msg["id"], ERR_NOT_LOADED, "Cronkeeper is not loaded")
        return
    folders = find_folders(entry, msg.get("folder"))
    connection.send_result(msg["id"], {"folders": await async_crontabs(hass, entry, folders)})
