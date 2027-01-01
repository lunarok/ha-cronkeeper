"""Logbook: one line per restart of a host."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.components.logbook import (
    LOGBOOK_ENTRY_ICON,
    LOGBOOK_ENTRY_MESSAGE,
    LOGBOOK_ENTRY_NAME,
)
from homeassistant.core import callback
from homeassistant.helpers.translation import async_get_cached_translations
from homeassistant.util import dt as dt_util

from .const import DOMAIN, EVENT_HOST_RESTARTED

if TYPE_CHECKING:
    from homeassistant.core import Event, HomeAssistant

KEY = f"component.{DOMAIN}.exceptions.text_host_restarted.message"


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[[str, str, Callable[[Event], dict[str, Any]]], None],
) -> None:
    """Describe the events of Cronkeeper worth a line."""

    @callback
    def host_restarted(event: Event) -> dict[str, Any]:
        def clock(key: str) -> str:
            moment = dt_util.parse_datetime(event.data[key], raise_on_error=True)
            return dt_util.as_local(moment).strftime("%H:%M")

        language = hass.config.language or "en"
        texts = async_get_cached_translations(hass, language, "exceptions", DOMAIN)
        message = texts.get(KEY, KEY).format(
            host=event.data["host"], time=clock("started"), until=clock("excused_until")
        )
        return {
            LOGBOOK_ENTRY_NAME: "Cronkeeper",
            LOGBOOK_ENTRY_MESSAGE: message,
            LOGBOOK_ENTRY_ICON: "mdi:restart",
        }

    async_describe_event(DOMAIN, EVENT_HOST_RESTARTED, host_restarted)
