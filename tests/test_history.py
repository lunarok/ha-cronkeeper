"""Run history and long statistics (pure Python)."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.cronkeeper.header import parse_header
from custom_components.cronkeeper.history import (
    DOWN,
    LATE_MISSED,
    MAX_RUNS,
    History,
)
from custom_components.cronkeeper.schedule import Schedule
from tests.common import BACKUP, GPU

PARIS = ZoneInfo("Europe/Paris")
T0 = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)


def test_rate_counts_missed_runs_and_ignores_skipped():
    history = History()
    for day in range(8):
        history.add_run(T0 + timedelta(days=day), "ok", 60.0, PARIS)
    history.add_run(T0 + timedelta(days=8), "failure", 120.0, PARIS)
    history.add_run(T0 + timedelta(days=8, hours=1), "skipped", 1.0, PARIS)
    history.add_missed([T0 + timedelta(days=9)], PARIS)
    stats = history.stats(T0 + timedelta(days=9, hours=1), PARIS)
    assert (stats.ok, stats.failure, stats.skipped, stats.missed) == (8, 1, 1, 1)
    assert stats.runs == 10
    assert stats.rate == 80.0  # 8 good runs out of 10 that count.
    # Skipped runs do not change the average duration.
    assert stats.average == round((8 * 60 + 120) / 9, 3)
    assert stats.duration_max == 120.0


def test_window_of_days():
    history = History()
    history.add_run(T0, "failure", 10.0, PARIS)
    history.add_run(T0 + timedelta(days=10), "ok", 10.0, PARIS)
    now = T0 + timedelta(days=10, hours=1)
    assert history.stats(now, PARIS).rate == 50.0
    assert history.stats(now, PARIS, 7).rate == 100.0
    assert History().stats(now, PARIS).rate is None
    assert History().stats(now, PARIS).average is None


def test_missed_runs_of_a_period_going_on_are_added():
    history = History()
    history.add_run(T0, "ok", None, PARIS)
    assert history.stats(T0, PARIS, missed_now=3).rate == 25.0


def test_periods_open_once_and_close():
    history = History()
    history.open(T0, LATE_MISSED)
    history.open(T0 + timedelta(hours=1), DOWN)  # Already open: kept as it was.
    assert history.open_period == T0
    assert history.open_kind == LATE_MISSED
    assert history.close(T0 + timedelta(hours=2)) == (T0, LATE_MISSED)
    assert history.open_period is None
    assert history.close(T0 + timedelta(hours=3)) is None
    runs, periods = history.window(T0 - timedelta(hours=1))
    assert runs == []
    assert periods == [[T0.timestamp(), (T0 + timedelta(hours=2)).timestamp(), LATE_MISSED]]


def test_prune_keeps_recent_runs_and_days():
    history = History()
    for minute in range(0, 3 * MAX_RUNS, 1):
        history.add_run(T0 + timedelta(minutes=minute), "ok", 1.0, PARIS)
    history.add_run(T0 - timedelta(days=120), "ok", 1.0, PARIS)
    history.open(T0 - timedelta(days=20), DOWN)
    history.close(T0 - timedelta(days=19))
    now = T0 + timedelta(minutes=3 * MAX_RUNS)
    history.prune(now)
    assert len(history.runs) == MAX_RUNS
    assert history.runs[-1][0] == (now - timedelta(minutes=1)).timestamp()
    assert history.periods == []
    assert history.first_day() is not None
    assert min(history.days) >= (now - timedelta(days=90)).date().isoformat()


def test_saved_and_read_again():
    history = History()
    history.add_run(T0, "partial", 5.5, PARIS)
    history.open(T0, LATE_MISSED)
    again = History.from_dict(history.as_dict())
    assert again == history
    # Anything unreadable is dropped rather than failing.
    broken = History.from_dict(
        {"runs": [[1, 2], [1.0, None, "boom"]], "periods": [[1, None]], "days": {"x": 3}}
    )
    assert broken == History()
    assert History.from_dict(None) == History()


def test_days_follow_the_local_time_zone():
    history = History()
    # 23:30 UTC on December 1st is already December 2nd in Paris.
    history.add_run(datetime(2026, 12, 1, 23, 30, tzinfo=UTC), "ok", None, PARIS)
    assert list(history.days) == ["2026-12-02"]


def test_due_between_cron_and_every():
    backup = Schedule.of(parse_header(BACKUP).header, PARIS)  # 03:00 Paris every day.
    start = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
    due = backup.due_between(start, start + timedelta(days=3))
    assert [moment.astimezone(UTC).hour for moment in due] == [2, 2, 2]
    assert due[0] == start  # The start itself is included.
    assert backup.due_between(start, start) == []
    assert len(backup.due_between(start, start + timedelta(days=30), limit=5)) == 5
    gpu = Schedule.of(parse_header(GPU).header, PARIS)  # Every 5 minutes.
    assert len(gpu.due_between(start, start + timedelta(minutes=30))) == 6
