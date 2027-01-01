"""Constants for Cronkeeper."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "cronkeeper"

SUBENTRY_REPOSITORY: Final = "repository"
SUBENTRY_PROBE: Final = "probe"

# What is watched: scripts (passive) and probes (active).
KIND_SCRIPT: Final = "script"
KIND_PROBE: Final = "probe"
PROBE_KEY_PREFIX: Final = "probe:"
HOST_KEY_PREFIX: Final = "host:"

CONF_PATH: Final = "path"
CONF_INCLUDE: Final = "include"
CONF_SCAN_INTERVAL: Final = "scan_interval"

DEFAULT_INCLUDE: Final = ("*.sh", "*.py")
DEFAULT_SCAN_INTERVAL_MIN: Final = 60
MIN_SCAN_INTERVAL_MIN: Final = 5
MAX_SCAN_INTERVAL_MIN: Final = 1440

# Keys whose values never appear in diagnostics.
TO_REDACT: Final = frozenset({"token", "secret", "webhook_secret", "headers", "heartbeat_url"})

CONF_WEBHOOK_SECRET: Final = "webhook_secret"
CONF_LOCAL_ONLY: Final = "local_only"

TOKEN_HEADER: Final = "X-Cronkeeper-Token"
MAX_BODY_BYTES: Final = 64 * 1024

EVENT_STATUS_CHANGED: Final = "cronkeeper_status_changed"
EVENT_RUN_FINISHED: Final = "cronkeeper_run_finished"
EVENT_HOST_STATUS_CHANGED: Final = "cronkeeper_host_status_changed"
EVENT_HOST_RESTARTED: Final = "cronkeeper_host_restarted"

ISSUE_DUPLICATE_SCRIPT: Final = "duplicate_script"
ISSUE_SCRIPT_RETIRED: Final = "script_retired"
ISSUE_INVALID_FIELD: Final = "invalid_field"

ATTR_DURATION: Final = "duration"

# Notification options (options of the main entry).
CONF_NOTIFY_SCRIPT: Final = "notify_script"
CONF_NOTIFY_SERVICE: Final = "notify_service"
CONF_NOTIFY_RECOVERY: Final = "notify_recovery"
CONF_REMINDER_HOURS: Final = "reminder_hours"
CONF_FIELD_TITLE: Final = "field_title"
CONF_FIELD_MESSAGE: Final = "field_message"
CONF_FIELD_TAG: Final = "field_tag"
CONF_FIELD_LINK: Final = "field_link"
CONF_FIELD_CLEAR: Final = "field_clear"
CONF_FIELD_ACTIONS: Final = "field_actions"
DEFAULT_FIELDS: Final = {
    CONF_FIELD_TITLE: "title",
    CONF_FIELD_MESSAGE: "message",
    CONF_FIELD_TAG: "tag",
    CONF_FIELD_LINK: "link",
    CONF_FIELD_CLEAR: "clear",
    CONF_FIELD_ACTIONS: "actions",
}

# Runs excused after a host starts, in minutes (options of the main entry). 0: never.
CONF_STARTUP_GRACE: Final = "startup_grace"
DEFAULT_STARTUP_GRACE_MIN: Final = 10
MAX_STARTUP_GRACE_MIN: Final = 60

# Outgoing heartbeat (options of the main entry).
CONF_HEARTBEAT_URL: Final = "heartbeat_url"
CONF_HEARTBEAT_INTERVAL: Final = "heartbeat_interval"
DEFAULT_HEARTBEAT_INTERVAL_MIN: Final = 5
