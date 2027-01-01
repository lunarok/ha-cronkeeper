"""Sensors: status, times and duration of each script, result fields, and totals."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfTime

from .entity import CronkeeperEntity, ProbeEntity, ResultEntity, ScriptEntity, global_device
from .header import DEVICE_CLASSES, FieldType, ResultField
from .history import SHORT_STATS_DAYS, Stats
from .probe import ProbeStatus, ProbeType
from .state import Status

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import CronkeeperConfigEntry
    from .hub import Hub
    from .manager import ScriptManager
    from .probe_manager import ProbeManager

NUMERIC = (FieldType.NUMBER, FieldType.INTEGER)
# Only the statistics sensors poll: their window moves on even without any run.
SCAN_INTERVAL = timedelta(minutes=5)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CronkeeperConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the sensors of every script, and the totals."""
    manager = entry.runtime_data.manager
    probes = entry.runtime_data.probes
    hub = entry.runtime_data.hub
    entities: list[SensorEntity] = [
        ProblemsSensor(manager, hub),
        LateSensor(manager),
        ProbesDownSensor(manager, probes),
    ]
    for script_id, item in manager.scripts.items():
        entities += [
            StatusSensor(manager, script_id),
            LastRunSensor(manager, script_id),
            LastSuccessSensor(manager, script_id),
            NextRunSensor(manager, script_id),
            DurationSensor(manager, script_id),
            SuccessRateSensor(manager, script_id),
            AverageDurationSensor(manager, script_id),
        ]
        entities += [
            ResultSensor(manager, script_id, result_field)
            for result_field in item.header.result_fields
        ]
    for probe_id, probe_item in probes.probes.items():
        entities.append(ProbeStatusSensor(manager, probes, probe_id))
        entities.append(AvailabilitySensor(manager, probes, probe_id))
        if probe_item.probe.type is ProbeType.TLS:
            entities.append(DaysLeftSensor(manager, probes, probe_id))
        else:
            entities.append(ResponseTimeSensor(manager, probes, probe_id))
            entities.append(AverageResponseTimeSensor(manager, probes, probe_id))
        if probe_item.probe.type is ProbeType.ICMP:
            entities.append(PacketLossSensor(manager, probes, probe_id))
    async_add_entities(entities)


