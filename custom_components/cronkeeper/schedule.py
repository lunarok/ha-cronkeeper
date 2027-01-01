"""When a script is due, from its header. Pure Python (no Home Assistant).

Times are aware datetimes. Cron lines are evaluated in the time zone of the
header, or in the default time zone given by the caller (Home Assistant's),
with the same daylight saving rules as Debian cron (thanks to ``cronsim``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from itertools import islice, pairwise
from zoneinfo import ZoneInfo

from cronsim import CronSim

from .header import Header
from .outage import NO_EXCUSE, Excuses

MIN_GRACE = timedelta(minutes=2)
MAX_GRACE = timedelta(hours=1)
GRACE_SHARE = 0.10
# Grace when the period is unknown (manual, @reboot only).
DEFAULT_GRACE = timedelta(minutes=10)
# A signal received this long before the due time still counts for it (clock skew).
EARLY_TOLERANCE = timedelta(minutes=1)
# ... but never more than this share of the period (a job that runs every minute).
TOLERANCE_SHARE = 0.05
# Number of upcoming runs looked at to find the shortest period of a cron schedule.
PERIOD_SAMPLES = 8


@dataclass(frozen=True, slots=True)
class Schedule:
    """The schedule of one script."""

    header: Header
    timezone: tzinfo

    @classmethod
    def of(cls, header: Header, default_timezone: tzinfo) -> Schedule:
        """Build the schedule of a header, in its time zone or the default one."""
        zone = ZoneInfo(header.timezone) if header.timezone else default_timezone
        return cls(header, zone)

    @property
    def expressions(self) -> tuple[str, ...]:
        """Return the cron expressions that repeat (not @reboot)."""
        return tuple(line.expression for line in self.header.cron if not line.at_reboot)

    @property
    def is_periodic(self) -> bool:
        """Return True when the script is expected at known times."""
        return bool(self.expressions) or self.header.every is not None

    def next_after(self, moment: datetime, last_run: datetime | None = None) -> datetime | None:
        """Return the next time the script should run, strictly after ``moment``."""
        if self.expressions:
            local = moment.astimezone(self.timezone)
            return min(next(iter(CronSim(expr, local))) for expr in self.expressions)
        if self.header.every is not None:
            if last_run is None:
                return None
            due = last_run + self.header.every
            while due <= moment:
                due += self.header.every
            return due
        return None

    def last_due(self, moment: datetime, last_run: datetime | None = None) -> datetime | None:
        """Return the latest time at or before ``moment`` when the script should have run."""
        if self.expressions:
            local = moment.astimezone(self.timezone)
            # cronsim goes strictly before its start: start one second later to include it.
            start = local + timedelta(seconds=1)
            return max(next(iter(CronSim(expr, start, reverse=True))) for expr in self.expressions)
        if self.header.every is not None and last_run is not None:
            due = last_run + self.header.every
            return due if due <= moment else None
        return None

    def upcoming(self, moment: datetime, count: int) -> list[datetime]:
        """Return the next ``count`` run times after ``moment`` (cron schedules only)."""
        if not self.expressions:
            return []
        local = moment.astimezone(self.timezone)
        times: set[datetime] = set()
        for expr in self.expressions:
            times.update(islice(CronSim(expr, local), count))
        return sorted(times)[:count]

    def due_between(self, start: datetime, end: datetime, limit: int = 2000) -> list[datetime]:
        """Return the due times from ``start`` (included) to ``end`` (excluded), at most ``limit``.

        For ``every``, the due times are counted from ``start``.
        """
        if start >= end:
            return []
        if self.expressions:
            # cronsim starts strictly after its start: start one second earlier to include it.
            local = start.astimezone(self.timezone) - timedelta(seconds=1)
            times: set[datetime] = set()
            for expr in self.expressions:
                for moment in islice(CronSim(expr, local), limit):
                    if moment >= end:
                        break
                    times.add(moment)
            return sorted(times)[:limit]
        if self.header.every is not None:
            found = []
            moment = start
            while moment < end and len(found) < limit:
                found.append(moment)
                moment += self.header.every
            return found
        return []

    def period(self, moment: datetime) -> timedelta | None:
        """Return the shortest time between two runs, or None when not periodic."""
        if self.header.every is not None:
            return self.header.every
        times = self.upcoming(moment, PERIOD_SAMPLES)
        if len(times) < 2:
            return None
        return min(later - earlier for earlier, later in pairwise(times))

    def grace(self, moment: datetime) -> timedelta:
        """Return the delay after the due time before the script is late."""
        if self.header.grace is not None:
            return self.header.grace
        period = self.period(moment)
        if period is None:
            return DEFAULT_GRACE
        return min(MAX_GRACE, max(MIN_GRACE, period * GRACE_SHARE))

    def tolerance(self, moment: datetime) -> timedelta:
        """Return how early a signal may come and still count for the next due time."""
        period = self.period(moment)
        if period is None:
            return EARLY_TOLERANCE
        return min(EARLY_TOLERANCE, period * TOLERANCE_SHARE)

    def first_missed(
        self,
        last_signal: datetime | None,
        known_since: datetime,
        excuses: Excuses = NO_EXCUSE,
    ) -> datetime | None:
        """Return the first due time with no signal since ``last_signal``.

        A signal a little early (clock skew) counts for the due time that follows.
        Without any signal, runs due before ``known_since`` (when the integration
        started to watch the script) are not held against it. Runs excused by a
        restart of the host are skipped.
        """
        if last_signal is None:
            if self.header.every is not None:
                return None
            due = self.next_after(known_since)
        else:
            due = self.next_after(last_signal + self.tolerance(last_signal), last_signal)
        return excuses.skip(due, lambda moment: self.next_after(moment, last_signal))

    def late_since(
        self,
        now: datetime,
        last_signal: datetime | None,
        known_since: datetime,
        excuses: Excuses = NO_EXCUSE,
    ) -> datetime | None:
        """Return since when the script is late, or None when it is not.

        ``last_signal`` is the last start or end received. The script is late once
        the grace has passed after the first run due after that signal. A restart
        of Home Assistant causes no false alarm: only times are compared. While
        the whole host is silent, the script is held a little longer.
        """
        due = self.first_missed(last_signal, known_since, excuses)
        if due is None:
            return None
        deadline = due + self.grace(now)
        held_until = excuses.hold(due)
        if held_until is not None:
            deadline = max(deadline, held_until)
        return deadline if now >= deadline else None

    def success_overdue_since(
        self, now: datetime, last_success: datetime | None, known_since: datetime
    ) -> datetime | None:
        """Return since when a success is overdue (``expect_success_within``), or None."""
        window = self.header.expect_success_within
        if window is None:
            return None
        deadline = (last_success or known_since) + window
        return deadline if now >= deadline else None
