"""Give a Cronkeeper entity the entity id of an older entity, to keep its history.

History and long-term statistics of Home Assistant follow the entity id. When a
template sensor fed by a webhook is replaced by a result field of Cronkeeper,
the new entity can take over the id of the old one:

1. the old entity must not be provided any more (removed from the configuration,
   or orphaned: its state, if any, is only restored);
2. its unit and statistic type must match the Cronkeeper entity, so that the
   statistics go on in the same unit and of the same kind;
3. the old entity is removed from the entity registry, and the Cronkeeper
   entity is renamed to its entity id.

The recorder keeps the history of the old entity id; the renamed entity writes
its new states and statistics after it. Dashboards and automations that use the
entity id go on working.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

MEAN_STATE_CLASSES = frozenset({"measurement", "measurement_angle"})
SUM_STATE_CLASSES = frozenset({"total", "total_increasing"})


def _refuse(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders
    )


async def _statistics_of(hass: HomeAssistant, entity_id: str) -> dict[str, Any] | None:
    """Return the statistics metadata of an entity id, or None (no recorder, no statistics)."""
    if "recorder" not in hass.config.components:
        return None
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415
    from homeassistant.components.recorder.statistics import get_metadata  # noqa: PLC0415

    found = await get_instance(hass).async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids={entity_id})
    )
    if entity_id not in found:
        return None
    return dict(found[entity_id][1])


def compatibility_problem(
    source_unit: str | None,
    source_statistics: dict[str, Any] | None,
    target_unit: str | None,
    target_state_class: str | None,
) -> str | None:
    """Return why the target cannot take over the source, or None when it can."""
    if source_statistics is not None:
        unit = source_statistics.get("unit_of_measurement")
        if unit != target_unit:
            return f"unit {unit or '-'} ≠ {target_unit or '-'}"
        has_sum = bool(source_statistics.get("has_sum"))
        has_mean = bool(source_statistics.get("mean_type") or source_statistics.get("has_mean"))
        if has_sum and target_state_class not in SUM_STATE_CLASSES:
            return f"statistics: total ≠ {target_state_class or '-'}"
        if has_mean and target_state_class not in MEAN_STATE_CLASSES:
            return f"statistics: measurement ≠ {target_state_class or '-'}"
        return None
    if source_unit is not None and source_unit != target_unit:
        return f"unit {source_unit} ≠ {target_unit or '-'}"
    return None


async def async_adopt_entity(hass: HomeAssistant, source: str, target: str) -> str:
    """Rename the Cronkeeper entity ``target`` to ``source``; return the new entity id."""
    registry = er.async_get(hass)
    target_entry = registry.async_get(target)
    if target_entry is None or target_entry.platform != DOMAIN:
        raise _refuse("adopt_not_ours", entity_id=target)
    if source == target:
        raise _refuse("adopt_same", entity_id=source)
    if source.split(".", 1)[0] != target_entry.domain:
        raise _refuse("adopt_domain", source=source, target=target)
    source_entry = registry.async_get(source)
    if source_entry is not None and source_entry.platform == DOMAIN:
        raise _refuse("adopt_source_ours", entity_id=source)

    source_state = hass.states.get(source)
    if source_state is not None and not source_state.attributes.get("restored"):
        raise _refuse("adopt_source_provided", entity_id=source)

    target_state = hass.states.get(target)
    target_unit = target_state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if target_state else None
    target_state_class = (target_entry.capabilities or {}).get("state_class")
    source_unit = None
    if source_entry is not None:
        source_unit = source_entry.unit_of_measurement
    elif source_state is not None:
        source_unit = source_state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    problem = compatibility_problem(
        source_unit, await _statistics_of(hass, source), target_unit, target_state_class
    )
    if problem is not None:
        raise _refuse("adopt_incompatible", detail=problem)

    if source_entry is not None:
        registry.async_remove(source)
    if source_state is not None:
        hass.states.async_remove(source)
    registry.async_update_entity(target, new_entity_id=source)
    return source
