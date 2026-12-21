"""The crontab of a folder of scripts, put together from their headers. Pure Python.

Each script declares its own ``cron`` lines; this module gathers those of a
folder in one text, grouped by host, ready to compare with ``crontab -l`` or
to paste. Two layouts:

- ``system``: the format of ``/etc/crontab`` and ``/etc/cron.d``, with the
  user column, as written in the headers;
- ``user``: the format of ``crontab -e``, without the user column, one block
  per user (each user has their own crontab).

The comment lines come from ``texts`` (translated by the caller).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from .header import Header

SYSTEM = "system"
USER = "user"
LAYOUTS = (SYSTEM, USER)


@dataclass(frozen=True, slots=True)
class FolderScript:
    """A script of the folder, as the crontab needs it."""

    script_id: str
    title: str
    path: str  # Relative to the folder.
    header: Header


def every_text(every: timedelta) -> str:
    """Return a period the way headers write it: ``90s``, ``5m``, ``2h``, ``7d``, ``1h30m``."""
    seconds = int(every.total_seconds())
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seconds >= size:
            parts.append(f"{seconds // size}{unit}")
            seconds %= size
    return "".join(parts) or "0s"


def lines_of(scripts: Iterable[FolderScript]) -> list[dict[str, Any]]:
    """Return one entry per cron line, and one per script without any (cron is None)."""
    found: list[dict[str, Any]] = []
    for script in sorted(scripts, key=lambda item: (item.header.host or "", item.path)):
        header = script.header
        base = {
            "script_id": script.script_id,
            "title": script.title,
            "file": script.path,
            "host": header.host,
        }
        if not header.cron:
            schedule = every_text(header.every) if header.every else None
            found.append({**base, "cron": None, "every": schedule, "manual": header.manual})
            continue
        found.extend(
            {
                **base,
                "cron": line.expression,
                "user": line.user,
                "command": " ".join(line.command.split()),
            }
            for line in header.cron
        )
    return found


def render(
    folder: str,
    path: str,
    scripts: Iterable[FolderScript],
    layout: str,
    *,
    text: Callable[..., str],
    generated: str,
) -> str:
    """Return the crontab of a folder as text.

    ``text(key, **values)`` returns a translated comment (keys ``crontab_*``).
    """
    entries = lines_of(scripts)
    out = [
        f"# {text('crontab_header', folder=folder, path=path, date=generated)}",
        f"# {text('crontab_hint')}",
    ]
    if not entries:
        out += ["", f"# {text('crontab_empty')}"]
        return "\n".join(out) + "\n"
    hosts: dict[str | None, list[dict[str, Any]]] = {}
    for entry in entries:
        hosts.setdefault(entry["host"], []).append(entry)
    for host, host_entries in hosts.items():
        out.append("")
        title = text("crontab_host", host=host) if host else text("crontab_no_host")
        out.append(f"# ===== {title} =====")
        if layout == USER:
            out += _user_blocks(host_entries, text)
        else:
            out += _block(host_entries, text, with_user=True)
    return "\n".join(out) + "\n"


def _user_blocks(entries: list[dict[str, Any]], text: Callable[..., str]) -> list[str]:
    out: list[str] = []
    users = sorted({entry["user"] for entry in entries if entry["cron"] is not None})
    for user in users:
        out.append(f"# --- {text('crontab_user', user=user)} ---")
        out += _block(
            [entry for entry in entries if entry["cron"] is not None and entry["user"] == user],
            text,
            with_user=False,
        )
    without = [entry for entry in entries if entry["cron"] is None]
    if without:
        out += _block(without, text, with_user=False)
    return out


def _block(entries: list[dict[str, Any]], text: Callable[..., str], with_user: bool) -> list[str]:
    out: list[str] = []
    previous: str | None = None
    for entry in entries:
        if entry["script_id"] != previous:
            out.append(f"# {entry['title']} ({entry['file']})")
            previous = entry["script_id"]
        if entry["cron"] is None:
            if entry["every"]:
                out.append(f"# {text('crontab_every', every=entry['every'])}")
            else:
                out.append(f"# {text('crontab_manual')}")
            continue
        columns = [entry["cron"], entry["user"]] if with_user else [entry["cron"]]
        out.append(" ".join([*columns, entry["command"]]))
    return out
