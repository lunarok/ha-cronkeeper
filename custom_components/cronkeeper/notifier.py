"""Notifications and the text report.

Notifications go through the user's own script (called with named fields that
can be renamed in the options) or a plain ``notify`` action. Rules:

- one message when a script or a probe enters a problem (grouped with the
  others that enter one within a short delay), one when it is back to normal;
- one message for a silent host (all its late scripts), instead of one per
  script, and one when it reports again;
- an optional reminder every N hours while a problem lasts and is not
  acknowledged;
- nothing for scripts of severity ``info``, for paused or removed scripts,
  nor while the "Notifications" switch is off;
- a button "Acknowledge" (mobile app actions) on problem messages.

Texts come from the translation files (``exceptions`` category, keys
``text_*``), in the language of Home Assistant.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from .const import (
    CONF_FIELD_ACTIONS,
    CONF_FIELD_CLEAR,
    CONF_FIELD_LINK,
    CONF_FIELD_MESSAGE,
    CONF_FIELD_TAG,
    CONF_FIELD_TITLE,
    CONF_NOTIFY_RECOVERY,
    CONF_NOTIFY_SCRIPT,
    CONF_NOTIFY_SERVICE,
    CONF_REMINDER_HOURS,
    DEFAULT_FIELDS,
    DOMAIN,
    EVENT_HOST_STATUS_CHANGED,
    EVENT_STATUS_CHANGED,
    HOST_KEY_PREFIX,
    KIND_PROBE,
    KIND_SCRIPT,
    PROBE_KEY_PREFIX,
)
from .header import Severity
from .probe import ProbeStatus
from .probe_manager import probe_key
from .state import PROBLEMS, Status

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .hub import Hub, Monitored

_LOGGER = logging.getLogger(__name__)

GROUP_DELAY = 30  # Seconds to wait for other problems before sending.
REMINDER_CHECK = timedelta(minutes=5)
ACK_ACTION_PREFIX = "CRONKEEPER_ACK_"
MOBILE_APP_ACTION_EVENT = "mobile_app_notification_action"


async def async_texts(hass: HomeAssistant) -> dict[str, str]:
    """Return the notification and report texts in the language of Home Assistant."""
    language = hass.config.language or "en"
    strings = {}
    for lang in ("en", language):
        for category in ("exceptions", "entity"):
            strings.update(await async_get_translations(hass, lang, category, [DOMAIN]))
    prefix = f"component.{DOMAIN}."
    return {key.removeprefix(prefix): value for key, value in strings.items()}


def _text(texts: dict[str, str], key: str, **values: Any) -> str:
    template = texts.get(f"exceptions.text_{key}.message", key)
    try:
        return template.format(**values)
    except (KeyError, IndexError):
        return template


PROBLEM_STATES = frozenset({*(status.value for status in PROBLEMS), ProbeStatus.DOWN.value})
HOST_ACK_PREFIX = f"{ACK_ACTION_PREFIX}{HOST_KEY_PREFIX}"


def _sensor_key(item: Monitored) -> str:
    return "probe_status" if item.kind == KIND_PROBE else "status"


def status_label(texts: dict[str, str], status: str, item: Monitored | None = None) -> str:
    """Return the translated name of a status."""
    key = _sensor_key(item) if item is not None else "status"
    return texts.get(f"entity.sensor.{key}.state.{status}", status)


def reason_label(texts: dict[str, str], reason: str, item: Monitored | None = None) -> str:
    """Return the translated explanation of a reason."""
    key = _sensor_key(item) if item is not None else "status"
    return texts.get(f"entity.sensor.{key}.state_attributes.reason.state.{reason}", reason)


def describe(hub: Hub, item: Monitored, texts: dict[str, str]) -> str:
    """Return one line about a script or a probe: title, status and why."""
    line = _text(
        texts,
        "script_line",
        title=hub.title(item),
        status=status_label(texts, item.status, item),
        reason=reason_label(texts, item.reason, item),
    )
    if item.message:
        line += f" — {item.message}"
    return line


def group_by_silent_host(hub: Hub, keys: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """Split problems: late scripts of silent hosts (by host), and the others."""
    silent = hub.scripts.silent_hosts
    hosts: dict[str, list[str]] = {}
    others: list[str] = []
    for key in keys:
        item = hub.get(key)
        if item is None:
            continue
        if item.kind != KIND_PROBE and item.host in silent and key in silent[item.host]:
            hosts.setdefault(item.host, []).append(key)
        else:
            others.append(key)
    return hosts, others


def host_line(hub: Hub, host: str, keys: list[str], texts: dict[str, str]) -> str:
    """Return one line about a silent host."""
    titles = ", ".join(hub.title(item) for key in keys if (item := hub.get(key)) is not None)
    return _text(texts, "host_line", host=host, count=len(keys), titles=titles)


@dataclass(slots=True)
class _Pending:
    problems: list[str] = field(default_factory=list)
    recovered: list[str] = field(default_factory=list)
    hosts_back: list[str] = field(default_factory=list)


class Notifier:
    """Send notifications for status changes of one entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, hub: Hub) -> None:
        """Prepare the notifier; call :meth:`async_start`."""
        self.hass = hass
        self.entry = entry
        self.hub = hub
        self.enabled = True
        self._pending = _Pending()
        self._flush_cancel: Any = None
        self._last_sent: dict[str, datetime] = {}
        self._unsubscribe: list[Any] = []

    @property
    def options(self) -> dict[str, Any]:
        """Return the notification options."""
        return dict(self.entry.options)

    @property
    def configured(self) -> bool:
        """Return True when a script or a notify action is set."""
        return bool(self.options.get(CONF_NOTIFY_SCRIPT) or self.options.get(CONF_NOTIFY_SERVICE))

    @callback
    def async_start(self) -> None:
        """Listen to status changes and acknowledgements."""
        self._unsubscribe += [
            self.hass.bus.async_listen(EVENT_STATUS_CHANGED, self._status_changed),
            self.hass.bus.async_listen(EVENT_HOST_STATUS_CHANGED, self._host_changed),
            self.hass.bus.async_listen(MOBILE_APP_ACTION_EVENT, self._mobile_action),
            async_track_time_interval(self.hass, self._remind, REMINDER_CHECK),
        ]

    @callback
    def async_stop(self) -> None:
        """Stop listening."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        if self._flush_cancel:
            self._flush_cancel()
            self._flush_cancel = None

    # --- Events ----------------------------------------------------------------------------

    @callback
    def _status_changed(self, event: Event) -> None:
        kind = event.data.get("kind", KIND_SCRIPT)
        key = probe_key(event.data["id"]) if kind == KIND_PROBE else event.data["id"]
        item = self.hub.get(key)
        if item is None or item.severity is Severity.INFO:
            return
        old, new = str(event.data["old_status"]), str(event.data["new_status"])
        if new in PROBLEM_STATES and new != old:
            silent = self.hub.scripts.silent_hosts
            if kind == KIND_SCRIPT and item.host in silent and new == Status.LATE:
                return  # Already told: the whole host is silent.
            self._queue(self._pending.problems, key)
        elif old in PROBLEM_STATES and new == Status.OK:
            self._last_sent.pop(key, None)
            silent = self.hub.scripts.silent_hosts
            if kind == KIND_SCRIPT and item.excused and key in silent.get(item.host, []):
                return  # Not run yet: excused, and the message of its host says so.
            if self.options.get(CONF_NOTIFY_RECOVERY, True):
                self._queue(self._pending.recovered, key)

    @callback
    def _host_changed(self, event: Event) -> None:
        host = event.data["host"]
        if event.data["silent"]:
            for key in event.data.get("late", []):
                item = self.hub.get(key)
                if item is not None and item.severity is not Severity.INFO:
                    self._queue(self._pending.problems, key)
        elif self.options.get(CONF_NOTIFY_RECOVERY, True):
            self._queue(self._pending.hosts_back, host)

    def _queue(self, bucket: list[str], key: str) -> None:
        if key not in bucket:
            bucket.append(key)
        if self._flush_cancel is None:
            self._flush_cancel = async_call_later(self.hass, GROUP_DELAY, self._flush)

    @callback
    def _mobile_action(self, event: Event) -> None:
        action = str(event.data.get("action", ""))
        if action.startswith(HOST_ACK_PREFIX):
            host = action.removeprefix(HOST_ACK_PREFIX)
            for key in self.hub.scripts.silent_hosts.get(host, []):
                self.hub.async_acknowledge(key)
        elif action.startswith(ACK_ACTION_PREFIX):
            key = action.removeprefix(ACK_ACTION_PREFIX)
            if self.hub.get(key) is not None:
                self.hub.async_acknowledge(key)

    async def _flush(self, _now: datetime | None = None) -> None:
        self._flush_cancel = None
        pending, self._pending = self._pending, _Pending()
        problems = [
            key for key in pending.problems if (item := self.hub.get(key)) and item.is_problem
        ]
        recovered = [
            key
            for key in pending.recovered
            if (item := self.hub.get(key)) and item.status == Status.OK
        ]
        hosts_back = [
            host for host in pending.hosts_back if host not in self.hub.scripts.silent_hosts
        ]
        if problems:
            await self.async_send_problems(problems)
        if recovered:
            await self.async_send_recovered(recovered)
        for host in hosts_back:
            await self.async_send_host_back(host)

    async def _remind(self, _now: datetime | None = None) -> None:
        hours = int(self.options.get(CONF_REMINDER_HOURS, 0) or 0)
        if not hours:
            return
        now = dt_util.utcnow()
        due = [
            key
            for key in self.hub.problems()
            if (item := self.hub.get(key)) is not None
            and not item.acknowledged
            and item.severity is not Severity.INFO
            and now - self._last_sent.get(key, now) >= timedelta(hours=hours)
        ]
        if due:
            await self.async_send_problems(due, reminder=True)

    # --- Sending ---------------------------------------------------------------------------

    async def async_send_problems(self, keys: list[str], reminder: bool = False) -> None:
        """Send one message for these problems (late scripts of a silent host together)."""
        texts = await async_texts(self.hass)
        hosts, others = group_by_silent_host(self.hub, keys)
        actions: list[dict[str, str]] = []
        link = None
        if len(hosts) == 1 and not others:
            ((host, host_keys),) = hosts.items()
            title = _text(
                texts, "reminder_host_title" if reminder else "host_silent_title", host=host
            )
            lines = [host_line(self.hub, host, host_keys, texts), _text(texts, "host_hint")]
        elif not hosts and len(others) == 1:
            item = self.hub.get(others[0])
            assert item is not None
            title = _text(
                texts,
                "reminder_title" if reminder else "problem_title",
                title=self.hub.title(item),
                status=status_label(texts, item.status, item),
            )
            lines = [describe(self.hub, item, texts)]
            expected = item.expected(self.hub.language)
            if expected:
                lines.append(_text(texts, "expected", expected=expected))
            link = item.docs
        else:
            count = sum(len(host_keys) for host_keys in hosts.values()) + len(others)
            title = _text(
                texts, "reminder_many_title" if reminder else "problems_title", count=count
            )
            lines = [f"• {host_line(self.hub, h, k, texts)}" for h, k in hosts.items()]
            lines += [
                f"• {describe(self.hub, item, texts)}"
                for key in others
                if (item := self.hub.get(key)) is not None
            ]
        actions += [
            {"action": f"{HOST_ACK_PREFIX}{host}", "title": _text(texts, "acknowledge")}
            for host in hosts
        ]
        actions += [
            {"action": f"{ACK_ACTION_PREFIX}{key}", "title": _text(texts, "acknowledge")}
            for key in others
        ]
        await self._send(title, "\n".join(lines), f"cronkeeper_{'_'.join(keys)}", link, actions[:3])
        now = dt_util.utcnow()
        for key in keys:
            self._last_sent[key] = now

    async def async_send_recovered(self, keys: list[str]) -> None:
        """Send one message for these scripts and probes back to normal."""
        texts = await async_texts(self.hass)
        titles = [self.hub.title(item) for key in keys if (item := self.hub.get(key))]
        if len(titles) == 1:
            title = _text(texts, "recovered_title", title=titles[0])
        else:
            title = _text(texts, "recovered_many_title", count=len(titles))
        message = _text(texts, "recovered_message", titles=", ".join(titles))
        await self._send(title, message, f"cronkeeper_{'_'.join(keys)}", None, [], clear=True)

    async def async_send_host_back(self, host: str) -> None:
        """Send one message for a silent host that reports again."""
        texts = await async_texts(self.hass)
        await self._send(
            _text(texts, "host_back_title", host=host),
            _text(texts, "host_back_message", host=host),
            f"cronkeeper_host_{host}",
            None,
            [],
            clear=True,
        )

    async def _send(
        self,
        title: str,
        message: str,
        tag: str,
        link: str | None,
        actions: list[dict[str, str]],
        *,
        clear: bool = False,
    ) -> None:
        if not self.enabled or not self.configured:
            _LOGGER.debug("Notification not sent (disabled or not configured): %s", title)
            return
        options = self.options
        script = options.get(CONF_NOTIFY_SCRIPT)
        try:
            if script:
                names = {
                    key: options.get(key) or default for key, default in DEFAULT_FIELDS.items()
                }
                variables = {
                    names[CONF_FIELD_TITLE]: title,
                    names[CONF_FIELD_MESSAGE]: message,
                    names[CONF_FIELD_TAG]: tag,
                    names[CONF_FIELD_CLEAR]: clear,
                }
                if link:
                    variables[names[CONF_FIELD_LINK]] = link
                if actions:
                    variables[names[CONF_FIELD_ACTIONS]] = actions
                await self.hass.services.async_call(
                    "script", "turn_on", {"entity_id": script, "variables": variables}
                )
            else:
                domain, _, service = str(options[CONF_NOTIFY_SERVICE]).partition(".")
                data: dict[str, Any] = {"title": title, "message": message}
                if actions or link:
                    data["data"] = {
                        "tag": tag,
                        "actions": actions,
                        **({"url": link} if link else {}),
                    }
                await self.hass.services.async_call(domain, service, data)
        except Exception:
            _LOGGER.exception("Could not send the Cronkeeper notification %r", title)


async def async_report(
    hass: HomeAssistant, hub: Hub, tag: str | None = None, host: str | None = None
) -> dict[str, Any]:
    """Return the state of the scripts and probes, with a text ready for a summary."""
    texts = await async_texts(hass)
    items = [
        (key, item)
        for key, item in sorted(hub.items().items(), key=lambda pair: (pair[1].kind, pair[0]))
        if (tag is None or tag in item.tags)
        and (host is None or item.host == host)
        and item.status != Status.RETIRED
    ]
    keys = [key for key, _ in items]
    problems = [key for key, item in items if item.is_problem]
    paused = [key for key, item in items if item.status == Status.PAUSED]
    has_scripts = any(item.kind == KIND_SCRIPT for _, item in items)
    has_probes = any(item.kind == KIND_PROBE for _, item in items)
    suffix = "_both" if has_scripts and has_probes else "_probes" if has_probes else ""
    if not items:
        text = _text(texts, "report_empty")
    elif not problems:
        text = _text(texts, f"report_ok{suffix}", count=len(items))
    else:
        text = _text(texts, f"report_problems{suffix}", problems=len(problems), count=len(items))
        hosts, others = group_by_silent_host(hub, problems)
        lines = [host_line(hub, h, k, texts) for h, k in hosts.items()]
        lines += [describe(hub, item, texts) for key in others if (item := hub.get(key))]
        text += "\n" + "\n".join(f"• {line}" for line in lines)
    if paused:
        text += "\n" + _text(texts, "report_paused", count=len(paused))
    scripts = hub.scripts
    return {
        "text": text,
        "count": len(items),
        "problems": len(problems),
        "silent_hosts": sorted(h for h in scripts.silent_hosts if host is None or h == host),
        "scripts": [
            {
                "id": key,
                "title": hub.title(item),
                "status": item.status,
                "reason": item.reason,
                "severity": item.severity,
                "host": item.host,
                "tags": list(item.tags),
                "acknowledged": item.acknowledged,
                "last_run": _iso(scripts.scripts[key].state.last_end),
                "last_success": _iso(scripts.scripts[key].state.last_success),
                "next_run": _iso(scripts.next_run(scripts.scripts[key])),
                "message": scripts.scripts[key].state.last_message,
            }
            for key, item in items
            if item.kind == KIND_SCRIPT and key in keys
        ],
        "probes": [
            {
                "id": probe.probe.id,
                "title": hub.title(probe),
                "type": probe.probe.type,
                "status": probe.status,
                "reason": probe.reason,
                "severity": probe.severity,
                "host": probe.host,
                "tags": list(probe.tags),
                "acknowledged": probe.acknowledged,
                "last_check": _iso(probe.state.last_check),
                "last_ok": _iso(probe.state.last_ok),
                "response_time": probe.state.response_time,
                "days_left": probe.state.days_left,
                "message": probe.state.last_detail,
            }
            for _, item in items
            if item.kind == KIND_PROBE
            and (probe := hub.probes.probes.get(item.key.removeprefix(PROBE_KEY_PREFIX)))
        ],
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
