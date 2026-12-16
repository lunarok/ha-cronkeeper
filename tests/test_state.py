"""Run history and status of a script."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.cronkeeper.header import Outcome, parse_header
from custom_components.cronkeeper.manager import parse_signal
from custom_components.cronkeeper.schedule import Schedule
from custom_components.cronkeeper.state import Event, Reason, ScriptState, Signal, Status

PARIS = ZoneInfo("Europe/Paris")
HEADER = parse_header(
    "# --- cronkeeper ---\n# id: nightly-backup\n# title: Nightly backup\n"
    "# cron: 0 3 * * * root /opt/nightly-backup.sh\n# grace: 30m\n# max_duration: 1h\n"
    "# result: json\n# result.fields: status(enum: ok|partial|failure|no_disk=skipped)\n"
    "# --- end ---\n"
).header
SCHEDULE = Schedule.of(HEADER, PARIS)
KNOWN = datetime(2026, 12, 1, tzinfo=PARIS)


def at(hour: int, minute: int = 0, day: int = 16) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=PARIS)


def run(state: ScriptState, event: Event, moment: datetime, **kwargs) -> bool:
    return state.apply(Signal(event=event, at=moment, **kwargs), HEADER)


def test_never_seen_then_late():
    state = ScriptState(known_since=at(0))
    assert state.status(at(2), SCHEDULE) == (Status.UNKNOWN, Reason.NEVER_SEEN)
    assert state.status(at(3, 40), SCHEDULE) == (Status.LATE, Reason.MISSED_RUN)


def test_start_then_ok():
    state = ScriptState(known_since=KNOWN)
    assert not run(state, Event.START, at(3), run_id="r1")
    assert state.status(at(3, 10), SCHEDULE) == (Status.RUNNING, Reason.RUNNING)
    assert run(state, Event.OK, at(3, 20), run_id="r1")
    assert state.last_duration == 1200
    assert state.last_success == at(3, 20)
    assert state.status(at(10), SCHEDULE) == (Status.OK, Reason.RUN_OK)


def test_running_too_long():
    state = ScriptState(known_since=KNOWN)
    run(state, Event.START, at(3))
    assert state.status(at(4, 1), SCHEDULE) == (Status.TOO_LONG, Reason.MAX_DURATION)


def test_finished_but_too_long():
    state = ScriptState(known_since=KNOWN)
    run(state, Event.OK, at(4, 30), duration=5400)
    assert state.status(at(10), SCHEDULE) == (Status.TOO_LONG, Reason.MAX_DURATION)


def test_failures():
    state = ScriptState(known_since=KNOWN)
    run(state, Event.FAIL, at(3, 5), message="disk full")
    assert state.status(at(10), SCHEDULE) == (Status.FAILED, Reason.FAIL_SIGNAL)
    assert state.last_message == "disk full"
    run(state, Event.OK, at(3, 5, day=17), exit_code=2)
    assert state.status(at(10, day=17), SCHEDULE) == (Status.FAILED, Reason.EXIT_CODE)
    run(state, Event.OK, at(3, 5, day=18), result={"status": "failure"})
    assert state.status(at(10, day=18), SCHEDULE) == (Status.FAILED, Reason.STATUS_FAILURE)
    # Back to normal with the next success.
    run(state, Event.OK, at(3, 5, day=19), exit_code=0, result={"status": "ok"})
    assert state.status(at(10, day=19), SCHEDULE) == (Status.OK, Reason.RUN_OK)


def test_partial_and_skipped():
    state = ScriptState(known_since=KNOWN)
    run(state, Event.OK, at(3, 5), result={"status": "partial"})
    assert state.status(at(10), SCHEDULE) == (Status.PARTIAL, Reason.RUN_PARTIAL)
    assert state.last_success == at(3, 5)
    run(state, Event.OK, at(3, 5, day=17), result={"status": "no_disk"})
    assert state.status(at(10, day=17), SCHEDULE) == (Status.OK, Reason.RUN_SKIPPED)
    assert state.last_outcome is Outcome.SKIPPED
    # A skipped run is not a success.
    assert state.last_success == at(3, 5)


def test_no_recent_success():
    header = parse_header(
        "# --- cronkeeper ---\n# id: usb\n# title: USB\n"
        "# cron: */10 * * * * root /opt/usb.sh\n# expect_success_within: 7d\n"
        "# result: json\n# result.fields: status(enum: ok|failure|no_disk=skipped)\n"
        "# --- end ---\n"
    ).header
    schedule = Schedule.of(header, PARIS)
    state = ScriptState(known_since=KNOWN)
    state.apply(Signal(Event.OK, at(9, 50), result={"status": "no_disk"}), header)
    assert state.status(at(9, 55), schedule) == (Status.LATE, Reason.NO_RECENT_SUCCESS)
    state.apply(Signal(Event.OK, at(10, 0), result={"status": "ok"}), header)
    assert state.status(at(10, 5), schedule) == (Status.OK, Reason.RUN_OK)


def test_pause():
    state = ScriptState(known_since=KNOWN, paused=True, paused_until=at(12))
    assert state.status(at(10), SCHEDULE) == (Status.PAUSED, Reason.PAUSED)
    assert not state.is_paused(at(12))
    assert ScriptState(known_since=KNOWN, paused=True).is_paused(at(23))


def test_retired_wins():
    state = ScriptState(known_since=KNOWN, retired=True)
    assert state.status(at(10), SCHEDULE) == (Status.RETIRED, Reason.RETIRED)


def test_log_lines_are_kept_short():
    state = ScriptState(known_since=KNOWN)
    run(state, Event.START, at(3))
    for number in range(30):
        run(state, Event.LOG, at(3, 1), message=f"line {number}")
    assert len(state.log) == 20
    assert state.log[-1] == "line 29"


def test_storage_round_trip():
    state = ScriptState(known_since=KNOWN)
    run(state, Event.START, at(3), run_id="r1")
    run(state, Event.OK, at(3, 20), run_id="r1", result={"status": "partial"})
    state.paused, state.paused_until = True, at(12)
    restored = ScriptState.from_dict(state.as_dict() | {"future_key": 1})
    assert restored == state


def test_parse_signal():
    now = at(3)
    signal = parse_signal({"event": "start", "run_id": "r1"}, b"", now)
    assert (signal.event, signal.run_id, signal.at) == (Event.START, "r1", now)
    # A plain call means ok; text is the message.
    signal = parse_signal({}, b"all done", now)
    assert (signal.event, signal.message) == (Event.OK, "all done")
    # Reserved keys, explicit result.
    signal = parse_signal(
        {}, b'{"event": "fail", "exit_code": "3", "duration": 12.5, "result": {"a": 1}}', now
    )
    assert (signal.event, signal.exit_code, signal.duration, signal.result) == (
        Event.FAIL,
        3,
        12.5,
        {"a": 1},
    )
    # A free JSON report (existing scripts) becomes the result.
    signal = parse_signal({}, b'{"status": "partial", "failed": ["usb"]}', now)
    assert signal.result == {"status": "partial", "failed": ["usb"]}
    assert parse_signal({}, b"[1, 2]", now).result == {"value": [1, 2]}
    for bad in ({"event": "boom"}, {"exit_code": "x"}):
        try:
            parse_signal(bad, b"", now)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_restart_keeps_running_run():
    state = ScriptState(known_since=KNOWN)
    run(state, Event.START, at(3), run_id="r1")
    restored = ScriptState.from_dict(state.as_dict())
    assert restored.status(at(3, 30), SCHEDULE) == (Status.RUNNING, Reason.RUNNING)
    assert restored.running_since == at(3)
    assert restored.known_since + timedelta(0) == KNOWN
