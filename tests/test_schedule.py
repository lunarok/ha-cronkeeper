"""Due times, grace and lateness."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.cronkeeper.header import parse_header
from custom_components.cronkeeper.schedule import Schedule

PARIS = ZoneInfo("Europe/Paris")


def schedule(*lines: str, tz=PARIS) -> Schedule:
    text = "# --- cronkeeper ---\n# id: job\n# title: Job\n"
    text += "".join(f"# {line}\n" for line in lines) + "# --- end ---\n"
    parsed = parse_header(text)
    assert parsed.errors == [], parsed.errors
    return Schedule.of(parsed.header, tz)


def at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def test_next_and_last_due_daily():
    s = schedule("cron: 0 3 * * * root /x")
    now = at("2026-12-16T10:00:00+01:00")
    assert s.next_after(now) == at("2026-12-17T03:00:00+01:00")
    assert s.last_due(now) == at("2026-12-16T03:00:00+01:00")
    # Exactly at the due time, the run is due now.
    assert s.last_due(at("2026-12-16T03:00:00+01:00")) == at("2026-12-16T03:00:00+01:00")


def test_header_timezone_wins():
    s = schedule("cron: 0 3 * * * root /x", "timezone: America/New_York", tz=UTC)
    assert s.next_after(at("2026-12-16T00:00:00+00:00")) == at("2026-12-16T03:00:00-05:00")


def test_several_lines_take_the_closest():
    s = schedule("cron: 0 3 * * * root /x", "cron: 30 12 * * * root /x --noon")
    now = at("2026-12-16T10:00:00+01:00")
    assert s.next_after(now) == at("2026-12-16T12:30:00+01:00")
    assert s.last_due(now) == at("2026-12-16T03:00:00+01:00")
    assert s.period(now) == timedelta(hours=9, minutes=30)


def test_daylight_saving_like_debian_cron():
    # 02:30 does not exist on 2026-03-29 in Paris: Debian cron runs it at 03:00.
    s = schedule("cron: 30 2 * * * root /x")
    assert s.next_after(at("2026-03-29T00:00:00+01:00")) == at("2026-03-29T03:00:00+02:00")


def test_default_grace_is_ten_percent_clamped():
    now = at("2026-12-16T10:00:00+01:00")
    assert schedule("cron: */5 * * * * root /x").grace(now) == timedelta(minutes=2)
    assert schedule("cron: 0 */4 * * * root /x").grace(now) == timedelta(minutes=24)
    assert schedule("cron: 0 3 * * * root /x").grace(now) == timedelta(hours=1)
    assert schedule("cron: 0 3 * * * root /x", "grace: 5m").grace(now) == timedelta(minutes=5)
    assert schedule("schedule: manual").grace(now) == timedelta(minutes=10)


def test_late_since():
    s = schedule("cron: 0 3 * * * root /x", "grace: 30m")
    known = at("2026-12-01T00:00:00+01:00")
    ran = at("2026-12-16T03:00:20+01:00")
    # Before the grace ends: not late yet.
    today = at("2026-12-16T00:00:00+01:00")
    assert s.late_since(at("2026-12-16T03:20:00+01:00"), None, today) is None
    # Never seen since Dec 1: late since the first missed run.
    assert s.late_since(at("2026-12-16T04:00:00+01:00"), None, known) == at(
        "2026-12-01T03:30:00+01:00"
    )
    # Seen yesterday: late since today's run plus the grace.
    yesterday = at("2026-12-15T03:00:10+01:00")
    assert s.late_since(at("2026-12-16T04:00:00+01:00"), yesterday, known) == at(
        "2026-12-16T03:30:00+01:00"
    )
    # A signal for this run (even a little early) clears it.
    assert s.late_since(at("2026-12-16T10:00:00+01:00"), ran, known) is None
    early = at("2026-12-16T02:59:30+01:00")
    assert s.late_since(at("2026-12-16T10:00:00+01:00"), early, known) is None
    # Yesterday's signal does not count for today.
    assert s.late_since(at("2026-12-16T10:00:00+01:00"), yesterday, known) is not None


def test_frequent_job_becomes_late():
    # Every minute, grace 1 min: the deadline must not move with each new due time.
    s = schedule("cron: * * * * * root /x", "grace: 1m")
    known = at("2026-12-01T00:00:00+01:00")
    last = at("2026-12-16T10:00:02+01:00")
    assert s.late_since(at("2026-12-16T10:01:30+01:00"), last, known) is None
    assert s.late_since(at("2026-12-16T10:05:00+01:00"), last, known) == at(
        "2026-12-16T10:02:00+01:00"
    )


def test_early_signal_tolerance_follows_period():
    # 48 s before the due time of a 10-minute job: that is the previous run.
    s = schedule("cron: */10 * * * * root /x")
    known = at("2026-12-01T00:00:00+01:00")
    early = at("2026-12-16T09:59:12+01:00")
    assert s.tolerance(early) == timedelta(seconds=30)
    assert s.late_since(at("2026-12-16T10:03:00+01:00"), early, known) == at(
        "2026-12-16T10:02:00+01:00"
    )
    # 20 s early is clock skew: it counts for the 10:00 run.
    skewed = at("2026-12-16T09:59:40+01:00")
    assert s.late_since(at("2026-12-16T10:03:00+01:00"), skewed, known) is None


def test_not_late_for_runs_before_watching():
    s = schedule("cron: 0 3 * * * root /x")
    known = at("2026-12-16T09:00:00+01:00")
    assert s.late_since(at("2026-12-16T10:00:00+01:00"), None, known) is None


def test_restart_does_not_create_false_alarm():
    # HA was down from 02:00 to 09:00; the script ran at 03:00 and its signal was
    # stored before the restart (or re-sent): the check only compares times.
    s = schedule("cron: 0 3 * * * root /x")
    known = at("2026-12-01T00:00:00+01:00")
    ran = at("2026-12-16T03:00:05+01:00")
    assert s.late_since(at("2026-12-16T09:00:00+01:00"), ran, known) is None


def test_every_interval():
    s = schedule("schedule: every 10m")
    last = at("2026-12-16T10:00:00+01:00")
    known = at("2026-12-01T00:00:00+01:00")
    assert s.next_after(at("2026-12-16T10:05:00+01:00"), last) == at("2026-12-16T10:10:00+01:00")
    assert s.next_after(at("2026-12-16T10:25:00+01:00"), last) == at("2026-12-16T10:30:00+01:00")
    assert s.late_since(at("2026-12-16T10:11:00+01:00"), last, known) is None
    assert s.late_since(at("2026-12-16T10:13:00+01:00"), last, known) == at(
        "2026-12-16T10:12:00+01:00"
    )
    # Never seen: nothing to compare with.
    assert s.late_since(at("2026-12-16T10:13:00+01:00"), None, known) is None


def test_manual_and_reboot_are_never_late():
    known = at("2026-12-01T00:00:00+01:00")
    now = at("2026-12-16T10:00:00+01:00")
    for s in (schedule("schedule: manual"), schedule("cron: @reboot root /x")):
        assert not s.is_periodic
        assert s.next_after(now) is None
        assert s.late_since(now, None, known) is None


def test_success_overdue():
    s = schedule("cron: */10 * * * * root /x", "expect_success_within: 7d")
    known = at("2026-12-01T00:00:00+01:00")
    assert s.success_overdue_since(at("2026-12-07T00:00:00+01:00"), None, known) is None
    assert s.success_overdue_since(at("2026-12-08T01:00:00+01:00"), None, known) == at(
        "2026-12-08T00:00:00+01:00"
    )
    success = at("2026-12-05T00:00:00+01:00")
    assert s.success_overdue_since(at("2026-12-11T00:00:00+01:00"), success, known) is None
    assert s.success_overdue_since(at("2026-12-13T00:00:00+01:00"), success, known) == at(
        "2026-12-12T00:00:00+01:00"
    )
    assert schedule("schedule: manual").success_overdue_since(at("2030-01-01"), None, known) is None
