"""Cronkeeper call library for Python scripts (standard library only).

Copy this file next to your scripts (or on the PYTHONPATH), write
/etc/cronkeeper.conf (readable by the users that run the scripts only)::

    CRONKEEPER_URL=http://192.0.2.10:8123
    CRONKEEPER_TOKEN=the-webhook-secret-of-the-folder

then, in a script that has a Cronkeeper header::

    import cronkeeper

    with cronkeeper.run() as job:          # start, then ok, or fail on an exception
        job.log("dump done")
        job.data({"disks": {"sda": {"temp": 38}}})   # fields only, at any time
        job.result = {"status": "ok", "size": 12.5}

or call ``cronkeeper.start()``, ``cronkeeper.ok(message, result)``,
``cronkeeper.fail(message, exit_code)``, ``cronkeeper.log(message)`` and
``cronkeeper.data(result)`` yourself.

The script id is read from the header of the main script, or from
``CRONKEEPER_ID``. Calls are short (5 s), retried twice, and never raise:
monitoring must not break the job.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

TIMEOUT = 5
RETRIES = 2
_ID = re.compile(r"^\W*id:\s*([a-z0-9-]+)", re.MULTILINE)
_BLOCK = re.compile(r"-{3}\s*cronkeeper\s*-{3}(.*?)-{3}\s*end\s*-{3}", re.DOTALL | re.IGNORECASE)
_state: dict[str, Any] = {}


def _config() -> tuple[str, str, str] | None:
    values = {
        key: os.environ.get(key, "")
        for key in ("CRONKEEPER_URL", "CRONKEEPER_TOKEN", "CRONKEEPER_ID")
    }
    path = Path(os.environ.get("CRONKEEPER_CONF", "/etc/cronkeeper.conf"))
    if not (values["CRONKEEPER_URL"] and values["CRONKEEPER_TOKEN"]):
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                key, sep, value = line.partition("=")
                if sep and key.strip() in values and not values[key.strip()]:
                    values[key.strip()] = value.strip()
        except OSError:
            pass
    if not values["CRONKEEPER_ID"]:
        main = getattr(sys.modules.get("__main__"), "__file__", None) or sys.argv[0]
        try:
            head = Path(main).read_text(encoding="utf-8", errors="replace")[:65536]
        except OSError:
            head = ""
        block = _BLOCK.search(head)
        found = _ID.search(block.group(1)) if block else None
        values["CRONKEEPER_ID"] = found.group(1) if found else ""
    if not all(values.values()):
        return None
    return values["CRONKEEPER_URL"].rstrip("/"), values["CRONKEEPER_TOKEN"], values["CRONKEEPER_ID"]


def _send(event: str, **fields: Any) -> None:
    config = _config()
    if config is None:
        return
    url, token, script_id = config
    body = {"event": event, "run_id": _state.get("run_id"), **fields}
    data = json.dumps({k: v for k, v in body.items() if v is not None}, default=str).encode()
    request = urllib.request.Request(
        f"{url}/api/webhook/cronkeeper_{script_id}",
        data=data,
        headers={"Content-Type": "application/json", "X-Cronkeeper-Token": token},
        method="POST",
    )
    for attempt in range(RETRIES + 1):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT):
                return
        except Exception:
            if attempt < RETRIES:
                time.sleep(1 + attempt)


def _duration() -> float | None:
    started = _state.get("started")
    return round(time.monotonic() - started, 3) if started is not None else None


def start() -> None:
    """Report the start of a run."""
    _state["started"] = time.monotonic()
    _state["run_id"] = f"{time.strftime('%Y%m%d%H%M%S')}-{os.getpid()}"
    _send("start")


def log(message: str) -> None:
    """Report a line of progress (the last 20 are shown)."""
    _send("log", message=str(message))


def ok(message: str | None = None, result: dict[str, Any] | None = None) -> None:
    """Report a successful run, with an optional JSON result."""
    _send("ok", exit_code=0, duration=_duration(), message=message, result=result)


def fail(
    message: str | None = None, exit_code: int = 1, result: dict[str, Any] | None = None
) -> None:
    """Report a failed run."""
    _send("fail", exit_code=exit_code, duration=_duration(), message=message, result=result)


def data(result: dict[str, Any]) -> None:
    """Report data only: update the result fields without starting or ending a run."""
    _send("data", result=result)


class _Job:
    def __init__(self) -> None:
        self.result: dict[str, Any] | None = None
        self.message: str | None = None

    @staticmethod
    def log(message: str) -> None:
        log(message)

    @staticmethod
    def data(result: dict[str, Any]) -> None:
        data(result)


@contextmanager
def run() -> Iterator[_Job]:
    """Report start, then ok, or fail when an exception escapes (it is re-raised)."""
    job = _Job()
    start()
    try:
        yield job
    except SystemExit as err:
        code = err.code if isinstance(err.code, int) else (0 if err.code is None else 1)
        if code == 0:
            ok(job.message, job.result)
        else:
            fail(job.message or f"exit code {code}", code, job.result)
        raise
    except BaseException as err:
        fail(f"{type(err).__name__}: {err}", 1, job.result)
        raise
    else:
        ok(job.message, job.result)
