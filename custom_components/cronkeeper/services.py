"""Actions of the integration."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN

if TYPE_CHECKING:
    from .coordinator import RepositoryCoordinator

SERVICE_RELOAD_REPOSITORY = "reload_repository"


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions once."""

    async def reload_repository(call: ServiceCall) -> None:
        entries = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]
        if not entries:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
        coordinators: list[RepositoryCoordinator] = [
            coordinator for entry in entries for coordinator in entry.runtime_data.values()
        ]
        await asyncio.gather(*(c.async_refresh() for c in coordinators))

    hass.services.async_register(DOMAIN, SERVICE_RELOAD_REPOSITORY, reload_repository)
