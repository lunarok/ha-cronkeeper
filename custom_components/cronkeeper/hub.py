"""One view over everything watched: scripts (passive) and probes (active).

Scripts are keyed by their id, probes by ``probe:<id>``. Notifications, the
report, the totals and the actions go through the hub, so that they treat
scripts and probes alike.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from .const import KIND_PROBE, PROBE_KEY_PREFIX

if TYPE_CHECKING:
    from datetime import timedelta

    from homeassistant.core import HomeAssistant

    from .header import Severity
    from .manager import ScriptManager
    from .probe_manager import ProbeManager


class Monitored(Protocol):
    """What the hub needs to know of a script or a probe."""

    kind: str
    status: str
    reason: str

    @property
    def key(self) -> str:
        """Return the key among everything watched."""

    @property
    def is_problem(self) -> bool:
        """Return True on a problem."""

    @property
    def severity(self) -> Severity:
        """Return the severity of a problem."""

    @property
    def acknowledged(self) -> bool:
        """Return True when the current problem was acknowledged."""

    @property
    def host(self) -> str | None:
        """Return the host (scripts) or device (probes)."""

    @property
    def tags(self) -> tuple[str, ...]:
        """Return the tags."""

    @property
    def docs(self) -> str | None:
        """Return the documentation link."""

    @property
    def message(self) -> str | None:
        """Return a message worth showing with the problem."""

    def label(self, language: str | None) -> str:
        """Return the title in a language."""

    def expected(self, language: str | None) -> str | None:
        """Return the expected result in a language."""


class Hub:
    """Scripts and probes of one config entry."""

    def __init__(self, hass: HomeAssistant, scripts: ScriptManager, probes: ProbeManager) -> None:
        """Keep both managers."""
        self.hass = hass
        self.scripts = scripts
        self.probes = probes

    @property
    def language(self) -> str:
        """Return the language of Home Assistant (two letters)."""
        return (self.hass.config.language or "en").split("-")[0]

    def items(self) -> dict[str, Monitored]:
        """Return everything watched, by key."""
        found: dict[str, Monitored] = dict(self.scripts.scripts)
        found.update({item.key: item for item in self.probes.probes.values()})
        return found

    def get(self, key: str) -> Monitored | None:
        """Return a script or a probe by key."""
        if key.startswith(PROBE_KEY_PREFIX):
            return self.probes.probes.get(key.removeprefix(PROBE_KEY_PREFIX))
        return self.scripts.scripts.get(key)

    def title(self, item: Monitored) -> str:
        """Return the title of a script or a probe in the language of Home Assistant."""
        return item.label(self.language)

    def problems(self) -> list[str]:
        """Return the keys of everything with a problem: scripts first, then probes."""
        return self.scripts.problems() + [
            self.probes.probes[pid].key for pid in self.probes.problems()
        ]

    def async_pause(self, key: str, duration: timedelta | None) -> None:
        """Pause a script or a probe."""
        if key.startswith(PROBE_KEY_PREFIX):
            self.probes.async_pause(key.removeprefix(PROBE_KEY_PREFIX), duration)
        else:
            self.scripts.async_pause(key, duration)

    def async_resume(self, key: str) -> None:
        """Resume a script or a probe."""
        if key.startswith(PROBE_KEY_PREFIX):
            self.probes.async_resume(key.removeprefix(PROBE_KEY_PREFIX))
        else:
            self.scripts.async_resume(key)

    def async_acknowledge(self, key: str) -> None:
        """Acknowledge the problem of a script or a probe."""
        if key.startswith(PROBE_KEY_PREFIX):
            self.probes.async_acknowledge(key.removeprefix(PROBE_KEY_PREFIX))
        else:
            self.scripts.async_acknowledge(key)

    @staticmethod
    def is_probe(item: Monitored) -> bool:
        """Return True for a probe."""
        return item.kind == KIND_PROBE
