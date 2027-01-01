"""Restarts of the hosts of the scripts, and the runs they excuse. Pure Python.

A run due while a host was down, or just after it started (cron is not running
yet), cannot happen: it is neither late nor missed. Each restart is a
:class:`Restart`, known from the start time sent by a script of the host (a
result field of class ``uptime``), or else guessed when several scripts of the
host missed a run during a complete silence that just ended.

While a host is silent nobody knows yet whether it is restarting: a script that
looks late is held for the same delay (:class:`Excuses`), then judged as usual.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

# Two start times this close are the same start (rounding, clock adjustments).
SAME_START = timedelta(minutes=1)
# A complete silence lasts twice the shortest period of the scripts of the host, less
# this share of a period (at most the margin): the last signal is the end of a run.
SILENCE_MARGIN = timedelta(minutes=2)
SILENCE_MARGIN_SHARE = 0.2
# A script with a run due this recently did not miss it yet.
JUST_DUE = timedelta(minutes=1)
# One script that stops, then works again, says nothing of its host.
MIN_MISSING = 2
MAX_RESTARTS = 20


class Source(StrEnum):
    """How a restart is known."""

    UPTIME = "uptime"
    SILENCE = "silence"


class ExcusedReason(StrEnum):
    """Why a run is excused (attribute ``excused_reason``)."""

    HOST_DOWN = "host_down"
    HOST_STARTUP = "host_startup"


@dataclass(frozen=True, slots=True)
class Restart:
    """A restart of a host: the runs due after ``down_since``, up to ``until``, are excused."""

    down_since: datetime  # Last signal before the host went down.
    started: datetime
    until: datetime
    source: Source

    def covers(self, due: datetime) -> bool:
        """Return True when a run due at this time is excused."""
        return self.down_since < due <= self.until

    def as_dict(self) -> dict[str, str]:
        """Return a JSON-friendly dict."""
        return {
            "down_since": self.down_since.isoformat(),
            "started": self.started.isoformat(),
            "until": self.until.isoformat(),
            "source": self.source.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> Restart:
        """Rebuild a restart saved by :meth:`as_dict`."""
        return cls(
            datetime.fromisoformat(data["down_since"]),
            datetime.fromisoformat(data["started"]),
            datetime.fromisoformat(data["until"]),
            Source(data["source"]),
        )


@dataclass(frozen=True, slots=True)
class Excuses:
    """What the host of a script excuses, when its lateness is computed."""

    restarts: tuple[Restart, ...] = ()
    # Last signal of any script of the host, and until when a run due after it is held.
    last_signal: datetime | None = None
    held_until: datetime | None = None

    def restart_covering(self, due: datetime) -> Restart | None:
        """Return the restart that excuses a run, if any."""
        return next((item for item in reversed(self.restarts) if item.covers(due)), None)

    def skip(
        self, due: datetime | None, next_after: Callable[[datetime], datetime | None]
    ) -> datetime | None:
        """Return the first due time not excused, from ``due`` on."""
        while due is not None and (restart := self.restart_covering(due)) is not None:
            due = next_after(restart.until)
        return due

    def hold(self, due: datetime) -> datetime | None:
        """Return until when a missed run is held because its whole host is silent."""
        if self.held_until is None or (self.last_signal is not None and due <= self.last_signal):
            return None
        return self.held_until


NO_EXCUSE = Excuses()


@dataclass(slots=True)
class HostState:
    """What is known of a host. Saved between restarts of Home Assistant."""

    last_signal: datetime | None = None
    restarts: list[Restart] = field(default_factory=list)

    def report_start(
        self, started: datetime, now: datetime, startup_grace: timedelta, down_since: datetime
    ) -> Restart | None:
        """Record the start time sent by a script; return the restart when it is a new one.

        It replaces a restart guessed from the silence that it explains.
        """
        started = min(started, now)
        last = self.restarts[-1] if self.restarts else None
        if last is not None:
            if last.source is Source.UPTIME and started <= last.started + SAME_START:
                return None
            if last.source is Source.SILENCE:
                if started <= last.down_since:
                    return None  # A start from before: the host was silent, not restarted.
                if started <= last.started + SAME_START:
                    self.restarts.pop()
                    down_since = last.down_since
        return self._add(Restart(down_since, started, started + startup_grace, Source.UPTIME))

    def guess_start(self, now: datetime, startup_grace: timedelta, down_since: datetime) -> Restart:
        """Record a restart guessed from the first signal after a complete silence."""
        return self._add(Restart(down_since, now, now + startup_grace, Source.SILENCE))

    def _add(self, restart: Restart) -> Restart:
        self.restarts = [*self.restarts, restart][-MAX_RESTARTS:]
        return restart

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly dict."""
        return {
            "last_signal": self.last_signal.isoformat() if self.last_signal else None,
            "restarts": [restart.as_dict() for restart in self.restarts],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HostState:
        """Rebuild a state saved by :meth:`as_dict`."""
        last = data.get("last_signal")
        return cls(
            datetime.fromisoformat(last) if last else None,
            [Restart.from_dict(item) for item in data.get("restarts") or []],
        )


def silence_needed(shortest_period: timedelta) -> timedelta:
    """Return how long a host must be silent before its next signal means a restart."""
    return 2 * shortest_period - min(SILENCE_MARGIN, shortest_period * SILENCE_MARGIN_SHARE)
