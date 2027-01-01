"""Run history and long statistics of a script or a probe. Pure Python (no Home Assistant).

Three things are kept for each script or probe:

- the recent runs (scripts only): end time, duration and outcome, for the
  timeline of the card;
- the problem periods: a script late, or a probe down, from when to when;
- one line per day, in the local time zone, with counts and total duration,
  for the success rate and the average duration over several weeks.

Times are stored as Unix seconds, and runs as short lists, so that the saved
file stays small even for a script that runs every few minutes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

# Recent runs: enough for the 7-day timeline of a script that runs every 5 minutes.
RECENT_DAYS = 7
MAX_RUNS = 2100
MAX_PERIODS = 200
# Daily lines are kept this long.
KEEP_DAYS = 90
# Window of the statistics shown by the sensors, and the short one in their attributes.
STATS_DAYS = 30
SHORT_STATS_DAYS = 7

OK = "ok"
PARTIAL = "partial"
FAILURE = "failure"
SKIPPED = "skipped"
OUTCOMES = (OK, PARTIAL, FAILURE, SKIPPED)
MISSED = "missed"
COUNTED = (OK, PARTIAL, FAILURE, MISSED)  # Skipped runs are neither good nor bad.
# Kinds of problem periods.
LATE_MISSED = "missed"
LATE_SUCCESS = "no_success"
DOWN = "down"
PERIOD_KINDS = (LATE_MISSED, LATE_SUCCESS, DOWN)
DURATION_TOTAL = "duration_total"
DURATION_COUNT = "duration_count"
DURATION_MAX = "duration_max"


def _ts(moment: datetime) -> float:
    return round(moment.timestamp(), 3)


def _dt(value: float) -> datetime:
    return datetime.fromtimestamp(value, UTC)


def day_of(moment: datetime, zone: tzinfo) -> str:
    """Return the local day of a moment, as ``YYYY-MM-DD``."""
    return moment.astimezone(zone).date().isoformat()


@dataclass(frozen=True, slots=True)
class Stats:
    """Counts and averages over a number of days."""

    days: int
    ok: int = 0
    partial: int = 0
    failure: int = 0
    skipped: int = 0
    missed: int = 0
    duration_total: float = 0.0
    duration_count: int = 0
    duration_max: float | None = None

    @property
    def counted(self) -> int:
        """Return the runs that count for the rate (skipped runs do not)."""
        return self.ok + self.partial + self.failure + self.missed

    @property
    def runs(self) -> int:
        """Return the runs received (missed runs are not runs)."""
        return self.ok + self.partial + self.failure + self.skipped

    @property
    def rate(self) -> float | None:
        """Return the share of good runs, in percent, or None without any run."""
        if not self.counted:
            return None
        return round(100 * self.ok / self.counted, 1)

    @property
    def average(self) -> float | None:
        """Return the average duration, or None when no run gave one."""
        if not self.duration_count:
            return None
        return round(self.duration_total / self.duration_count, 3)

    def as_dict(self) -> dict[str, Any]:
        """Return the figures, for attributes and the card."""
        return {
            "days": self.days,
            "rate": self.rate,
            "average": self.average,
            "max": self.duration_max,
            "runs": self.runs,
            "ok": self.ok,
            "partial": self.partial,
            "failure": self.failure,
            "skipped": self.skipped,
            "missed": self.missed,
        }


@dataclass(slots=True)
class History:
    """Recent runs, problem periods and daily counts of one script or probe."""

    # [end, duration or None, outcome], oldest first.
    runs: list[list[Any]] = field(default_factory=list)
    # [start, end or None while it lasts, kind], oldest first.
    periods: list[list[Any]] = field(default_factory=list)
    # Local day -> counts by outcome, "missed", and duration total, count and maximum.
    days: dict[str, dict[str, float]] = field(default_factory=dict)

    # --- Recording ---------------------------------------------------------------------------

    def add_run(
        self,
        end: datetime,
        outcome: str,
        duration: float | None,
        zone: tzinfo,
        keep: bool = True,
    ) -> None:
        """Record a finished run (scripts) or a check (probes: ``keep`` False)."""
        outcome = str(outcome)
        if keep:
            self.runs.append([_ts(end), duration, outcome])
        day = self.days.setdefault(day_of(end, zone), {})
        day[outcome] = day.get(outcome, 0) + 1
        if duration is not None and outcome != SKIPPED:
            day[DURATION_TOTAL] = round(day.get(DURATION_TOTAL, 0.0) + duration, 3)
            day[DURATION_COUNT] = day.get(DURATION_COUNT, 0) + 1
            day[DURATION_MAX] = max(day.get(DURATION_MAX, duration), duration)

    def add_missed(self, moments: list[datetime], zone: tzinfo) -> None:
        """Count runs that were due and never came, each on its own day."""
        for moment in moments:
            day = self.days.setdefault(day_of(moment, zone), {})
            day[MISSED] = day.get(MISSED, 0) + 1

    def remove_missed(self, moments: list[datetime], zone: tzinfo) -> None:
        """Take back runs counted as missed by :meth:`add_missed`, excused since."""
        for moment in moments:
            day = self.days.get(day_of(moment, zone), {})
            if day.get(MISSED, 0) > 1:
                day[MISSED] -= 1
            else:
                day.pop(MISSED, None)

    @property
    def open_period(self) -> datetime | None:
        """Return the start of the problem period still going on, if any."""
        if self.periods and self.periods[-1][1] is None:
            return _dt(self.periods[-1][0])
        return None

    @property
    def open_kind(self) -> str | None:
        """Return the kind of the problem period still going on, if any."""
        if self.periods and self.periods[-1][1] is None:
            return self.periods[-1][2]
        return None

    def open(self, start: datetime, kind: str) -> None:
        """Start a problem period, unless one is already going on.

        ``kind`` is :data:`LATE_MISSED` (runs missed), :data:`LATE_SUCCESS` (no
        success for too long) or :data:`DOWN` (a probe).
        """
        if self.open_period is None:
            self.periods.append([_ts(start), None, kind])

    def close(self, end: datetime) -> tuple[datetime, str] | None:
        """End the problem period going on; return its start and kind (None without one)."""
        start, kind = self.open_period, self.open_kind
        if start is None or kind is None:
            return None
        self.periods[-1][1] = max(self.periods[-1][0], _ts(end))
        return start, kind

    def prune(self, now: datetime) -> None:
        """Forget what is older than what is shown."""
        recent = _ts(now - timedelta(days=RECENT_DAYS))
        self.runs = [run for run in self.runs if run[0] >= recent][-MAX_RUNS:]
        self.periods = [
            period for period in self.periods if period[1] is None or period[1] >= recent
        ][-MAX_PERIODS:]
        oldest = (now.date() - timedelta(days=KEEP_DAYS)).isoformat()
        self.days = {day: counts for day, counts in self.days.items() if day >= oldest}

    # --- Reading -----------------------------------------------------------------------------

    def stats(
        self, now: datetime, zone: tzinfo, days: int = STATS_DAYS, missed_now: int = 0
    ) -> Stats:
        """Return the figures of the last ``days`` days, today included.

        ``missed_now`` adds the runs missed during a late period still going on.
        """
        today = now.astimezone(zone).date()
        first = (today - timedelta(days=days - 1)).isoformat()
        totals: dict[str, float] = {}
        duration_max: float | None = None
        for day, counts in self.days.items():
            if day < first:
                continue
            for key, value in counts.items():
                if key == DURATION_MAX:
                    duration_max = value if duration_max is None else max(duration_max, value)
                else:
                    totals[key] = totals.get(key, 0) + value
        return Stats(
            days=days,
            ok=int(totals.get(OK, 0)),
            partial=int(totals.get(PARTIAL, 0)),
            failure=int(totals.get(FAILURE, 0)),
            skipped=int(totals.get(SKIPPED, 0)),
            missed=int(totals.get(MISSED, 0)) + missed_now,
            duration_total=totals.get(DURATION_TOTAL, 0.0),
            duration_count=int(totals.get(DURATION_COUNT, 0)),
            duration_max=duration_max,
        )

    def window(self, since: datetime) -> tuple[list[list[Any]], list[list[Any]]]:
        """Return the runs that ended and the periods that went on after ``since``."""
        start = _ts(since)
        runs = [run for run in self.runs if run[0] >= start]
        periods = [period for period in self.periods if period[1] is None or period[1] >= start]
        return runs, periods

    def first_day(self) -> date | None:
        """Return the first day with figures."""
        return date.fromisoformat(min(self.days)) if self.days else None

    # --- Storage -----------------------------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly dict."""
        return {"runs": self.runs, "periods": self.periods, "days": self.days}

    @classmethod
    def from_dict(cls, data: Any) -> History:
        """Rebuild a history saved by :meth:`as_dict`; anything unreadable is dropped."""
        if not isinstance(data, dict):
            return cls()
        runs = [
            [float(run[0]), run[1], str(run[2])]
            for run in data.get("runs") or []
            if isinstance(run, list) and len(run) == 3 and str(run[2]) in OUTCOMES
        ]
        periods = [
            [float(period[0]), None if period[1] is None else float(period[1]), str(period[2])]
            for period in data.get("periods") or []
            if isinstance(period, list) and len(period) == 3 and str(period[2]) in PERIOD_KINDS
        ]
        days = {
            str(day): {str(key): value for key, value in counts.items()}
            for day, counts in (data.get("days") or {}).items()
            if isinstance(counts, dict)
        }
        return cls(runs=runs, periods=periods, days=days)
