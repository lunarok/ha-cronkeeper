"""Coordinator of a folder of scripts: reads it at an interval, reports header problems."""

from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_INCLUDE, CONF_PATH, CONF_SCAN_INTERVAL, DOMAIN
from .repository import ScanResult, scan_folder

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry, ConfigSubentry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

ISSUE_UNREADABLE = "repository_unreadable"


class RepositoryCoordinator(DataUpdateCoordinator[ScanResult]):
    """Read one folder of scripts."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry) -> None:
        """Prepare the coordinator of a repository subentry."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {subentry.title}",
            update_interval=timedelta(minutes=subentry.data[CONF_SCAN_INTERVAL]),
        )
        self.subentry = subentry
        self.folder = Path(subentry.data[CONF_PATH])
        self.patterns: list[str] = list(subentry.data[CONF_INCLUDE])
        self._issues: set[str] = set()

    async def _async_update_data(self) -> ScanResult:
        """Read the folder in the executor, then update the repairs."""
        if not await self.hass.async_add_executor_job(self.folder.is_dir):
            self._sync_issues({self._unreadable_issue()})
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="folder_unreadable",
                translation_placeholders={"path": str(self.folder)},
            )
        result = await self.hass.async_add_executor_job(scan_folder, self.folder, self.patterns)
        self._sync_issues(self._header_issues(result) | self._probe_issues(result))
        return result

    def _unreadable_issue(self) -> str:
        issue_id = f"{ISSUE_UNREADABLE}_{self.subentry.subentry_id}"
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_UNREADABLE,
            translation_placeholders={"folder": self.subentry.title, "path": str(self.folder)},
        )
        return issue_id

    def _header_issues(self, result: ScanResult) -> set[str]:
        """Create one repair per blocking header problem; return their ids."""
        created = set()
        for item in result.blocking:
            error = item.error
            digest = hashlib.sha1(
                f"{item.path}:{error.line}:{error.code}:{error.field}".encode(),
                usedforsecurity=False,
            ).hexdigest()[:12]
            issue_id = f"header_{self.subentry.subentry_id}_{digest}"
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=f"header_{error.code}",
                translation_placeholders={
                    "folder": self.subentry.title,
                    "file": item.path,
                    "line": str(error.line),
                    "field": error.field or "-",
                    "value": error.value or "-",
                },
            )
            created.add(issue_id)
        return created

    def _probe_issues(self, result: ScanResult) -> set[str]:
        """Create one repair per problem of the probes file; return their ids."""
        created = set()
        for error in result.probe_errors:
            digest = hashlib.sha1(
                f"{error.path}:{error.code}:{error.index}:{error.key}".encode(),
                usedforsecurity=False,
            ).hexdigest()[:12]
            issue_id = f"probes_{self.subentry.subentry_id}_{digest}"
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=f"probe_file_{error.code}",
                translation_placeholders={
                    "folder": self.subentry.title,
                    "file": error.path,
                    "index": str(error.index),
                    "id": error.probe_id or "-",
                    "field": error.key or "-",
                    "value": error.value or "-",
                },
            )
            created.add(issue_id)
        return created

    def _sync_issues(self, current: set[str]) -> None:
        for issue_id in self._issues - current:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        self._issues = current

    async def async_shutdown(self) -> None:
        """Remove the repairs of this folder: they come back at the next reading."""
        await super().async_shutdown()
        self._sync_issues(set())
