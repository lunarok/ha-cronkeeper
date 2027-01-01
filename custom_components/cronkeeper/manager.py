"""The scripts watched by Cronkeeper: their webhooks, states and statuses.

The repository coordinators say which scripts exist; the manager keeps one
:class:`Watched` per script id, receives the webhooks, saves the states, and
re-evaluates every status at a short interval (a script becomes late with no
signal at all). Entities read the manager and listen to its dispatcher signal.
"""

from __future__ import annotations

import hmac
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar

from aiohttp import web
from homeassistant.components import webhook
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .const import (
    CONF_LOCAL_ONLY,
    CONF_STARTUP_GRACE,
    CONF_WEBHOOK_SECRET,
    DEFAULT_STARTUP_GRACE_MIN,
    DOMAIN,
    EVENT_HOST_RESTARTED,
    EVENT_HOST_STATUS_CHANGED,
    EVENT_RUN_FINISHED,
    EVENT_STATUS_CHANGED,
    HOST_KEY_PREFIX,
    ISSUE_DUPLICATE_SCRIPT,
    ISSUE_INVALID_FIELD,
    ISSUE_SCRIPT_RETIRED,
    KIND_SCRIPT,
    MAX_BODY_BYTES,
    TOKEN_HEADER,
)
from .header import Header, Severity, parse_header, set_default_timezone
from .history import LATE_MISSED, LATE_SUCCESS, History, Stats
from .outage import (
    JUST_DUE,
    MIN_MISSING,
    NO_EXCUSE,
    ExcusedReason,
    Excuses,
    HostState,
    Restart,
    silence_needed,
)
from .schedule import Schedule
from .state import PROBLEMS, Event, Reason, ScriptState, Signal, Status

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .repository import ScanResult

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
SAVE_DELAY = 5
# The run history changes at every run and is bigger: it is saved less often.
HISTORY_SAVE_DELAY = 60
# Runs missed during a late period still going on: counted up to this many.
MAX_MISSED_COUNT = 1000
EVALUATE_INTERVAL = timedelta(seconds=30)
# A host is silent when at least this many of its scripts missed a run (see below).
SILENT_HOST_MIN_LATE = 2
# A start time reported later than this is kept, but no longer worth telling.
RECENT_RESTART = timedelta(hours=1)
RESERVED_KEYS = frozenset({"event", "exit_code", "duration", "message", "run_id", "result"})


def signal_update(entry_id: str) -> str:
    """Return the dispatcher signal sent when statuses or values change."""
    return f"{DOMAIN}_{entry_id}_update"


def webhook_id_for(script_id: str) -> str:
    """Return the webhook id of a script (its URL is /api/webhook/<id>)."""
    return f"{DOMAIN}_{script_id}"


