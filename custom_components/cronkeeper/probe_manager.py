"""The active probes of a config entry: where they come from, when they run, their states.

Probes come from "probe" subentries and from the ``cronkeeper.yaml`` file of
folders of scripts; a subentry wins over a file for the same id. A ticker
starts the checks that are due, spread over time (each probe has its own
offset) and a few at a time. States are saved, with the definitions read from
files (so that a folder unreadable at start-up does not remove its probes).
"""

from __future__ import annotations

import asyncio
import logging
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.ssl import get_default_context

from .checks import async_check
from .const import (
    DOMAIN,
    EVENT_STATUS_CHANGED,
    KIND_PROBE,
    PROBE_KEY_PREFIX,
    SUBENTRY_PROBE,
)
from .history import DOWN, FAILURE, OK, Stats
from .manager import signal_update
from .probe import (
    CheckResult,
    InvalidProbe,
    Probe,
    ProbeState,
    ProbeStatus,
    parse_probe,
    probe_to_dict,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .header import Severity
    from .repository import ScanResult

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
SAVE_DELAY = 5
TICK = timedelta(seconds=5)
MAX_PARALLEL = 4
# The first check after start-up waits up to this long, depending on the probe id.
MAX_START_OFFSET = 60


def probe_key(probe_id: str) -> str:
    """Return the key of a probe among everything watched."""
    return f"{PROBE_KEY_PREFIX}{probe_id}"


@dataclass(slots=True)
class WatchedProbe:
    """A probe, where it comes from, and what is known of its checks."""

    probe: Probe
    source: str  # Subentry id: of the probe, or of the folder whose file declares it.
    from_file: bool
    state: ProbeState
    status: ProbeStatus = ProbeStatus.UNKNOWN
    reason: str = "never_checked"
    next_check: datetime | None = None
    running: bool = field(default=False, compare=False)

    kind: ClassVar[str] = KIND_PROBE

    @property
    def key(self) -> str:
        """Return the key of the probe among everything watched."""
        return probe_key(self.probe.id)

    @property
    def is_problem(self) -> bool:
        """Return True when the probe is down."""
        return self.status is ProbeStatus.DOWN

    @property
    def severity(self) -> Severity:
        """Return the severity of a problem of this probe."""
        return self.probe.severity

    @property
    def acknowledged(self) -> bool:
        """Return True when the current problem was acknowledged."""
        return self.state.acknowledged

    @property
    def host(self) -> str:
        """Return the device of the probe (its group, or the host it checks)."""
        return self.probe.device

    @property
    def tags(self) -> tuple[str, ...]:
        """Return the tags of the probe."""
        return self.probe.tags

    @property
    def docs(self) -> str | None:
        """Return the documentation link of the probe."""
        return self.probe.docs

    @property
    def message(self) -> str | None:
        """Return what the last failed check found."""
        return self.state.last_detail if self.state.last_error else None

    def label(self, language: str | None) -> str:
        """Return the title in a language."""
        return self.probe.text(language)

    def expected(self, language: str | None) -> str | None:
        """Probes have no expected text."""
        return None


def probe_signature(probes: dict[str, WatchedProbe]) -> tuple:
    """Return what decides the entities: when it changes, the entry is reloaded."""
    return tuple(sorted((pid, item.probe.type, item.probe.device) for pid, item in probes.items()))


class ProbeManager:
    """Everything about the probes of one config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Prepare the manager; call :meth:`async_load` next."""
        self.hass = hass
        self.entry = entry
        self.probes: dict[str, WatchedProbe] = {}
        self._from_files: dict[str, dict[str, Probe]] = {}  # Folder subentry id -> probes.
        self._states: dict[str, ProbeState] = {}
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.probes"
        )
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._semaphore = asyncio.Semaphore(MAX_PARALLEL)
        self._signature: tuple | None = None
        self._tasks: set[asyncio.Task] = set()

    # --- Life cycle ------------------------------------------------------------------------

    async def async_load(self) -> None:
        """Restore the states and the probes read from files before the restart."""
        stored = await self._store.async_load() or {}
        for probe_id, data in stored.get("probes", {}).items():
            try:
                self._states[probe_id] = ProbeState.from_dict(data["state"])
            except (KeyError, TypeError, ValueError):
                _LOGGER.warning("Saved state of probe %s is unreadable", probe_id)
            file = data.get("file")
            if not file or file.get("repository") not in self.entry.subentries:
                continue
            try:
                probe = parse_probe(file["definition"])
            except (InvalidProbe, KeyError, TypeError):
                continue
            self._from_files.setdefault(file["repository"], {})[probe_id] = probe
        self._rebuild()

    @callback
    def async_start(self) -> None:
        """Start checking."""
        self._signature = probe_signature(self.probes)
        now = dt_util.utcnow()
        for item in self.probes.values():
            self._plan_first(item, now)
            self._evaluate(item, now)
        self._unsubscribe.append(async_track_time_interval(self.hass, self._tick, TICK))

    async def async_stop(self) -> None:
        """Stop checking and save."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        for task in list(self._tasks):
            task.cancel()
        await self._store.async_save(self._data_to_save())

    # --- Definitions -------------------------------------------------------------------------

    def _rebuild(self) -> None:
        """Merge subentries and files into :attr:`probes`, keeping the states."""
        definitions: dict[str, tuple[Probe, str, bool]] = {}
        for repository, probes in self._from_files.items():
            for probe_id, probe in probes.items():
                definitions.setdefault(probe_id, (probe, repository, True))
        for subentry_id, subentry in self.entry.subentries.items():
            if subentry.subentry_type != SUBENTRY_PROBE:
                continue
            try:
                probe = parse_probe(dict(subentry.data))
            except InvalidProbe as err:
                _LOGGER.error("Probe %s is invalid (%s)", subentry.title, err)
                continue
            definitions[probe.id] = (probe, subentry_id, False)  # The interface wins.
        now = dt_util.utcnow()
        for probe_id in list(self.probes):
            if probe_id not in definitions:
                self._states[probe_id] = self.probes.pop(probe_id).state
        for probe_id, (probe, source, from_file) in definitions.items():
            current = self.probes.get(probe_id)
            if current is not None:
                changed = current.probe != probe
                current.probe, current.source, current.from_file = probe, source, from_file
                if changed and self._signature is not None:
                    self._plan_first(current, now)
                continue
            state = self._states.pop(probe_id, None) or ProbeState(known_since=now)
            item = WatchedProbe(probe=probe, source=source, from_file=from_file, state=state)
            item.status, item.reason = state.status(now)
            self.probes[probe_id] = item
            if self._signature is not None:
                self._plan_first(item, now)

    @callback
    def async_update_file(self, repository: str, scan: ScanResult) -> bool:
        """Take the probes of a folder's file into account.

        A probe whose new definition is invalid keeps its former one, and an
        unreadable file keeps them all (a repair tells what is wrong). Return
        True when the entities must change.
        """
        previous = self._from_files.get(repository, {})
        if any(error.code == "syntax" for error in scan.probe_errors):
            return False  # Unreadable file: keep every probe as it was.
        probes = dict(scan.probes)
        for probe_id in scan.invalid_probes:
            if probe_id in previous and probe_id not in probes:
                probes[probe_id] = previous[probe_id]
        if scan.probe_file is None and not probes:
            self._from_files.pop(repository, None)
        else:
            self._from_files[repository] = probes
        self._rebuild()
        self._save()
        if self._signature is None:
            return False
        async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))
        return probe_signature(self.probes) != self._signature

    # --- Checks ------------------------------------------------------------------------------

    def _plan_first(self, item: WatchedProbe, now: datetime) -> None:
        offset = zlib.crc32(item.probe.id.encode()) % min(item.probe.interval, MAX_START_OFFSET)
        first = now + timedelta(seconds=offset)
        last = item.state.last_check
        if last is not None:
            first = max(first, last + timedelta(seconds=item.probe.interval))
        item.next_check = first

    @callback
    def _tick(self, _now: datetime | None = None) -> None:
        now = dt_util.utcnow()
        local = dt_util.as_local(now)
        for item in self.probes.values():
            self._evaluate(item, now)
            if item.running or item.next_check is None or item.next_check > now:
                continue
            if item.state.is_paused(now) or item.probe.in_maintenance(local):
                item.next_check = now + timedelta(seconds=item.probe.interval)
                continue
            self._launch(item)

    def _launch(self, item: WatchedProbe) -> asyncio.Task:
        item.running = True
        task = self.hass.async_create_background_task(
            self._async_run(item), f"{DOMAIN} probe {item.probe.id}"
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _async_run(self, item: WatchedProbe) -> None:
        probe = item.probe
        try:
            async with self._semaphore:
                result = await async_check(
                    probe,
                    lambda verify: async_get_clientsession(self.hass, verify_ssl=verify),
                    get_default_context,
                )
        finally:
            item.running = False
        if self.probes.get(probe.id) is not item:
            return  # Removed or replaced meanwhile.
        self.async_record(item, result)

    @callback
    def async_record(self, item: WatchedProbe, result: CheckResult) -> None:
        """Record the result of a check and plan the next one."""
        now = dt_util.utcnow()
        item.state.apply(result, item.probe, now)
        history = item.state.history
        history.add_run(
            now,
            OK if result.ok else FAILURE,
            result.response_time,
            dt_util.get_default_time_zone(),
            keep=False,
        )
        history.prune(now)
        item.next_check = now + timedelta(seconds=item.probe.interval)
        self._save()
        self._evaluate(item, now, force_update=True)

    async def async_check_now(self, probe_ids: list[str]) -> None:
        """Check these probes now, and wait for the results."""
        tasks = [
            self._launch(self.probes[pid])
            for pid in probe_ids
            if pid in self.probes and not self.probes[pid].running
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # --- Statuses ----------------------------------------------------------------------------

    def _evaluate(self, item: WatchedProbe, now: datetime, force_update: bool = False) -> None:
        if item.state.paused and not item.state.is_paused(now):
            item.state.paused = False
            item.state.paused_until = None
            force_update = True
        status, reason = item.state.status(now)
        if (status, reason) != (item.status, item.reason):
            previous = item.status
            item.status, item.reason = status, str(reason)
            force_update = True
            if status is not ProbeStatus.DOWN:
                item.state.acknowledged = False
            self._track_period(item, now)
            self.hass.bus.async_fire(
                EVENT_STATUS_CHANGED,
                {
                    "id": item.probe.id,
                    "kind": KIND_PROBE,
                    "title": self.title(item),
                    "old_status": previous,
                    "new_status": status,
                    "reason": item.reason,
                    "severity": item.probe.severity,
                    "host": item.probe.device,
                },
            )
        if force_update:
            async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))

    def _track_period(self, item: WatchedProbe, now: datetime) -> None:
        """Start or end a period down."""
        history = item.state.history
        if item.status is ProbeStatus.DOWN:
            if history.open_period is None:
                history.open(min(item.state.down_since or now, now), DOWN)
                self._save()
        elif history.close(now) is not None:
            history.prune(now)
            self._save()

    def stats(self, item: WatchedProbe, days: int | None = None) -> Stats:
        """Return the availability and average response time of a probe."""
        now = dt_util.utcnow()
        zone = dt_util.get_default_time_zone()
        if days is None:
            return item.state.history.stats(now, zone)
        return item.state.history.stats(now, zone, days)

    # --- Actions -----------------------------------------------------------------------------

    @callback
    def async_pause(self, probe_id: str, duration: timedelta | None) -> None:
        """Pause a probe, for a while or until resumed."""
        state = self.probes[probe_id].state
        state.paused = True
        state.paused_until = dt_util.utcnow() + duration if duration else None
        self._save()
        self._evaluate(self.probes[probe_id], dt_util.utcnow(), force_update=True)

    @callback
    def async_resume(self, probe_id: str) -> None:
        """Resume a probe, and check it soon."""
        item = self.probes[probe_id]
        item.state.paused = False
        item.state.paused_until = None
        item.next_check = dt_util.utcnow()
        self._save()
        self._evaluate(item, dt_util.utcnow(), force_update=True)

    @callback
    def async_acknowledge(self, probe_id: str) -> None:
        """Acknowledge the current problem of a probe, until it is back up."""
        item = self.probes[probe_id]
        if item.is_problem:
            item.state.acknowledged = True
            self._save()
            async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))

    # --- Helpers -----------------------------------------------------------------------------

    def title(self, item: WatchedProbe) -> str:
        """Return the title of a probe in the language of Home Assistant."""
        return item.label((self.hass.config.language or "en").split("-")[0])

    def problems(self) -> list[str]:
        """Return the ids of the probes that are down."""
        return sorted(pid for pid, item in self.probes.items() if item.is_problem)

    def _save(self) -> None:
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

    def _data_to_save(self) -> dict[str, Any]:
        probes: dict[str, Any] = {
            pid: {"state": state.as_dict(), "file": None} for pid, state in self._states.items()
        }
        for pid, item in self.probes.items():
            probes[pid] = {
                "state": item.state.as_dict(),
                "file": {"repository": item.source, "definition": probe_to_dict(item.probe)}
                if item.from_file
                else None,
            }
        return {"probes": probes}
