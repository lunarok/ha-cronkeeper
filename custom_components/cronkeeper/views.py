"""What the card and the actions show: the overview of everything watched, and the crontabs.

Both are built on demand from the managers; nothing here is saved.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SUBENTRY_REPOSITORY
from .crontab import LAYOUTS, FolderScript, lines_of, render
from .history import SHORT_STATS_DAYS
from .notifier import async_texts
from .probe_manager import probe_key
from .state import Status

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import CronkeeperConfigEntry
    from .manager import Watched
    from .probe_manager import WatchedProbe

MAX_HOURS = 7 * 24


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _entity_id(hass: HomeAssistant, entry: CronkeeperConfigEntry, unique_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{unique_id}")


def overview(hass: HomeAssistant, entry: CronkeeperConfigEntry, hours: int) -> dict[str, Any]:
    """Return everything the card shows, with the runs of the last ``hours`` hours."""
    data = entry.runtime_data
    manager, probes = data.manager, data.probes
    language = manager.language
    now = dt_util.utcnow()
    since = now - timedelta(hours=max(1, min(hours, MAX_HOURS)))
    items = [
        _script(hass, entry, script_id, item, since=since, language=language)
        for script_id, item in manager.scripts.items()
        if item.status is not Status.RETIRED
    ]
    items += [_probe(hass, entry, item, since) for item in probes.probes.values()]
    folders = [
        {
            "id": subentry_id,
            "title": subentry.title,
            "scripts": sum(
                1
                for item in manager.scripts.values()
                if item.repository == subentry_id and item.status is not Status.RETIRED
            ),
        }
        for subentry_id, subentry in entry.subentries.items()
        if subentry.subentry_type == SUBENTRY_REPOSITORY
    ]
    return {
        "entry_id": entry.entry_id,
        "title": entry.title,
        "now": now.isoformat(),
        "since": since.isoformat(),
        "language": language,
        "items": items,
        "folders": folders,
        "silent_hosts": sorted(manager.silent_hosts),
    }


def _script(
    hass: HomeAssistant,
    entry: CronkeeperConfigEntry,
    script_id: str,
    item: Watched,
    *,
    since: datetime,
    language: str,
) -> dict[str, Any]:
    manager = entry.runtime_data.manager
    header, state = item.header, item.state
    runs, periods = item.history.window(since)
    stats = manager.stats(item)
    return {
        "key": script_id,
        "kind": item.kind,
        "id": script_id,
        "title": manager.title(item),
        "description": header.text("description", language),
        "expected": header.text("expected", language),
        "host": header.host,
        "tags": list(header.tags),
        "folder": item.repository,
        "folder_title": entry.subentries[item.repository].title,
        "file": item.path,
        "cron": [line.normalized() for line in header.cron],
        "status": item.status,
        "reason": item.reason,
        "severity": header.severity,
        "problem": item.is_problem,
        "acknowledged": state.acknowledged,
        "message": item.message,
        "last_run": _iso(state.last_end),
        "last_success": _iso(state.last_success),
        "next_run": _iso(manager.next_run(item)),
        "running_since": _iso(state.running_since),
        "duration": state.last_duration,
        "stats": {
            **stats.as_dict(),
            "rate_7d": manager.stats(item, SHORT_STATS_DAYS).rate,
        },
        "runs": runs,
        "periods": periods,
        "entity_id": _entity_id(hass, entry, f"{script_id}_status"),
    }


def _probe(
    hass: HomeAssistant, entry: CronkeeperConfigEntry, item: WatchedProbe, since: datetime
) -> dict[str, Any]:
    probes = entry.runtime_data.probes
    probe, state = item.probe, item.state
    _, periods = state.history.window(since)
    stats = probes.stats(item)
    source = entry.subentries.get(item.source)
    return {
        "key": item.key,
        "kind": item.kind,
        "id": probe.id,
        "title": probes.title(item),
        "description": f"{probe.type}: {probe.target}",
        "expected": None,
        "host": probe.device,
        "tags": list(probe.tags),
        "folder": item.source if item.from_file else None,
        "folder_title": source.title if item.from_file and source else None,
        "type": probe.type,
        "status": item.status,
        "reason": item.reason,
        "severity": probe.severity,
        "problem": item.is_problem,
        "acknowledged": state.acknowledged,
        "message": item.message,
        "last_run": _iso(state.last_check),
        "last_success": _iso(state.last_ok),
        "next_run": _iso(item.next_check),
        "running_since": None,
        "duration": state.response_time,
        "stats": {
            **stats.as_dict(),
            "rate_7d": probes.stats(item, SHORT_STATS_DAYS).rate,
        },
        "runs": [],
        "periods": periods,
        "entity_id": _entity_id(hass, entry, f"{probe_key(probe.id)}_probe_status"),
    }


def find_folders(entry: CronkeeperConfigEntry, folder: str | None) -> list[str]:
    """Return the folder subentries matching an id, a title or a path (all without one)."""
    found = []
    for subentry_id, subentry in entry.subentries.items():
        if subentry.subentry_type != SUBENTRY_REPOSITORY:
            continue
        names = {subentry_id, subentry.title.casefold(), str(subentry.data.get("path", ""))}
        if folder is None or folder in names or folder.casefold() in names:
            found.append(subentry_id)
    return found


async def async_crontabs(
    hass: HomeAssistant, entry: CronkeeperConfigEntry, folders: list[str]
) -> list[dict[str, Any]]:
    """Return the crontab of each folder: its lines, and its text in both layouts."""
    texts = await async_texts(hass)

    def text(key: str, **values: Any) -> str:
        template = texts.get(f"exceptions.text_{key}.message", key)
        try:
            return template.format(**values)
        except (KeyError, IndexError):
            return template

    manager = entry.runtime_data.manager
    generated = dt_util.now().strftime("%Y-%m-%d %H:%M")
    result = []
    for subentry_id in folders:
        subentry = entry.subentries[subentry_id]
        path = str(subentry.data.get("path", ""))
        scripts = [
            FolderScript(script_id, manager.title(item), item.path, item.header)
            for script_id, item in manager.scripts.items()
            if item.repository == subentry_id and item.status is not Status.RETIRED
        ]
        result.append(
            {
                "id": subentry_id,
                "title": subentry.title,
                "path": path,
                "scripts": len(scripts),
                "lines": lines_of(scripts),
                "text": {
                    layout: render(
                        subentry.title, path, scripts, layout, text=text, generated=generated
                    )
                    for layout in LAYOUTS
                },
            }
        )
    return result