@dataclass(slots=True)
class Watched:
    """A script, where it comes from, and what is known of its runs."""

    header: Header
    repository: str  # Subentry id of the folder it was read from.
    path: str
    version: str
    state: ScriptState
    schedule: Schedule
    status: Status = Status.UNKNOWN
    reason: Reason = Reason.NEVER_SEEN
    history: History = field(default_factory=History)
    # What the host of the script excuses, and the run excused now (until when, and why).
    excuses: Excuses = NO_EXCUSE
    excused: tuple[datetime, ExcusedReason] | None = None

    kind: ClassVar[str] = KIND_SCRIPT

    @property
    def is_problem(self) -> bool:
        """Return True when the status is a problem."""
        return self.status in PROBLEMS

    @property
    def key(self) -> str:
        """Return the key of the script among everything watched (its id)."""
        return self.header.id

    @property
    def severity(self) -> Severity:
        """Return the severity of a problem of this script."""
        return self.header.severity

    @property
    def acknowledged(self) -> bool:
        """Return True when the current problem was acknowledged."""
        return self.state.acknowledged

    @property
    def host(self) -> str | None:
        """Return the host of the script."""
        return self.header.host

    @property
    def tags(self) -> tuple[str, ...]:
        """Return the tags of the script."""
        return self.header.tags

    @property
    def docs(self) -> str | None:
        """Return the documentation link of the script."""
        return self.header.docs

    @property
    def message(self) -> str | None:
        """Return the last message, worth showing next to a failure."""
        if self.status in (Status.FAILED, Status.PARTIAL):
            return self.state.last_message
        return None

    def first_missed(self) -> datetime | None:
        """Return the first due time with no signal since the last one, excused runs aside."""
        return self.schedule.first_missed(
            self.state.last_signal, self.state.known_since, self.excuses
        )

    def excused_at(self, now: datetime) -> tuple[datetime, ExcusedReason] | None:
        """Return until when a run missed by the script is excused and why, or None."""
        state = self.state
        if state.retired or state.is_paused(now):
            return None
        due = self.schedule.first_missed(state.last_signal, state.known_since)
        if due is None or due > now:
            return None
        restart = self.excuses.restart_covering(due)
        if restart is not None and now <= restart.until:
            down = due <= restart.started
            return restart.until, (ExcusedReason.HOST_DOWN if down else ExcusedReason.HOST_STARTUP)
        due = self.first_missed()
        if due is None or now < due + self.schedule.grace(now):
            return None
        held_until = self.excuses.hold(due)
        if held_until is None or now >= held_until:
            return None
        return held_until, ExcusedReason.HOST_DOWN

    def label(self, language: str | None) -> str:
        """Return the title in a language."""
        return self.header.text("title", language) or self.header.id

    def expected(self, language: str | None) -> str | None:
        """Return the expected result in a language."""
        return self.header.text("expected", language)


def entity_signature(watched: dict[str, Watched]) -> tuple:
    """Return what decides the entities: when it changes, the entry is reloaded."""
    return tuple(
        sorted(
            (
                script_id,
                item.repository,
                item.header.host,
                item.header.all_fields,
            )
            for script_id, item in watched.items()
        )
    )


