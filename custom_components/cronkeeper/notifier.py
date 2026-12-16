"""Notifications and the text report.

Notifications go through the user's own script (called with named fields that
can be renamed in the options) or a plain ``notify`` action. Rules:

- one message when a script enters a problem (grouped with the others that
  enter one within a short delay), one when it is back to normal;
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
    EVENT_STATUS_CHANGED,
)
from .header import Severity
from .state import PROBLEMS, Status

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .manager import ScriptManager, Watched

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


def status_label(texts: dict[str, str], status: str) -> str:
    """Return the translated name of a status."""
    return texts.get(f"entity.sensor.status.state.{status}", status)


def reason_label(texts: dict[str, str], reason: str) -> str:
    """Return the translated explanation of a reason."""
    return texts.get(f"entity.sensor.status.state_attributes.reason.state.{reason}", reason)


def describe(manager: ScriptManager, item: Watched, texts: dict[str, str]) -> str:
    """Return one line about a script: title, status and why."""
    line = _text(
        texts,
        "script_line",
        title=manager.title(item),
        status=status_label(texts, item.status),
        reason=reason_label(texts, item.reason),
    )
    if item.state.last_message and item.status in (Status.FAILED, Status.PARTIAL):
        line += f" — {item.state.last_message}"
    return line


@dataclass(slots=True)
class _Pending:
    problems: list[str] = field(default_factory=list)
    recovered: list[str] = field(default_factory=list)


class Notifier:
    """Send notifications for status changes of one entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, manager: ScriptManager) -> None:
        """Prepare the notifier; call :meth:`async_start`."""
        self.hass = hass
        self.entry = entry
        self.manager = manager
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
        script_id = event.data["id"]
        item = self.manager.scripts.get(script_id)
        if item is None or item.header.severity is Severity.INFO:
            return
        old, new = Status(event.data["old_status"]), Status(event.data["new_status"])
        if new in PROBLEMS and new != old:
            self._queue(self._pending.problems, script_id)
        elif old in PROBLEMS and new is Status.OK:
            self._last_sent.pop(script_id, None)
            if self.options.get(CONF_NOTIFY_RECOVERY, True):
                self._queue(self._pending.recovered, script_id)

    def _queue(self, bucket: list[str], script_id: str) -> None:
        if script_id not in bucket:
            bucket.append(script_id)
        if self._flush_cancel is None:
            self._flush_cancel = async_call_later(self.hass, GROUP_DELAY, self._flush)

    @callback
    def _mobile_action(self, event: Event) -> None:
        action = str(event.data.get("action", ""))
        if action.startswith(ACK_ACTION_PREFIX):
            script_id = action.removeprefix(ACK_ACTION_PREFIX)
            if script_id in self.manager.scripts:
                self.manager.async_acknowledge(script_id)

    async def _flush(self, _now: datetime | None = None) -> None:
        self._flush_cancel = None
        pending, self._pending = self._pending, _Pending()
        problems = [
            sid
            for sid in pending.problems
            if sid in self.manager.scripts and self.manager.scripts[sid].is_problem
        ]
        recovered = [
            sid
            for sid in pending.recovered
            if sid in self.manager.scripts and self.manager.scripts[sid].status is Status.OK
        ]
        if problems:
            await self.async_send_problems(problems)
        if recovered:
            await self.async_send_recovered(recovered)

    async def _remind(self, _now: datetime | None = None) -> None:
        hours = int(self.options.get(CONF_REMINDER_HOURS, 0) or 0)
        if not hours:
            return
        now = dt_util.utcnow()
        due = [
            sid
            for sid, item in self.manager.scripts.items()
            if item.is_problem
            and not item.state.acknowledged
            and item.header.severity is not Severity.INFO
            and now - self._last_sent.get(sid, now) >= timedelta(hours=hours)
        ]
        if due:
            await self.async_send_problems(due, reminder=True)

    # --- Sending ---------------------------------------------------------------------------

    async def async_send_problems(self, script_ids: list[str], reminder: bool = False) -> None:
        """Send one message for these problems."""
        texts = await async_texts(self.hass)
        items = [self.manager.scripts[sid] for sid in script_ids]
        if len(items) == 1:
            item = items[0]
            title = _text(
                texts,
                "reminder_title" if reminder else "problem_title",
                title=self.manager.title(item),
                status=status_label(texts, item.status),
            )
            lines = [describe(self.manager, item, texts)]
            language = (self.hass.config.language or "en").split("-")[0]
            expected = item.header.text("expected", language)
            if expected:
                lines.append(_text(texts, "expected", expected=expected))
            link = item.header.docs
        else:
            title = _text(
                texts, "reminder_many_title" if reminder else "problems_title", count=len(items)
            )
            lines = [f"• {describe(self.manager, item, texts)}" for item in items]
            link = None
        actions = [
            {"action": f"{ACK_ACTION_PREFIX}{sid}", "title": _text(texts, "acknowledge")}
            for sid in script_ids[:3]
        ]
        await self._send(
            title, "\n".join(lines), f"cronkeeper_{'_'.join(script_ids)}", link, actions
        )
        now = dt_util.utcnow()
        for sid in script_ids:
            self._last_sent[sid] = now

    async def async_send_recovered(self, script_ids: list[str]) -> None:
        """Send one message for these scripts back to normal."""
        texts = await async_texts(self.hass)
        titles = [self.manager.title(self.manager.scripts[sid]) for sid in script_ids]
        if len(titles) == 1:
            title = _text(texts, "recovered_title", title=titles[0])
        else:
            title = _text(texts, "recovered_many_title", count=len(titles))
        message = _text(texts, "recovered_message", titles=", ".join(titles))
        await self._send(title, message, f"cronkeeper_{'_'.join(script_ids)}", None, [], clear=True)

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
    hass: HomeAssistant, manager: ScriptManager, tag: str | None = None, host: str | None = None
) -> dict[str, Any]:
    """Return the state of the scripts, with a text ready for a summary."""
    texts = await async_texts(hass)
    items = [
        (sid, item)
        for sid, item in sorted(manager.scripts.items())
        if (tag is None or tag in item.header.tags)
        and (host is None or item.header.host == host)
        and item.status is not Status.RETIRED
    ]
    problems = [(sid, item) for sid, item in items if item.is_problem]
    paused = [sid for sid, item in items if item.status is Status.PAUSED]
    if not items:
        text = _text(texts, "report_empty")
    elif not problems:
        text = _text(texts, "report_ok", count=len(items))
    else:
        text = _text(texts, "report_problems", problems=len(problems), count=len(items))
        text += "\n" + "\n".join(f"• {describe(manager, item, texts)}" for _, item in problems)
    if paused:
        text += "\n" + _text(texts, "report_paused", count=len(paused))
    return {
        "text": text,
        "count": len(items),
        "problems": len(problems),
        "scripts": [
            {
                "id": sid,
                "title": manager.title(item),
                "status": item.status,
                "reason": item.reason,
                "severity": item.header.severity,
                "host": item.header.host,
                "tags": list(item.header.tags),
                "acknowledged": item.state.acknowledged,
                "last_run": _iso(item.state.last_end),
                "last_success": _iso(item.state.last_success),
                "next_run": _iso(manager.next_run(item)),
                "message": item.state.last_message,
            }
            for sid, item in items
        ],
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
