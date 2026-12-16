"""Constants for Cronkeeper."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "cronkeeper"

SUBENTRY_REPOSITORY: Final = "repository"

CONF_PATH: Final = "path"
CONF_INCLUDE: Final = "include"
CONF_SCAN_INTERVAL: Final = "scan_interval"

DEFAULT_INCLUDE: Final = ("*.sh", "*.py")
DEFAULT_SCAN_INTERVAL_MIN: Final = 60
MIN_SCAN_INTERVAL_MIN: Final = 5
MAX_SCAN_INTERVAL_MIN: Final = 1440

# Keys whose values never appear in diagnostics.
TO_REDACT: Final = frozenset({"token", "secret", "webhook_secret"})
