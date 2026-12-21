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


async def _statistics_of(hass: HomeAssistant, entity_ids: set[str]) -> dict[str, dict[str, Any]]:
    """Return the statistics metadata of entity ids (those with statistics only).

    The recorder's cache answers first; the database is read once for the rest.
    """
    if "recorder" not in hass.config.components or not entity_ids:
        return {}
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415
    from homeassistant.components.recorder.statistics import get_metadata  # noqa: PLC0415

    instance = get_instance(hass)
    found = dict(instance.statistics_meta_manager.get_from_cache_threadsafe(entity_ids))
    if rest := entity_ids - set(found):
        found.update(
            await instance.async_add_executor_job(lambda: get_metadata(hass, statistic_ids=rest))
        )
    return {entity_id: dict(meta[1]) for entity_id, meta in found.items()}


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


def _check_pair(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    source: str,
    target: str,
    statistics: dict[str, Any] | None,
) -> None:
    """Raise :class:`ServiceValidationError` when ``target`` cannot take over ``source``."""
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
    problem = compatibility_problem(source_unit, statistics, target_unit, target_state_class)
    if problem is not None:
        raise _refuse("adopt_incompatible", detail=problem)


def _adopt(hass: HomeAssistant, registry: er.EntityRegistry, source: str, target: str) -> None:
    if registry.async_get(source) is not None:
        registry.async_remove(source)
    if hass.states.get(source) is not None:
        hass.states.async_remove(source)
    registry.async_update_entity(target, new_entity_id=source)


async def async_adopt_entities(
    hass: HomeAssistant, pairs: list[tuple[str, str]]
) -> list[dict[str, Any]]:
    """Adopt several entities in one pass; return the result of each pair, in order.

    A refused pair does not stop the others. Each result has ``source``,
    ``target`` and ``result`` (``ok`` or ``refused``); a refused one also has
    ``code`` and ``reason``.
    """
    registry = er.async_get(hass)
    statistics = await _statistics_of(hass, {source for source, _ in pairs})
    results: list[dict[str, Any]] = []
    sources: set[str] = set()
    targets: set[str] = set()
    for source, target in pairs:
        result: dict[str, Any] = {"source": source, "target": target}
        try:
            if source in sources or target in targets:
                raise _refuse("adopt_twice", source=source, target=target)
            _check_pair(hass, registry, source, target, statistics.get(source))
        except ServiceValidationError as err:
            result.update(
                result="refused",
                code=err.translation_key,
                reason=str(err),
                message=str(_refuse("adopt_refused", reason=str(err))),
            )
        else:
            _adopt(hass, registry, source, target)
            sources.add(source)
            targets.add(target)
            result.update(result="ok", entity_id=source)
        results.append(result)
    return results


async def async_adopt_entity(hass: HomeAssistant, source: str, target: str) -> str:
    """Rename the Cronkeeper entity ``target`` to ``source``; return the new entity id."""
    registry = er.async_get(hass)
    statistics = await _statistics_of(hass, {source})
    _check_pair(hass, registry, source, target, statistics.get(source))
    _adopt(hass, registry, source, target)
    return source