class ScriptManager:
    """Everything about the scripts of one config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Prepare the manager; call :meth:`async_load` next."""
        self.hass = hass
        self.entry = entry
        self.scripts: dict[str, Watched] = {}
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._history_store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.history"
        )
        self._histories: dict[str, History] = {}  # Histories of scripts not read yet.
        self._webhooks: set[str] = set()
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._scans: dict[str, ScanResult] = {}
        self._signature: tuple | None = None
        self.silent_hosts: dict[str, list[str]] = {}
        # By host; the scripts without a host are together, under "".
        self.hosts: dict[str, HostState] = {}
        # Nothing could be received before: that is no silence of the hosts.
        self._listening_since = dt_util.utcnow()

    # --- Life cycle ------------------------------------------------------------------------

    async def async_load(self) -> None:
        """Restore the scripts and their states saved before the restart."""
        set_default_timezone(dt_util.get_default_time_zone())
        stored = await self._store.async_load() or {}
        saved_history = await self._history_store.async_load() or {}
        self._histories = {
            script_id: History.from_dict(data)
            for script_id, data in saved_history.get("scripts", {}).items()
        }
        for script_id, data in stored.get("scripts", {}).items():
            parsed = parse_header(data.get("block", ""))
            if parsed.header is None or data.get("repository") not in self.entry.subentries:
                continue
            try:
                state = ScriptState.from_dict(data["state"])
            except (KeyError, TypeError, ValueError):
                _LOGGER.warning("Saved state of %s is unreadable, starting afresh", script_id)
                state = ScriptState(known_since=dt_util.utcnow())
            state.seed_fields(parsed.header)
            self.scripts[script_id] = Watched(
                header=parsed.header,
                repository=data["repository"],
                path=data.get("path", ""),
                version=data.get("version", ""),
                state=state,
                schedule=Schedule.of(parsed.header, dt_util.get_default_time_zone()),
                history=self._histories.pop(script_id, None) or History(),
            )
        for host, data in stored.get("hosts", {}).items():
            try:
                self.hosts[host] = HostState.from_dict(data)
            except (AttributeError, KeyError, TypeError, ValueError):
                _LOGGER.warning("Saved state of host %r is unreadable, starting afresh", host)
        self._sync_hosts()

    @callback
    def async_start(self) -> None:
        """Register the webhooks and start evaluating the statuses."""
        for script_id in self.scripts:
            self._register_webhook(script_id)
        self._signature = entity_signature(self.scripts)
        self._unsubscribe.append(
            async_track_time_interval(self.hass, self._evaluate_all, EVALUATE_INTERVAL)
        )
        self._evaluate_all()

    async def async_stop(self) -> None:
        """Unregister everything and save."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        for webhook_id in self._webhooks:
            webhook.async_unregister(self.hass, webhook_id)
        self._webhooks.clear()
        await self._store.async_save(self._data_to_save())
        await self._history_store.async_save(self._history_to_save())

    # --- Scripts from the folders ----------------------------------------------------------

    @callback
    def async_update_repository(self, repository: str, scan: ScanResult) -> bool:
        """Take the scripts read in a folder into account.

        Return True when the entities must change (scripts added, removed, or a
        header change that adds or removes an entity): the caller reloads the entry.
        """
        self._scans[repository] = scan
        now = dt_util.utcnow()
        zone = dt_util.get_default_time_zone()
        set_default_timezone(zone)
        duplicates: set[str] = set()
        for script_id, script in scan.scripts.items():
            current = self.scripts.get(script_id)
            if (
                current is not None
                and current.repository != repository
                and not current.state.retired
            ):
                duplicates.add(script_id)
                continue
            schedule = Schedule.of(script.header, zone)
            if current is None or current.repository != repository:
                self.scripts[script_id] = Watched(
                    header=script.header,
                    repository=repository,
                    path=script.path,
                    version=script.version,
                    state=ScriptState(known_since=now),
                    schedule=schedule,
                    history=self._histories.pop(script_id, None) or History(),
                )
                if self._signature is not None:
                    self._register_webhook(script_id)
            else:
                if current.header.all_fields != script.header.all_fields:
                    current.state.seed_fields(script.header)
                current.header = script.header
                current.path = script.path
                current.version = script.version
                current.schedule = schedule
                if current.state.retired:
                    current.state.retired = False
                    current.state.known_since = now
        for script_id, item in self.scripts.items():
            if item.repository == repository and script_id not in scan.scripts:
                item.state.retired = True
        self._sync_hosts()
        self._sync_duplicate_issues(repository, duplicates)
        self._sync_retired_issues()
        self._save()
        if self._signature is None:
            return False
        self._evaluate_all()
        return entity_signature(self.scripts) != self._signature

    def _sync_duplicate_issues(self, repository: str, duplicates: set[str]) -> None:
        title = self.entry.subentries[repository].title
        registry = ir.async_get(self.hass)
        prefix = f"{ISSUE_DUPLICATE_SCRIPT}_{repository}_"
        for (domain, issue_id), _ in list(registry.issues.items()):
            if (
                domain == DOMAIN
                and issue_id.startswith(prefix)
                and issue_id.removeprefix(prefix) not in duplicates
            ):
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        for script_id in duplicates:
            other = self.entry.subentries[self.scripts[script_id].repository].title
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"{prefix}{script_id}",
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=ISSUE_DUPLICATE_SCRIPT,
                translation_placeholders={"id": script_id, "folder": title, "other": other},
            )

    def _sync_retired_issues(self) -> None:
        registry = ir.async_get(self.hass)
        prefix = f"{ISSUE_SCRIPT_RETIRED}_"
        retired = {sid for sid, item in self.scripts.items() if item.state.retired}
        for (domain, issue_id), _ in list(registry.issues.items()):
            if (
                domain == DOMAIN
                and issue_id.startswith(prefix)
                and issue_id.removeprefix(prefix) not in retired
            ):
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        for script_id in retired:
            item = self.scripts[script_id]
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"{prefix}{script_id}",
                is_fixable=True,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_SCRIPT_RETIRED,
                translation_placeholders={
                    "id": script_id,
                    "title": self.title(item),
                    "file": item.path,
                    "folder": self.entry.subentries[item.repository].title,
                },
                data={"entry_id": self.entry.entry_id, "script_id": script_id},
            )

    async def async_forget(self, script_id: str) -> None:
        """Remove a retired script for good: its state and its entities."""
        item = self.scripts.get(script_id)
        if item is None or not item.state.retired:
            return
        del self.scripts[script_id]
        registry = er.async_get(self.hass)
        prefix = f"{self.entry.entry_id}_{script_id}_"
        for entity in er.async_entries_for_config_entry(registry, self.entry.entry_id):
            if entity.unique_id.startswith(prefix):
                registry.async_remove(entity.entity_id)
        if webhook_id_for(script_id) in self._webhooks:
            webhook.async_unregister(self.hass, webhook_id_for(script_id))
            self._webhooks.discard(webhook_id_for(script_id))
        ir.async_delete_issue(self.hass, DOMAIN, f"{ISSUE_SCRIPT_RETIRED}_{script_id}")
        self._sync_field_issues(script_id, {})
        self._signature = entity_signature(self.scripts)
        await self._store.async_save(self._data_to_save())
        await self._history_store.async_save(self._history_to_save())

    # --- Webhooks --------------------------------------------------------------------------

    def _register_webhook(self, script_id: str) -> None:
        webhook_id = webhook_id_for(script_id)
        if webhook_id in self._webhooks:
            return
        item = self.scripts[script_id]
        settings = self.entry.subentries[item.repository].data
        try:
            webhook.async_register(
                self.hass,
                DOMAIN,
                f"Cronkeeper {script_id}",
                webhook_id,
                self._handle_webhook,
                local_only=settings.get(CONF_LOCAL_ONLY, True),
                allowed_methods=("POST", "GET"),
            )
        except ValueError:
            _LOGGER.error("Webhook %s is already used by another integration", webhook_id)
            return
        self._webhooks.add(webhook_id)

    async def _handle_webhook(
        self, hass: HomeAssistant, webhook_id: str, request: web.Request
    ) -> web.Response:
        script_id = webhook_id.removeprefix(f"{DOMAIN}_")
        item = self.scripts.get(script_id)
        if item is None:
            return web.json_response({"error": "unknown script"}, status=404)
        secret = self.entry.subentries[item.repository].data.get(CONF_WEBHOOK_SECRET, "")
        token = request.headers.get(TOKEN_HEADER) or request.query.get("token", "")
        if not secret or not hmac.compare_digest(token.encode(), secret.encode()):
            _LOGGER.warning("Refused a signal for %s: wrong or missing token", script_id)
            return web.json_response({"error": "unauthorized"}, status=401)
        if request.content_length and request.content_length > MAX_BODY_BYTES:
            return web.json_response({"error": "body too large"}, status=413)
        body = await request.content.read(MAX_BODY_BYTES + 1)
        if len(body) > MAX_BODY_BYTES:
            return web.json_response({"error": "body too large"}, status=413)
        try:
            signal = parse_signal(dict(request.query), body, dt_util.utcnow())
        except ValueError as err:
            return web.json_response({"error": str(err)}, status=400)
        self.async_receive(script_id, signal)
        return web.json_response({"id": script_id, "status": self.scripts[script_id].status})

    @callback
    def async_receive(self, script_id: str, signal: Signal) -> None:
        """Record a signal from a script."""
        item = self.scripts[script_id]
        silent_since = self._silence_ended(item, signal.at)
        finished = item.state.apply(signal, item.header)
        self._track_restart(item, signal.at, silent_since)
        if finished:
            state = item.state
            item.history.add_run(
                signal.at,
                state.last_outcome or "ok",
                state.last_duration,
                dt_util.get_default_time_zone(),
            )
            item.history.prune(signal.at)
            self._save_history()
            self.hass.bus.async_fire(
                EVENT_RUN_FINISHED,
                {
                    "id": script_id,
                    "outcome": item.state.last_outcome,
                    "reason": item.state.last_reason,
                    "exit_code": item.state.last_exit_code,
                    "duration": item.state.last_duration,
                    "message": item.state.last_message,
                    "result": item.state.last_result,
                },
            )
        self._sync_field_issues(script_id, item.state.field_errors())
        self._save()
        self._evaluate_all(force_update=True)

    def _sync_field_issues(self, script_id: str, errors: dict[str, str]) -> None:
        """Keep one repair per field whose last value could not be read."""
        registry = ir.async_get(self.hass)
        prefix = f"{ISSUE_INVALID_FIELD}_{script_id}__"
        for (domain, issue_id), _ in list(registry.issues.items()):
            if (
                domain == DOMAIN
                and issue_id.startswith(prefix)
                and issue_id.removeprefix(prefix) not in errors
            ):
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        item = self.scripts.get(script_id)
        for name, reason in errors.items():
            if item is None or registry.async_get_issue(DOMAIN, f"{prefix}{name}"):
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"{prefix}{name}",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_INVALID_FIELD,
                translation_placeholders={
                    "field": name,
                    "script": self.title(item),
                    "reason": reason,
                },
            )

    # --- Restarts of the hosts -------------------------------------------------------------

    @property
    def startup_grace(self) -> timedelta:
        """Return the delay after the start of a host; zero excuses nothing."""
        return timedelta(
            minutes=self.entry.options.get(CONF_STARTUP_GRACE, DEFAULT_STARTUP_GRACE_MIN)
        )

    def _on_host(self, host: str) -> list[Watched]:
        """Return the scripts of a host that are expected to report."""
        now = dt_util.utcnow()
        return [
            item
            for item in self.scripts.values()
            if (item.header.host or "") == host
            and not item.state.retired
            and not item.state.is_paused(now)
        ]

    def _sync_hosts(self) -> None:
        """Keep one state per host of the scripts."""
        hosts: dict[str, HostState] = {}
        for item in self.scripts.values():
            host = item.header.host or ""
            state = hosts.setdefault(host, self.hosts.get(host) or HostState())
            # Saved by a version that did not know the hosts, or a script that moved.
            last = item.state.last_signal
            if last is not None and (state.last_signal is None or last > state.last_signal):
                state.last_signal = last
        self.hosts = hosts

    def _silence_ended(self, item: Watched, now: datetime) -> datetime | None:
        """Return since when the host was silent, when this signal ends a complete silence.

        Several of its scripts must have missed a run meanwhile: a silence alone may
        be one broken script, or a schedule with a long gap. Called before the signal
        is recorded.
        """
        host = item.header.host or ""
        last = self.hosts[host].last_signal
        if last is None or not self.startup_grace:
            return None
        items = self._on_host(host)
        periods = [period for other in items if (period := other.schedule.period(now))]
        if not periods:
            return None
        since = max(last, self._listening_since)
        if now - since < silence_needed(min(periods)):
            return None
        missing = [
            due
            for other in items
            if (due := other.first_missed()) is not None and last < due <= now - JUST_DUE
        ]
        return last if len(missing) >= MIN_MISSING else None

    def _track_restart(self, item: Watched, now: datetime, silent_since: datetime | None) -> None:
        """Record a signal of the host of a script, and its restart if it tells one."""
        name = item.header.host or ""
        host = self.hosts[name]
        previous, host.last_signal = host.last_signal, now
        if not self.startup_grace:
            return
        started = self._reported_start(item, now)
        if started is None:
            if silent_since is not None:
                self._tell_restart(name, host.guess_start(now, self.startup_grace, silent_since))
            return
        # The start time wins over the silence: an old one means that only the network was down.
        known = list(host.restarts)
        restart = host.report_start(
            started, now, self.startup_grace, self._last_signal_before(name, started, previous)
        )
        if restart is None:
            return
        self._take_back_missed(name, restart, known)
        if known and known[-1] not in host.restarts:
            return  # Already told, when it was guessed from the silence.
        if now - restart.started <= RECENT_RESTART:
            self._tell_restart(name, restart)

    def _take_back_missed(self, host: str, restart: Restart, known: list[Restart]) -> None:
        """Excuse the missed runs already counted: a script may report before the start time."""
        zone = dt_util.get_default_time_zone()
        for item in self.scripts.values():
            if (item.header.host or "") != host:
                continue
            for start, end, kind in item.history.periods:
                if kind != LATE_MISSED or end is None or end <= restart.down_since.timestamp():
                    continue
                counted = item.schedule.due_between(
                    dt_util.utc_from_timestamp(start),
                    dt_util.utc_from_timestamp(end) - item.schedule.grace(restart.started),
                    MAX_MISSED_COUNT,
                )
                excused = [
                    due
                    for due in counted
                    if restart.covers(due) and not any(other.covers(due) for other in known)
                ]
                item.history.remove_missed(excused, zone)
        self._save_history()

    @staticmethod
    def _reported_start(item: Watched, now: datetime) -> datetime | None:
        """Return the start time of the host given by the report received now, if any."""
        for spec in item.header.result_fields:
            if spec.device_class != "uptime":
                continue
            if spec.source and item.schedule.is_periodic:
                continue  # The time of the report is the start only for an @reboot script.
            data = item.state.fields.get(spec.name) or {}
            if data.get("at") != now.isoformat() or data.get("error"):
                continue
            value = spec.convert(data.get("value"))
            if isinstance(value, datetime):
                return value
        return None

    def _last_signal_before(
        self, host: str, moment: datetime, previous: datetime | None
    ) -> datetime:
        """Return the last known signal of a host before it started (or its start, without any)."""
        found = [previous] if previous is not None else []
        for item in self.scripts.values():
            if (item.header.host or "") != host:
                continue
            state = item.state
            found += [
                signal
                for signal in (state.last_signal, state.running_since, state.last_end)
                if signal is not None
            ]
            found += [dt_util.utc_from_timestamp(run[0]) for run in item.history.runs]
        return max((signal for signal in found if signal <= moment), default=moment)

    def _tell_restart(self, host: str, restart: Restart) -> None:
        self.hass.bus.async_fire(
            EVENT_HOST_RESTARTED,
            {
                "host": host or self.entry.title,
                "started": restart.started.isoformat(),
                "down_since": restart.down_since.isoformat(),
                "excused_until": restart.until.isoformat(),
                "source": restart.source,
            },
        )

    def _update_excuses(self) -> None:
        """Give each script what its host excuses."""
        delay = self.startup_grace
        if not delay:
            for item in self.scripts.values():
                item.excuses = NO_EXCUSE
            return
        for name, host in self.hosts.items():
            restarts = tuple(host.restarts)
            base = Excuses(restarts)
            held: list[tuple[Watched, datetime]] = []
            for item in self.scripts.values():
                if (item.header.host or "") == name:
                    item.excuses = base
            for item in self._on_host(name):
                due = item.first_missed()
                last = item.state.last_signal
                if due is None or (host.last_signal is not None and due <= host.last_signal):
                    continue
                if (
                    restarts
                    and (last is None or last <= restarts[-1].started)
                    and (item.state.known_since <= restarts[-1].started)
                ):
                    continue  # It did not resume after the start: it had its delay already.
                held.append((item, due))
            if held:
                until = min(due for _, due in held) + delay
                excuses = Excuses(restarts, host.last_signal, until)
                for item, _ in held:
                    item.excuses = excuses

    # --- Statuses --------------------------------------------------------------------------

    @callback
    def _evaluate_all(self, now: datetime | None = None, force_update: bool = False) -> None:
        moment = dt_util.utcnow()
        changed = force_update
        self._update_excuses()
        for script_id, item in self.scripts.items():
            if item.state.paused and not item.state.is_paused(moment):
                item.state.paused = False
                item.state.paused_until = None
                changed = True
            excused = item.excused_at(moment)
            if excused != item.excused:
                item.excused = excused
                changed = True
            status, reason = item.state.status(moment, item.schedule, item.excuses)
            if (status, reason) == (item.status, item.reason):
                continue
            previous = item.status
            item.status, item.reason = status, reason
            changed = True
            self._track_period(item, moment)
            if status not in PROBLEMS:
                item.state.acknowledged = False
            self.hass.bus.async_fire(
                EVENT_STATUS_CHANGED,
                {
                    "id": script_id,
                    "kind": KIND_SCRIPT,
                    "title": self.title(item),
                    "old_status": previous,
                    "new_status": status,
                    "reason": reason,
                    "severity": item.header.severity,
                    "host": item.header.host,
                },
            )
        changed = self._update_silent_hosts(moment) or changed
        if changed:
            async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))

    def _track_period(self, item: Watched, now: datetime) -> None:
        """Start or end a late period, and count the runs it missed."""
        history = item.history
        if item.status is Status.LATE:
            if history.open_period is not None:
                return
            if item.reason is Reason.MISSED_RUN:
                due = item.first_missed()
                history.open(min(due, now) if due else now, LATE_MISSED)
            else:
                history.open(now, LATE_SUCCESS)
            self._save_history()
            return
        closed = history.close(now)
        if closed is None:
            return
        start, kind = closed
        if kind == LATE_MISSED:
            history.add_missed(self._missed(item, start, now), dt_util.get_default_time_zone())
        history.prune(now)
        self._save_history()

    @staticmethod
    def _missed(item: Watched, start: datetime, end: datetime) -> list[datetime]:
        """Return the due times missed from ``start`` until ``end``.

        A due time whose grace was not over at ``end`` was not missed: the run
        that ended the late period may be the one due then. Nor was a run excused
        by a restart of the host.
        """
        schedule = item.schedule
        return [
            due
            for due in schedule.due_between(start, end - schedule.grace(end), MAX_MISSED_COUNT)
            if item.excuses.restart_covering(due) is None
        ]

    def stats(self, item: Watched, days: int | None = None) -> Stats:
        """Return the statistics of a script, a late period going on included."""
        now = dt_util.utcnow()
        missed_now = 0
        start = item.history.open_period
        if start is not None and item.history.open_kind == LATE_MISSED:
            missed_now = len(self._missed(item, start, now))
        zone = dt_util.get_default_time_zone()
        if days is None:
            return item.history.stats(now, zone, missed_now=missed_now)
        return item.history.stats(now, zone, days, missed_now=missed_now)

    def _update_silent_hosts(self, now: datetime) -> bool:
        """Find the hosts whose scripts all stopped reporting; return True on a change."""
        silent = find_silent_hosts(self.scripts, now)
        if silent == self.silent_hosts:
            return False
        previous, self.silent_hosts = self.silent_hosts, silent
        for host in sorted(set(previous) | set(silent)):
            if (host in previous) != (host in silent):
                self.hass.bus.async_fire(
                    EVENT_HOST_STATUS_CHANGED,
                    {"host": host, "silent": host in silent, "late": silent.get(host, [])},
                )
        return True

    # --- Actions ---------------------------------------------------------------------------

    @callback
    def async_pause(self, script_id: str, duration: timedelta | None) -> None:
        """Pause the monitoring of a script, for a while or until resumed."""
        state = self.scripts[script_id].state
        state.paused = True
        state.paused_until = dt_util.utcnow() + duration if duration else None
        self._save()
        self._evaluate_all(force_update=True)

    @callback
    def async_resume(self, script_id: str) -> None:
        """Resume the monitoring of a script."""
        state = self.scripts[script_id].state
        state.paused = False
        state.paused_until = None
        # Runs missed during the pause are not held against the script.
        state.known_since = max(state.known_since, dt_util.utcnow())
        self._save()
        self._evaluate_all(force_update=True)

    @callback
    def async_acknowledge(self, script_id: str) -> None:
        """Acknowledge the current problem of a script, until it is back to normal."""
        item = self.scripts[script_id]
        if item.is_problem:
            item.state.acknowledged = True
            self._save()
            self._evaluate_all(force_update=True)

    # --- Helpers ---------------------------------------------------------------------------

    @property
    def language(self) -> str:
        """Return the language of Home Assistant (two letters)."""
        return (self.hass.config.language or "en").split("-")[0]

    def title(self, item: Watched) -> str:
        """Return the title of a script in the language of Home Assistant."""
        return item.header.text("title", self.language) or item.header.id

    def next_run(self, item: Watched) -> datetime | None:
        """Return the next expected run."""
        return item.schedule.next_after(dt_util.utcnow(), item.state.last_signal)

    def problems(self) -> list[str]:
        """Return the ids of the scripts with a problem."""
        return sorted(sid for sid, item in self.scripts.items() if item.is_problem)

    def _save(self) -> None:
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

    def _save_history(self) -> None:
        self._history_store.async_delay_save(self._history_to_save, HISTORY_SAVE_DELAY)

    def _history_to_save(self) -> dict[str, Any]:
        return {
            "scripts": {
                script_id: item.history.as_dict() for script_id, item in self.scripts.items()
            }
        }

    def _data_to_save(self) -> dict[str, Any]:
        return {
            "scripts": {
                script_id: {
                    "block": item.header.block,
                    "repository": item.repository,
                    "path": item.path,
                    "version": item.version,
                    "state": item.state.as_dict(),
                }
                for script_id, item in self.scripts.items()
            },
            "hosts": {host: state.as_dict() for host, state in self.hosts.items()},
        }


def host_key(host: str) -> str:
    """Return the key of a host, in unique ids (no underscore: ids are split on it)."""
    return f"{HOST_KEY_PREFIX}{slugify(host, separator='-')}"


def hosts_of(scripts: dict[str, Watched]) -> list[str]:
    """Return the hosts of the scripts still in their folders."""
    hosts = {item.header.host for item in scripts.values() if not item.state.retired}
    return sorted(host for host in hosts if host)


def find_silent_hosts(scripts: dict[str, Watched], now: datetime) -> dict[str, list[str]]:
    """Return the silent hosts, each with its late scripts.

    A host is silent when at least :data:`SILENT_HOST_MIN_LATE` of its scripts
    missed a run and no script of the host sent anything since the first of
    these runs was due: the host itself, or its network, is likely down.
    """
    by_host: dict[str, list[tuple[str, Watched]]] = {}
    for script_id, item in scripts.items():
        if item.header.host and item.status not in (Status.RETIRED, Status.PAUSED):
            by_host.setdefault(item.header.host, []).append((script_id, item))
    silent: dict[str, list[str]] = {}
    for host, items in by_host.items():
        late = [
            (script_id, item)
            for script_id, item in items
            if item.status is Status.LATE and item.reason is Reason.MISSED_RUN
        ]
        if len(late) < SILENT_HOST_MIN_LATE:
            continue
        missed = [item.first_missed() for _, item in late]
        first_missed = min((moment for moment in missed if moment is not None), default=None)
        signals = [item.state.last_signal for _, item in items if item.state.last_signal]
        last_signal = max(signals, default=None)
        if (
            first_missed is not None
            and first_missed <= now
            and (last_signal is None or last_signal < first_missed)
        ):
            silent[host] = sorted(script_id for script_id, _ in late)
    return silent


def _number(value: Any, cast: type) -> Any:
    if value in (None, ""):
        return None
    try:
        return cast(value)
    except (TypeError, ValueError) as err:
        raise ValueError(f"not a number: {value}") from err


def parse_signal(query: dict[str, str], body: bytes, now: datetime) -> Signal:
    """Build a signal from the query string and the body of a webhook call.

    The body may be JSON (with optional ``event``, ``exit_code``, ``duration``,
    ``message``, ``run_id`` and ``result``; any other key is taken as part of the
    result, so that a script that already posts its own JSON report works as is),
    or plain text (the message). Without ``event``, the call means ``ok``.
    """
    data: dict[str, Any] = {}
    message: str | None = None
    text = body.decode("utf-8", errors="replace").strip()
    if text:
        try:
            decoded = json.loads(text)
        except ValueError:
            message = text
        else:
            data = decoded if isinstance(decoded, dict) else {"result": {"value": decoded}}
    values = {**query, **data}
    event_text = str(values.get("event") or Event.OK).lower()
    try:
        event = Event(event_text)
    except ValueError as err:
        raise ValueError(f"unknown event: {event_text}") from err
    result = data.get("result")
    if result is not None and not isinstance(result, dict):
        result = {"value": result}
    extra = {key: value for key, value in data.items() if key not in RESERVED_KEYS}
    if extra:
        result = {**extra, **(result or {})}
    raw_message = values.get("message")
    return Signal(
        event=event,
        at=now,
        exit_code=_number(values.get("exit_code"), int),
        duration=_number(values.get("duration"), float),
        message=str(raw_message) if raw_message not in (None, "") else message,
        result=result,
        run_id=str(values["run_id"]) if values.get("run_id") else None,
    )
