"""Actions of the integration."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import ATTR_DURATION, DOMAIN
from .notifier import async_report

if TYPE_CHECKING:
    from . import CronkeeperConfigEntry

SERVICE_RELOAD_REPOSITORY = "reload_repository"
SERVICE_PAUSE = "pause"
SERVICE_RESUME = "resume"
SERVICE_ACKNOWLEDGE = "acknowledge"
SERVICE_GET_REPORT = "get_report"
ATTR_TAG = "tag"
ATTR_HOST = "host"

TARGET_SCHEMA = vol.Schema({vol.Required(ATTR_ENTITY_ID): cv.entity_ids}, extra=vol.ALLOW_EXTRA)
REPORT_SCHEMA = vol.Schema({vol.Optional(ATTR_TAG): cv.string, vol.Optional(ATTR_HOST): cv.string})
PAUSE_SCHEMA = TARGET_SCHEMA.extend(
    {vol.Optional(ATTR_DURATION): cv.positive_time_period}, extra=vol.ALLOW_EXTRA
)


def _loaded(hass: HomeAssistant) -> list[CronkeeperConfigEntry]:
    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return entries


def _scripts(hass: HomeAssistant, call: ServiceCall) -> list[tuple[CronkeeperConfigEntry, str]]:
    """Return the (entry, script id) of each entity targeted by the call."""
    entries = {entry.entry_id: entry for entry in _loaded(hass)}
    registry = er.async_get(hass)
    found = []
    for entity_id in call.data[ATTR_ENTITY_ID]:
        entity = registry.async_get(entity_id)
        entry = entries.get(entity.config_entry_id) if entity else None
        script_id = None
        if entity is not None and entry is not None:
            rest = entity.unique_id.removeprefix(f"{entry.entry_id}_")
            script_id, _, key = rest.partition("_")
            if not key or script_id not in entry.runtime_data.manager.scripts:
                script_id = None
        if script_id is None or entry is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_a_script",
                translation_placeholders={"entity_id": entity_id},
            )
        if (entry, script_id) not in found:
            found.append((entry, script_id))
    return found


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions once."""

    async def reload_repository(call: ServiceCall) -> None:
        coordinators = [
            coordinator
            for entry in _loaded(hass)
            for coordinator in entry.runtime_data.coordinators.values()
        ]
        await asyncio.gather(*(c.async_refresh() for c in coordinators))

    async def pause(call: ServiceCall) -> None:
        for entry, script_id in _scripts(hass, call):
            entry.runtime_data.manager.async_pause(script_id, call.data.get(ATTR_DURATION))

    async def resume(call: ServiceCall) -> None:
        for entry, script_id in _scripts(hass, call):
            entry.runtime_data.manager.async_resume(script_id)

    async def acknowledge(call: ServiceCall) -> None:
        for entry, script_id in _scripts(hass, call):
            entry.runtime_data.manager.async_acknowledge(script_id)

    async def get_report(call: ServiceCall) -> ServiceResponse:
        entry = _loaded(hass)[0]
        return await async_report(
            hass, entry.runtime_data.manager, call.data.get(ATTR_TAG), call.data.get(ATTR_HOST)
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_REPORT,
        get_report,
        schema=REPORT_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, SERVICE_RELOAD_REPOSITORY, reload_repository)
    hass.services.async_register(DOMAIN, SERVICE_PAUSE, pause, schema=PAUSE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_RESUME, resume, schema=TARGET_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_ACKNOWLEDGE, acknowledge, schema=TARGET_SCHEMA)
