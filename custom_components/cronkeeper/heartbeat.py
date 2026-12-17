"""Outgoing heartbeat: watch the watcher.

Everything lives in Home Assistant, so nothing here can see Home Assistant (or
its host) go down. When a heartbeat URL is set, Home Assistant calls it at a
fixed interval; a free external service such as healthchecks.io alerts you
when the calls stop. The URL is a secret: it never shows in entities or
diagnostics.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import aiohttp
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .manager import signal_update

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)

TIMEOUT = 10


class Heartbeat:
    """Call a URL at an interval and remember how it went."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, url: str, interval: timedelta
    ) -> None:
        """Prepare the heartbeat; call :meth:`async_start`."""
        self.hass = hass
        self.entry = entry
        self.url = url
        self.interval = interval
        self.last_ping: datetime | None = None
        self.last_success: datetime | None = None
        self.last_error: str | None = None
        self._unsubscribe: CALLBACK_TYPE | None = None

    @property
    def ok(self) -> bool | None:
        """Return True when the last call succeeded (None before the first one)."""
        if self.last_ping is None:
            return None
        return self.last_error is None

    @callback
    def async_start(self) -> None:
        """Send now, then at every interval."""
        self._unsubscribe = async_track_time_interval(self.hass, self._async_ping, self.interval)
        self.entry.async_create_background_task(self.hass, self.async_ping(), f"{DOMAIN} heartbeat")

    @callback
    def async_stop(self) -> None:
        """Stop sending."""
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None

    async def _async_ping(self, _now: datetime) -> None:
        await self.async_ping()

    async def async_ping(self) -> None:
        """Call the URL once."""
        session = async_get_clientsession(self.hass)
        error: str | None = None
        try:
            async with (
                asyncio.timeout(TIMEOUT),
                session.get(self.url, allow_redirects=True) as response,
            ):
                if response.status >= 400:
                    error = f"HTTP {response.status}"
        except TimeoutError:
            error = "timeout"
        except (aiohttp.ClientError, OSError) as err:
            error = type(err).__name__
        now = dt_util.utcnow()
        if error is not None and self.last_error is None:
            _LOGGER.warning("Cronkeeper heartbeat failed: %s", error)
        self.last_ping = now
        self.last_error = error
        if error is None:
            self.last_success = now
        async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))
