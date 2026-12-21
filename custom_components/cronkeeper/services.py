"""Actions of the integration.

``pause``, ``resume`` and ``acknowledge`` target entities of scripts or probes,
or whole devices (a host: all its scripts and probes) or areas.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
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
from homeassistant.helpers import target as target_helpers

from .adopt import async_adopt_entities, async_adopt_entity
from .const import ATTR_DURATION, DOMAIN, PROBE_KEY_PREFIX
from .crontab import LAYOUTS, SYSTEM
from .notifier import async_report
from .views import async_crontabs, find_folders

if TYPE_CHECKING:
    from . import CronkeeperConfigEntry

SERVICE_RELOAD_REPOSITORY = "reload_repository"
SERVICE_PAUSE = "pause"
SERVICE_RESUME = "resume"
SERVICE_ACKNOWLEDGE = "acknowledge"
SERVICE_GET_REPORT = "get_report"
SERVICE_CHECK_NOW = "check_now"
SERVICE_ADOPT_ENTITY = "adopt_entity"
SERVICE_GET_CRONTAB = "get_crontab"
ATTR_FOLDER = "folder"
ATTR_LAYOUT = "layout"
ATTR_SOURCE = "source"
ATTR_TARGET = "target"
ATTR_PAIRS = "pairs"
ATTR_TAG = "tag"
ATTR_HOST = "host"

TARGET_SCHEMA = vol.Schema(cv.ENTITY_SERVICE_FIELDS, extra=vol.ALLOW_EXTRA)
REPORT_SCHEMA = vol.Schema({vol.Optional(ATTR_TAG): cv.string, vol.Optional(ATTR_HOST): cv.string})
PAUSE_SCHEMA = TARGET_SCHEMA.extend(
    {vol.Optional(ATTR_DURATION): cv.positive_time_period}, extra=vol.ALLOW_EXTRA
)
CRONTAB_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_FOLDER): cv.string,
        vol.Optional(ATTR_LAYOUT, default=SYSTEM): vol.In(LAYOUTS),
    }
)
CHECK_NOW_SCHEMA = TARGET_SCHEMA.extend({vol.Optional(ATTR_TAG): cv.string})
PAIR_SCHEMA = vol.Schema(
    {vol.Required(ATTR_SOURCE): cv.entity_id, vol.Required(ATTR_TARGET): cv.entity_id}
)
ADOPT_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Inclusive(ATTR_SOURCE, "pair"): cv.entity_id,
            vol.Inclusive(ATTR_TARGET, "pair"): cv.entity_id,
            vol.Optional(ATTR_PAIRS): vol.All(cv.ensure_list, [PAIR_SCHEMA], vol.Length(1)),
        }
    ),
    cv.has_at_least_one_key(ATTR_SOURCE, ATTR_PAIRS),
    cv.has_at_most_one_key(ATTR_SOURCE, ATTR_PAIRS),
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


def _not_ours(entity_id: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="not_a_script",
        translation_placeholders={"entity_id": entity_id},
    )


def _targets(
    hass: HomeAssistant, call: ServiceCall, *, required: bool = True
) -> list[tuple[CronkeeperConfigEntry, str]]:
    """Return the (entry, key) of each script or probe targeted by the call.

    An entity named explicitly must belong to a script or a probe. Devices and
    areas stand for the scripts and probes they hold; their other entities are
    skipped.
    """
    entries = {entry.entry_id: entry for entry in _loaded(hass)}
    selected = target_helpers.async_extract_referenced_entity_ids(
        hass, target_helpers.TargetSelection(call.data)
    )
    registry = er.async_get(hass)
    found: list[tuple[CronkeeperConfigEntry, str]] = []
    for entity_id in sorted(selected.referenced | selected.indirectly_referenced):
        entity = registry.async_get(entity_id)
        entry = entries.get(entity.config_entry_id) if entity else None
        key = None
        if entity is not None and entry is not None:
            rest = entity.unique_id.removeprefix(f"{entry.entry_id}_")
            owner, _, suffix = rest.partition("_")
            if suffix and entry.runtime_data.hub.get(owner) is not None:
                key = owner
        if key is None or entry is None:
            if entity_id in selected.referenced:
                raise _not_ours(entity_id)
            continue
        if (entry, key) not in found:
            found.append((entry, key))
    if required and not found:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_target")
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
        for entry, key in _targets(hass, call):
            entry.runtime_data.hub.async_pause(key, call.data.get(ATTR_DURATION))

    async def resume(call: ServiceCall) -> None:
        for entry, key in _targets(hass, call):
            entry.runtime_data.hub.async_resume(key)

    async def acknowledge(call: ServiceCall) -> None:
        for entry, key in _targets(hass, call):
            entry.runtime_data.hub.async_acknowledge(key)

    async def check_now(call: ServiceCall) -> None:
        targets = _targets(hass, call, required=False)
        tag = call.data.get(ATTR_TAG)
        for entry in _loaded(hass):
            probes = entry.runtime_data.probes
            if targets:
                chosen = [
                    key.removeprefix(PROBE_KEY_PREFIX)
                    for target_entry, key in targets
                    if target_entry is entry and key.startswith(PROBE_KEY_PREFIX)
                ]
                if not chosen:
                    raise ServiceValidationError(
                        translation_domain=DOMAIN, translation_key="no_probe"
                    )
            else:
                chosen = [
                    pid for pid, item in probes.probes.items() if tag is None or tag in item.tags
                ]
            await probes.async_check_now(chosen)

    async def get_report(call: ServiceCall) -> ServiceResponse:
        entry = _loaded(hass)[0]
        return await async_report(
            hass, entry.runtime_data.hub, call.data.get(ATTR_TAG), call.data.get(ATTR_HOST)
        )

    async def get_crontab(call: ServiceCall) -> ServiceResponse:
        entry = _loaded(hass)[0]
        folder = call.data.get(ATTR_FOLDER)
        folders = find_folders(entry, folder)
        if folder is not None and not folders:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="no_folder",
                translation_placeholders={"folder": folder},
            )
        layout = call.data[ATTR_LAYOUT]
        crontabs = await async_crontabs(hass, entry, folders)
        for crontab in crontabs:
            crontab["text"] = crontab["text"][layout]
        return {
            "layout": layout,
            "folders": crontabs,
            "text": "\n".join(crontab["text"] for crontab in crontabs),
        }

    async def adopt_entity(call: ServiceCall) -> ServiceResponse:
        _loaded(hass)
        if ATTR_PAIRS not in call.data:
            entity_id = await async_adopt_entity(
                hass, call.data[ATTR_SOURCE], call.data[ATTR_TARGET]
            )
            return {"entity_id": entity_id}
        pairs = [(pair[ATTR_SOURCE], pair[ATTR_TARGET]) for pair in call.data[ATTR_PAIRS]]
        results = await async_adopt_entities(hass, pairs)
        refused = [result for result in results if result["result"] != "ok"]
        if refused and not call.return_response:
            # Nobody reads the response: the refusals must show (the others are done).
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="adopt_some_refused",
                translation_placeholders={
                    "refused": str(len(refused)),
                    "total": str(len(results)),
                    "details": "; ".join(f"{r['source']}: {r['reason']}" for r in refused),
                },
            )
        return {
            "adopted": len(results) - len(refused),
            "refused": len(refused),
            "results": results,
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_ADOPT_ENTITY,
        adopt_entity,
        schema=ADOPT_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_REPORT,
        get_report,
        schema=REPORT_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_CRONTAB,
        get_crontab,
        schema=CRONTAB_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, SERVICE_RELOAD_REPOSITORY, reload_repository)
    hass.services.async_register(DOMAIN, SERVICE_PAUSE, pause, schema=PAUSE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_RESUME, resume, schema=TARGET_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_ACKNOWLEDGE, acknowledge, schema=TARGET_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CHECK_NOW, check_now, schema=CHECK_NOW_SCHEMA)
