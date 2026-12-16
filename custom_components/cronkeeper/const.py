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

CONF_WEBHOOK_SECRET: Final = "webhook_secret"
CONF_LOCAL_ONLY: Final = "local_only"

TOKEN_HEADER: Final = "X-Cronkeeper-Token"
MAX_BODY_BYTES: Final = 64 * 1024

EVENT_STATUS_CHANGED: Final = "cronkeeper_status_changed"
EVENT_RUN_FINISHED: Final = "cronkeeper_run_finished"

ISSUE_DUPLICATE_SCRIPT: Final = "duplicate_script"
ISSUE_SCRIPT_RETIRED: Final = "script_retired"

ATTR_DURATION: Final = "duration"