class StatusSensor(ScriptEntity, SensorEntity):
    """Status of a script, with what is known of it as attributes."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [status.value for status in Status]  # noqa: RUF012 - read only

    def __init__(self, manager: ScriptManager, script_id: str) -> None:
        """Create the status sensor."""
        super().__init__(manager, script_id, "status")

    @property
    def native_value(self) -> str | None:
        """Return the status."""
        return self.item.status if self.item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the header and the last run."""
        item = self.item
        if item is None:
            return None
        language = (self.hass.config.language or "en").split("-")[0]
        header, state = item.header, item.state
        return {
            "script_id": self.script_id,
            "reason": item.reason,
            "title": self.manager.title(item),
            "description": header.text("description", language),
            "expected": header.text("expected", language),
            "cron": [line.normalized() for line in header.cron] or None,
            "every": str(header.every) if header.every else None,
            "host": header.host,
            "severity": header.severity,
            "tags": list(header.tags),
            "owner": header.owner,
            "docs": header.docs,
            "file": item.path,
            "version": item.version,
            "next_run": _iso(self.manager.next_run(item)),
            "excused_until": _iso(item.excused[0]) if item.excused else None,
            "excused_reason": item.excused[1] if item.excused else None,
            "running_since": _iso(state.running_since),
            "last_exit_code": state.last_exit_code,
            "last_message": state.last_message,
            "log": state.log or None,
            "acknowledged": state.acknowledged,
            "paused_until": _iso(state.paused_until),
            "webhook_id": f"cronkeeper_{self.script_id}",
        }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class _TimestampSensor(ScriptEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP


class LastRunSensor(_TimestampSensor):
    """End of the last run."""

    def __init__(self, manager: ScriptManager, script_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, script_id, "last_run")

    @property
    def native_value(self) -> datetime | None:
        """Return the end of the last run."""
        return self.item.state.last_end if self.item else None


class LastSuccessSensor(_TimestampSensor):
    """End of the last successful run."""

    def __init__(self, manager: ScriptManager, script_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, script_id, "last_success")

    @property
    def native_value(self) -> datetime | None:
        """Return the end of the last success."""
        return self.item.state.last_success if self.item else None


class NextRunSensor(_TimestampSensor):
    """Next expected run."""

    def __init__(self, manager: ScriptManager, script_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, script_id, "next_run")

    @property
    def native_value(self) -> datetime | None:
        """Return the next expected run."""
        return self.manager.next_run(self.item) if self.item else None


class DurationSensor(ScriptEntity, SensorEntity):
    """Duration of the last run."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_suggested_display_precision = 0

    def __init__(self, manager: ScriptManager, script_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, script_id, "duration")

    @property
    def native_value(self) -> float | None:
        """Return the duration of the last run."""
        return self.item.state.last_duration if self.item else None


def stats_attributes(stats: Stats, short: Stats, since: str | None) -> dict[str, Any]:
    """Return the counts behind a rate, and the same rate over the last days."""
    return {
        "days": stats.days,
        "runs": stats.runs,
        "ok": stats.ok,
        "partial": stats.partial,
        "failure": stats.failure,
        "skipped": stats.skipped,
        "missed": stats.missed,
        "rate_7d": short.rate,
        "since": since,
    }


class SuccessRateSensor(ScriptEntity, SensorEntity):
    """Share of good runs over the last 30 days; missed runs count as bad ones."""

    _attr_should_poll = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 1

    def __init__(self, manager: ScriptManager, script_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, script_id, "success_rate")

    @property
    def native_value(self) -> float | None:
        """Return the success rate."""
        return self.manager.stats(self.item).rate if self.item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the counts, and the rate of the last 7 days."""
        item = self.item
        if item is None:
            return None
        first = item.history.first_day()
        return stats_attributes(
            self.manager.stats(item),
            self.manager.stats(item, SHORT_STATS_DAYS),
            first.isoformat() if first else None,
        )


class AverageDurationSensor(ScriptEntity, SensorEntity):
    """Average duration of the runs of the last 30 days."""

    _attr_should_poll = True
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_suggested_display_precision = 0

    def __init__(self, manager: ScriptManager, script_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, script_id, "average_duration")

    @property
    def native_value(self) -> float | None:
        """Return the average duration."""
        return self.manager.stats(self.item).average if self.item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the longest run and the average of the last 7 days."""
        item = self.item
        if item is None:
            return None
        stats = self.manager.stats(item)
        return {
            "days": stats.days,
            "max": stats.duration_max,
            "runs": stats.duration_count,
            "average_7d": self.manager.stats(item, SHORT_STATS_DAYS).average,
        }


class ResultSensor(ResultEntity, SensorEntity):
    """A field of the JSON result declared in the header."""

    def __init__(self, manager: ScriptManager, script_id: str, field: ResultField) -> None:
        """Create the sensor of a result field."""
        super().__init__(manager, script_id, field, f"result_{field.name}", "result_field")
        if field.device_class is not None:
            self._attr_device_class = SensorDeviceClass(field.device_class)
        elif field.type is FieldType.ENUM:
            self._attr_device_class = SensorDeviceClass.ENUM
        elif field.type is FieldType.TIMESTAMP:
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        if field.type is FieldType.ENUM:
            self._attr_options = list(field.options)
        if field.type in NUMERIC:
            self._attr_native_unit_of_measurement = field.unit
            self._attr_state_class = state_class_of(field)
            self._attr_suggested_display_precision = field.precision

    @property
    def native_value(self) -> Any:
        """Return the value from the last report, converted to the declared type."""
        return self.value()

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return when the value was received, the chosen attributes, and list items."""
        attributes = self.base_attributes()
        raw = self.stored().get("value")
        if self.field.type is FieldType.LIST and isinstance(raw, list):
            attributes["items"] = raw[:50]
        return attributes or None


def state_class_of(field: ResultField) -> SensorStateClass | None:
    """Return the state class of a numeric field: the declared one, or measurement."""
    if field.state_class == "none":
        return None
    if field.state_class is not None:
        return SensorStateClass(field.state_class)
    allowed = DEVICE_CLASSES[field.device_class][1] if field.device_class else None
    if allowed and SensorStateClass.MEASUREMENT not in allowed:
        return None
    return SensorStateClass.MEASUREMENT


class ProblemsSensor(CronkeeperEntity, SensorEntity):
    """Number of scripts and probes with a problem."""

    _attr_translation_key = "problems"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, manager: ScriptManager, hub: Hub) -> None:
        """Create the sensor."""
        super().__init__(manager)
        self.hub = hub
        self._attr_unique_id = f"{manager.entry.entry_id}_problems"
        self._attr_device_info = global_device(manager.entry)

    @property
    def native_value(self) -> int:
        """Return the number of problems."""
        return len(self.hub.problems())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the scripts and probes with a problem, and the silent hosts."""
        problems = []
        for key in self.hub.problems():
            item = self.hub.get(key)
            if item is None:
                continue
            problems.append(
                {
                    "id": key,
                    "kind": item.kind,
                    "title": self.hub.title(item),
                    "status": item.status,
                    "severity": item.severity,
                    "host": item.host,
                    "acknowledged": item.acknowledged,
                }
            )
        return {"problems": problems, "silent_hosts": sorted(self.manager.silent_hosts)}


class LateSensor(CronkeeperEntity, SensorEntity):
    """Number of late scripts."""

    _attr_translation_key = "late"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, manager: ScriptManager) -> None:
        """Create the sensor."""
        super().__init__(manager)
        self._attr_unique_id = f"{manager.entry.entry_id}_late"
        self._attr_device_info = global_device(manager.entry)

    @property
    def native_value(self) -> int:
        """Return the number of late scripts."""
        return sum(1 for item in self.manager.scripts.values() if item.status is Status.LATE)


class ProbesDownSensor(CronkeeperEntity, SensorEntity):
    """Number of probes that are down."""

    _attr_translation_key = "probes_down"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, manager: ScriptManager, probes: ProbeManager) -> None:
        """Create the sensor."""
        super().__init__(manager)
        self.probes = probes
        self._attr_unique_id = f"{manager.entry.entry_id}_probes_down"
        self._attr_device_info = global_device(manager.entry)

    @property
    def native_value(self) -> int:
        """Return the number of probes down."""
        return len(self.probes.problems())


class ProbeStatusSensor(ProbeEntity, SensorEntity):
    """Status of a probe, with its settings and last check as attributes."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [status.value for status in ProbeStatus]  # noqa: RUF012 - read only

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str) -> None:
        """Create the status sensor."""
        super().__init__(manager, probes, probe_id, "probe_status")

    @property
    def native_value(self) -> str | None:
        """Return the status."""
        return self.item.status if self.item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the probe settings and the last check."""
        item = self.item
        if item is None:
            return None
        probe, state = item.probe, item.state
        source = (
            self.manager.entry.subentries[item.source].title
            if item.source in self.manager.entry.subentries
            else None
        )
        return {
            "probe_id": probe.id,
            "type": probe.type,
            "target": probe.target,
            "port": probe.port,
            "reason": item.reason,
            "detail": state.last_detail,
            "last_check": _iso(state.last_check),
            "last_ok": _iso(state.last_ok),
            "down_since": _iso(state.down_since),
            "failures_in_a_row": state.failures,
            "interval": probe.interval,
            "severity": probe.severity,
            "tags": list(probe.tags),
            "docs": probe.docs,
            "acknowledged": state.acknowledged,
            "paused_until": _iso(state.paused_until),
            "from_file": source if item.from_file else None,
        }


class ResponseTimeSensor(ProbeEntity, SensorEntity):
    """Response time of the last check."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_suggested_display_precision = 0

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, probes, probe_id, "response_time")

    @property
    def native_value(self) -> float | None:
        """Return the response time of the last check."""
        return self.item.state.response_time if self.item else None


