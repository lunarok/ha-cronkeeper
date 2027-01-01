"""The run history of a script and its status. Pure Python (no Home Assistant).

A script reports ``start``, then ``ok`` or ``fail`` (or only the end), and may
send ``log`` lines in between, and ``data`` reports that only update its result
fields, at any time. :class:`ScriptState` keeps what is needed to
know its status at any time, and is saved so that a restart of Home Assistant
loses nothing.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from .header import Header, Outcome, Overlap, evaluate_field
from .outage import NO_EXCUSE, Excuses
from .schedule import Schedule

MAX_MESSAGE_LENGTH = 1000
MAX_LOG_LINES = 20


class Status(StrEnum):
    """Status of a script, as shown by its status sensor."""

    OK = "ok"
    RUNNING = "running"
    LATE = "late"
    FAILED = "failed"
    PARTIAL = "partial"
    TOO_LONG = "too_long"
    PAUSED = "paused"
    RETIRED = "retired"
    UNKNOWN = "unknown"


PROBLEMS = frozenset({Status.LATE, Status.FAILED, Status.PARTIAL, Status.TOO_LONG})


class Reason(StrEnum):
    """Why a script has its status (attribute ``reason``)."""

    NONE = "none"
    NEVER_SEEN = "never_seen"
    RUN_OK = "run_ok"
    RUN_SKIPPED = "run_skipped"
    RUN_PARTIAL = "run_partial"
    FAIL_SIGNAL = "fail_signal"
    EXIT_CODE = "exit_code"
    STATUS_FAILURE = "status_failure"
    RUNNING = "running"
    MAX_DURATION = "max_duration"
    MISSED_RUN = "missed_run"
    NO_RECENT_SUCCESS = "no_recent_success"
    PAUSED = "paused"
    RETIRED = "retired"


class Event(StrEnum):
    """What a script can send."""

    START = "start"
    OK = "ok"
    FAIL = "fail"
    LOG = "log"
    DATA = "data"  # Result fields only: the run state is not touched.


@dataclass(slots=True)
class Signal:
    """One call of a script to its webhook, already parsed."""

    event: Event
    at: datetime
    exit_code: int | None = None
    duration: float | None = None  # Seconds, as measured by the script.
    message: str | None = None
    result: dict[str, Any] | None = None
    run_id: str | None = None


@dataclass(slots=True)
class ScriptState:
    """What is known of a script's runs. Saved between restarts."""

    known_since: datetime
    last_signal: datetime | None = None
    running_since: datetime | None = None
    run_id: str | None = None
    last_end: datetime | None = None
    last_success: datetime | None = None
    last_outcome: Outcome | None = None
    last_reason: Reason = Reason.NEVER_SEEN
    last_exit_code: int | None = None
    last_duration: float | None = None
    last_message: str | None = None
    last_result: dict[str, Any] | None = None
    # Result fields: name -> {"value": raw value, "at": ISO time, "attrs": {...}, "error": ...}.
    fields: dict[str, dict[str, Any]] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    paused_until: datetime | None = None  # datetime.max when paused without end.
    paused: bool = False
    retired: bool = False
    acknowledged: bool = False

    # --- Signals -----------------------------------------------------------------------------

    def apply(self, signal: Signal, header: Header) -> bool:
        """Record a signal. Return True when it ended a run."""
        if signal.event is Event.DATA:
            self.update_fields(header, signal.result, signal.at, "data")
            return False
        self.last_signal = signal.at
        if signal.event is Event.START:
            self.running_since = signal.at
            self.run_id = signal.run_id
            self.log = []
            return False
        if signal.event is Event.LOG:
            if signal.message:
                self.log = [*self.log, signal.message[:MAX_MESSAGE_LENGTH]][-MAX_LOG_LINES:]
            return False

        outcome, reason = self._outcome(signal, header)
        duration = signal.duration
        same_run = signal.run_id is None or signal.run_id == self.run_id
        if duration is None and self.running_since is not None and same_run:
            duration = max(0.0, (signal.at - self.running_since).total_seconds())
        self.running_since = None
        self.run_id = None
        self.last_end = signal.at
        self.last_outcome = outcome
        self.last_reason = reason
        self.last_exit_code = signal.exit_code
        self.last_duration = round(duration, 3) if duration is not None else None
        self.last_message = signal.message[:MAX_MESSAGE_LENGTH] if signal.message else None
        self.last_result = signal.result
        self.update_fields(header, signal.result, signal.at, "run")
        if outcome in (Outcome.OK, Outcome.PARTIAL):
            self.last_success = signal.at
        if outcome is Outcome.OK:
            self.acknowledged = False
        return True

    @staticmethod
    def _outcome(signal: Signal, header: Header) -> tuple[Outcome, Reason]:
        if signal.event is Event.FAIL:
            return Outcome.FAILURE, Reason.FAIL_SIGNAL
        if signal.exit_code not in (None, 0):
            return Outcome.FAILURE, Reason.EXIT_CODE
        status_field = header.status_field
        if status_field is not None and signal.result is not None:
            value = status_field.read(signal.result)[1]
            outcome = status_field.outcomes.get(str(value)) if value is not None else None
            if outcome is Outcome.FAILURE:
                return outcome, Reason.STATUS_FAILURE
            if outcome is Outcome.PARTIAL:
                return outcome, Reason.RUN_PARTIAL
            if outcome is Outcome.SKIPPED:
                return outcome, Reason.RUN_SKIPPED
        return Outcome.OK, Reason.RUN_OK

    def update_fields(
        self, header: Header, result: dict[str, Any] | None, at: datetime, event: str
    ) -> None:
        """Update the result fields from a report."""
        for spec in header.all_fields:
            update = evaluate_field(spec, result, at, event)
            if update.keep:
                continue
            self.fields[spec.name] = {
                "value": update.raw,
                "at": at.isoformat(),
                "attrs": update.attrs,
                "error": update.error,
            }

    def seed_fields(self, header: Header) -> None:
        """Fill fields new to the header from the last result; forget removed ones.

        A state saved by version 0.2 has no fields yet: they come from its last result.
        """
        names = {spec.name for spec in header.all_fields}
        self.fields = {name: data for name, data in self.fields.items() if name in names}
        if self.last_result is None or self.last_end is None:
            return
        for spec in header.all_fields:
            if spec.name in self.fields or spec.source or spec.on == "data":
                continue
            update = evaluate_field(spec, self.last_result, self.last_end, "run")
            if not update.keep:
                self.fields[spec.name] = {
                    "value": update.raw,
                    "at": self.last_end.isoformat(),
                    "attrs": update.attrs,
                    "error": update.error,
                }

    def field_errors(self) -> dict[str, str]:
        """Return the fields whose last value could not be read, with the reason."""
        return {name: data["error"] for name, data in self.fields.items() if data.get("error")}

    # --- Status ------------------------------------------------------------------------------

    def is_paused(self, now: datetime) -> bool:
        """Return True while monitoring is paused."""
        if not self.paused:
            return False
        return not (self.paused_until is not None and now >= self.paused_until)

    def status(
        self, now: datetime, schedule: Schedule, excuses: Excuses = NO_EXCUSE
    ) -> tuple[Status, Reason]:
        """Return the status of the script at ``now``."""
        if self.retired:
            return Status.RETIRED, Reason.RETIRED
        if self.is_paused(now):
            return Status.PAUSED, Reason.PAUSED
        header = schedule.header
        if self.running_since is not None:
            if header.max_duration is not None and now - self.running_since > header.max_duration:
                return Status.TOO_LONG, Reason.MAX_DURATION
            # Within its maximum duration, a long run is not late for the times due
            # while it goes on (their runs stop on its lock): ``overlap: allow``.
            if header.overlap is Overlap.ALLOW and header.max_duration is not None:
                return Status.RUNNING, Reason.RUNNING
            # A run that never reported its end is not "running" forever: once the
            # next run is late, lateness wins below.
            if schedule.late_since(now, self.running_since, self.known_since, excuses) is None:
                return Status.RUNNING, Reason.RUNNING
        if schedule.late_since(now, self.last_signal, self.known_since, excuses) is not None:
            return Status.LATE, Reason.MISSED_RUN
        if self.last_outcome is Outcome.FAILURE:
            return Status.FAILED, self.last_reason
        if (
            header.max_duration is not None
            and self.last_duration is not None
            and self.last_duration > header.max_duration.total_seconds()
        ):
            return Status.TOO_LONG, Reason.MAX_DURATION
        if schedule.success_overdue_since(now, self.last_success, self.known_since) is not None:
            return Status.LATE, Reason.NO_RECENT_SUCCESS
        if self.last_outcome is Outcome.PARTIAL:
            return Status.PARTIAL, Reason.RUN_PARTIAL
        if self.last_outcome is None:
            return Status.UNKNOWN, Reason.NEVER_SEEN
        return Status.OK, self.last_reason

    # --- Storage -----------------------------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly dict, for storage."""
        data = asdict(self)
        for key, value in data.items():
            if isinstance(value, datetime):
                data[key] = value.isoformat()
            elif isinstance(value, StrEnum):
                data[key] = value.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScriptState:
        """Rebuild a state saved by :meth:`as_dict`; unknown keys are ignored."""
        known = set(cls.__dataclass_fields__)
        values = {key: value for key, value in data.items() if key in known}
        for key in (
            "known_since",
            "last_signal",
            "running_since",
            "last_end",
            "last_success",
            "paused_until",
        ):
            if values.get(key):
                values[key] = datetime.fromisoformat(values[key])
        if values.get("last_outcome"):
            values["last_outcome"] = Outcome(values["last_outcome"])
        if values.get("last_reason"):
            values["last_reason"] = Reason(values["last_reason"])
        return cls(**values)


def until(now: datetime, duration: timedelta | None) -> datetime | None:
    """Return the end of a pause of ``duration`` (None: no end)."""
    return now + duration if duration is not None else None
