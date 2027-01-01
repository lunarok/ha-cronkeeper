"""Diagnostics: settings, what was read in each folder, probes; secrets masked."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data

from .const import TO_REDACT
from .probe import probe_to_dict

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import CronkeeperConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CronkeeperConfigEntry
) -> dict[str, Any]:
    """Return the entry options, the repositories and their scripts."""
    data = getattr(entry, "runtime_data", None)
    coordinators = data.coordinators if data else {}
    repositories = {}
    for subentry in entry.subentries.values():
        coordinator = coordinators.get(subentry.subentry_id)
        scan = coordinator.data if coordinator else None
        repositories[subentry.subentry_id] = {
            "type": subentry.subentry_type,
            "title": subentry.title,
            "data": async_redact_data(dict(subentry.data), TO_REDACT),
            "last_update_success": coordinator.last_update_success if coordinator else None,
            "files_read": scan.files_read if scan else None,
            "truncated": scan.truncated if scan else None,
            "scripts": {
                script_id: {
                    "path": script.path,
                    "version": script.version,
                    "cron": [line.expression for line in script.header.cron],
                    "every": str(script.header.every) if script.header.every else None,
                    "manual": script.header.manual,
                    "host": script.header.host,
                    "severity": script.header.severity,
                }
                for script_id, script in (scan.scripts.items() if scan else ())
            },
            "problems": [
                {
                    "file": item.path,
                    "line": item.error.line,
                    "code": item.error.code,
                    "field": item.error.field,
                    "warning": item.error.is_warning,
                }
                for item in (scan.errors if scan else ())
            ],
        }
    manager = data.manager if data else None
    return {
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "repositories": repositories,
        "states": {
            script_id: {
                "status": item.status,
                "reason": item.reason,
                "repository": item.repository,
                **{
                    key: value
                    for key, value in item.state.as_dict().items()
                    if key not in ("last_message", "last_result", "log", "fields")
                },
                # Values stay out (they may be private); when and why not, are kept.
                "fields": {
                    name: {"at": field.get("at"), "error": field.get("error")}
                    for name, field in item.state.fields.items()
                },
            }
            for script_id, item in (manager.scripts.items() if manager else ())
        },
        "silent_hosts": manager.silent_hosts if manager else {},
        # Key "": the scripts without a host. The last restart is the last of the list.
        "hosts": {host: state.as_dict() for host, state in manager.hosts.items()}
        if manager
        else {},
        "probes": {
            probe_id: {
                "status": item.status,
                "reason": item.reason,
                "from_file": item.from_file,
                "source": item.source,
                "definition": async_redact_data(probe_to_dict(item.probe), TO_REDACT),
                "state": item.state.as_dict(),
            }
            for probe_id, item in (data.probes.probes.items() if data else ())
        },
        "heartbeat": {
            "last_ping": data.heartbeat.last_ping,
            "last_success": data.heartbeat.last_success,
            "last_error": data.heartbeat.last_error,
        }
        if data and data.heartbeat
        else None,
    }