class AvailabilitySensor(ProbeEntity, SensorEntity):
    """Share of good checks over the last 30 days."""

    _attr_should_poll = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 2

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, probes, probe_id, "availability")

    @property
    def native_value(self) -> float | None:
        """Return the availability."""
        return self.probes.stats(self.item).rate if self.item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the counts, and the availability of the last 7 days."""
        item = self.item
        if item is None:
            return None
        stats = self.probes.stats(item)
        first = item.state.history.first_day()
        return {
            "days": stats.days,
            "checks": stats.runs,
            "failed_checks": stats.failure,
            "rate_7d": self.probes.stats(item, SHORT_STATS_DAYS).rate,
            "since": first.isoformat() if first else None,
        }


class AverageResponseTimeSensor(ProbeEntity, SensorEntity):
    """Average response time of the checks of the last 30 days."""

    _attr_should_poll = True
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.MILLISECONDS
    _attr_suggested_display_precision = 0

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, probes, probe_id, "average_response_time")

    @property
    def native_value(self) -> float | None:
        """Return the average response time."""
        return self.probes.stats(self.item).average if self.item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the slowest check and the average of the last 7 days."""
        item = self.item
        if item is None:
            return None
        stats = self.probes.stats(item)
        return {
            "days": stats.days,
            "max": stats.duration_max,
            "average_7d": self.probes.stats(item, SHORT_STATS_DAYS).average,
        }


class DaysLeftSensor(ProbeEntity, SensorEntity):
    """Days before the certificate expires."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.DAYS
    _attr_suggested_display_precision = 0

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, probes, probe_id, "days_left")

    @property
    def native_value(self) -> float | None:
        """Return the days left."""
        return self.item.state.days_left if self.item else None


class PacketLossSensor(ProbeEntity, SensorEntity):
    """Share of pings without reply at the last check."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 0

    def __init__(self, manager: ScriptManager, probes: ProbeManager, probe_id: str) -> None:
        """Create the sensor."""
        super().__init__(manager, probes, probe_id, "packet_loss")

    @property
    def native_value(self) -> float | None:
        """Return the packet loss."""
        return self.item.state.packet_loss if self.item else None
