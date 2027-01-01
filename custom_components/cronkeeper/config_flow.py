"""Config flow for Cronkeeper.

The integration has a single config entry. Each folder of scripts it watches is
a "repository" config subentry, added and changed from the integration page.
For now a repository is a local folder under the Home Assistant configuration
folder (kept in sync by any means: git pull, rsync, a network share). Each
active probe is a "probe" subentry (probes may also come from a
``cronkeeper.yaml`` file in a folder; see ``probe.py``).
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import slugify

from .const import (
    CONF_HEARTBEAT_INTERVAL,
    CONF_HEARTBEAT_URL,
    CONF_INCLUDE,
    CONF_LOCAL_ONLY,
    CONF_NOTIFY_RECOVERY,
    CONF_NOTIFY_SCRIPT,
    CONF_NOTIFY_SERVICE,
    CONF_PATH,
    CONF_REMINDER_HOURS,
    CONF_SCAN_INTERVAL,
    CONF_STARTUP_GRACE,
    CONF_WEBHOOK_SECRET,
    DEFAULT_FIELDS,
    DEFAULT_HEARTBEAT_INTERVAL_MIN,
    DEFAULT_INCLUDE,
    DEFAULT_SCAN_INTERVAL_MIN,
    DEFAULT_STARTUP_GRACE_MIN,
    DOMAIN,
    MAX_SCAN_INTERVAL_MIN,
    MAX_STARTUP_GRACE_MIN,
    MIN_SCAN_INTERVAL_MIN,
    SUBENTRY_PROBE,
    SUBENTRY_REPOSITORY,
)
from .header import URL, Severity
from .probe import (
    DEFAULT_DAYS,
    DEFAULT_EXPECTED_STATUS,
    DEFAULT_FAILURES,
    DEFAULT_INTERVAL,
    DEFAULT_PING_COUNT,
    DEFAULT_SUCCESSES,
    DEFAULT_TIMEOUT,
    MAX_COUNT,
    MAX_INTERVAL,
    MAX_TIMEOUT,
    MIN_INTERVAL,
    HttpMethod,
    InvalidProbe,
    ProbeType,
    RecordType,
    format_headers,
    parse_probe,
    probe_to_dict,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


class CronkeeperConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create the single Cronkeeper entry."""

    VERSION = 1
    MINOR_VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm, then create the entry; repositories are added afterwards."""
        if user_input is not None:
            return self.async_create_entry(title="Cronkeeper", data={})
        return self.async_show_form(step_id="user")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Notifications are options of the entry."""
        return CronkeeperOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Folders of scripts and probes are subentries."""
        return {SUBENTRY_REPOSITORY: RepositorySubentryFlow, SUBENTRY_PROBE: ProbeSubentryFlow}


def parse_patterns(text: str) -> list[str]:
    """Split a comma or space separated list of glob patterns."""
    return [part for part in text.replace(",", " ").split() if part]


def resolve_folder(hass: HomeAssistant, path: str) -> tuple[Path | None, str | None]:
    """Resolve a folder relative to the configuration folder.

    Return the resolved path, or an error key. Runs in the executor: it touches
    the file system.
    """
    config_dir = Path(hass.config.config_dir).resolve()
    candidate = Path(path.strip())
    if not candidate.is_absolute():
        candidate = config_dir / candidate
    resolved = candidate.resolve()
    if resolved != config_dir and config_dir not in resolved.parents:
        return None, "outside_config"
    if not resolved.exists():
        return None, "not_found"
    if not resolved.is_dir():
        return None, "not_a_directory"
    return resolved, None


def _repository_schema(values: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_PATH, default=values.get(CONF_PATH, vol.UNDEFINED)): TextSelector(),
            vol.Required(
                CONF_INCLUDE,
                default=", ".join(values.get(CONF_INCLUDE, DEFAULT_INCLUDE)),
            ): TextSelector(),
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=values.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_MIN),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_SCAN_INTERVAL_MIN,
                    max=MAX_SCAN_INTERVAL_MIN,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement="min",
                )
            ),
            vol.Required(
                CONF_WEBHOOK_SECRET,
                default=values.get(CONF_WEBHOOK_SECRET) or secrets.token_urlsafe(24),
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT)),
            vol.Required(CONF_LOCAL_ONLY, default=values.get(CONF_LOCAL_ONLY, True)): (
                BooleanSelector()
            ),
        }
    )


MIN_SECRET_LENGTH = 16


class RepositorySubentryFlow(ConfigSubentryFlow):
    """Add or change a folder of scripts."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask for the folder, the file patterns and the reading interval."""
        return await self._async_step_form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change an existing repository."""
        return await self._async_step_form("reconfigure", user_input)

    async def _async_step_form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        reconfiguring = step_id == "reconfigure"
        current = self._get_reconfigure_subentry() if reconfiguring else None
        errors: dict[str, str] = {}
        values: dict[str, Any] = dict(current.data) if current else {}

        if user_input is not None:
            values = {**user_input, CONF_INCLUDE: parse_patterns(user_input[CONF_INCLUDE])}
            folder, error = await self.hass.async_add_executor_job(
                resolve_folder, self.hass, user_input[CONF_PATH]
            )
            if error:
                errors[CONF_PATH] = error
            elif not values[CONF_INCLUDE]:
                errors[CONF_INCLUDE] = "no_pattern"
            elif len(user_input[CONF_WEBHOOK_SECRET].strip()) < MIN_SECRET_LENGTH:
                errors[CONF_WEBHOOK_SECRET] = "secret_too_short"
            else:
                assert folder is not None
                unique_id = str(folder)
                for subentry in self._get_entry().subentries.values():
                    if (
                        subentry.subentry_type == SUBENTRY_REPOSITORY
                        and subentry.unique_id == unique_id
                        and (current is None or subentry.subentry_id != current.subentry_id)
                    ):
                        return self.async_abort(reason="already_configured")
                data = {
                    CONF_PATH: unique_id,
                    CONF_INCLUDE: values[CONF_INCLUDE],
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_WEBHOOK_SECRET: user_input[CONF_WEBHOOK_SECRET].strip(),
                    CONF_LOCAL_ONLY: user_input[CONF_LOCAL_ONLY],
                }
                title = folder.name or unique_id
                if current is not None:
                    return self.async_update_and_abort(
                        self._get_entry(),
                        current,
                        data=data,
                        title=title,
                        unique_id=unique_id,
                    )
                return self.async_create_entry(title=title, data=data, unique_id=unique_id)

        return self.async_show_form(
            step_id=step_id,
            data_schema=_repository_schema(values),
            errors=errors,
        )


def _suggested(values: dict[str, Any], key: str) -> dict[str, Any] | None:
    value = values.get(key)
    return {"suggested_value": value} if value not in (None, "") else None


class CronkeeperOptionsFlow(OptionsFlow):
    """Notification settings."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask where notifications go and when."""
        errors: dict[str, str] = {}
        values = dict(self.config_entry.options)
        if user_input is not None:
            service = (user_input.get(CONF_NOTIFY_SERVICE) or "").strip()
            heartbeat = (user_input.get(CONF_HEARTBEAT_URL) or "").strip()
            if service and (
                "." not in service or not self.hass.services.has_service(*service.split(".", 1))
            ):
                errors[CONF_NOTIFY_SERVICE] = "unknown_service"
            elif heartbeat and not URL.match(heartbeat):
                errors[CONF_HEARTBEAT_URL] = "invalid_url"
            else:
                data = {key: value for key, value in user_input.items() if value not in (None, "")}
                return self.async_create_entry(data=data)
            values = user_input
        schema: dict[Any, Any] = {
            vol.Optional(
                CONF_NOTIFY_SCRIPT, description=_suggested(values, CONF_NOTIFY_SCRIPT)
            ): EntitySelector(EntitySelectorConfig(domain="script")),
            vol.Optional(
                CONF_NOTIFY_SERVICE, description=_suggested(values, CONF_NOTIFY_SERVICE)
            ): TextSelector(),
            vol.Required(
                CONF_NOTIFY_RECOVERY, default=values.get(CONF_NOTIFY_RECOVERY, True)
            ): BooleanSelector(),
            vol.Required(
                CONF_REMINDER_HOURS, default=values.get(CONF_REMINDER_HOURS, 0)
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0, max=168, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="h"
                )
            ),
            vol.Required(
                CONF_STARTUP_GRACE,
                default=values.get(CONF_STARTUP_GRACE, DEFAULT_STARTUP_GRACE_MIN),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=MAX_STARTUP_GRACE_MIN,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement="min",
                )
            ),
        }
        for key, default in DEFAULT_FIELDS.items():
            schema[vol.Optional(key, default=values.get(key, default))] = TextSelector()
        schema[
            vol.Optional(CONF_HEARTBEAT_URL, description=_suggested(values, CONF_HEARTBEAT_URL))
        ] = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))
        schema[
            vol.Required(
                CONF_HEARTBEAT_INTERVAL,
                default=values.get(CONF_HEARTBEAT_INTERVAL, DEFAULT_HEARTBEAT_INTERVAL_MIN),
            )
        ] = NumberSelector(
            NumberSelectorConfig(
                min=1, max=60, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="min"
            )
        )
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema), errors=errors)


# --- Probes -------------------------------------------------------------------------------------

CONF_PROBE_ID = "id"
CONF_TITLE = "title"
CONF_TARGET = "target"
CONF_TAGS = "tags"

# Which error a wrong value gets, by key of the probe definition.
PROBE_ERRORS = {
    "id": "invalid_id",
    "target": "invalid_target",
    "expected_status": "invalid_status",
    "maintenance": "invalid_window",
    "headers": "invalid_headers",
    "json_path": "json_path_needed",
    "docs": "invalid_url",
    "nameserver": "invalid_target",
}


def _number(low: int, high: int, unit: str | None = None) -> NumberSelector:
    config = NumberSelectorConfig(min=low, max=high, step=1, mode=NumberSelectorMode.BOX)
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def _select(options: list[str], key: str) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN, translation_key=key)
    )


def _optional(key: str, values: dict[str, Any]) -> vol.Optional:
    return vol.Optional(key, description=_suggested(values, key))


def _probe_schema(kind: ProbeType, values: dict[str, Any], adding: bool) -> vol.Schema:
    """Return the form of a probe: what it checks, then how often and how strictly."""
    text = TextSelector()
    fields: dict[Any, Any] = {vol.Required(CONF_TITLE, default=values.get(CONF_TITLE, "")): text}
    if adding:
        fields[_optional(CONF_PROBE_ID, values)] = text
    target_type = TextSelectorType.URL if kind is ProbeType.HTTP else TextSelectorType.TEXT
    fields[vol.Required(CONF_TARGET, default=values.get(CONF_TARGET, ""))] = TextSelector(
        TextSelectorConfig(type=target_type)
    )
    match kind:
        case ProbeType.HTTP:
            fields[vol.Required("method", default=values.get("method", "GET"))] = _select(
                [m.value for m in HttpMethod], "method"
            )
            fields[
                vol.Required(
                    "expected_status",
                    default=values.get("expected_status", DEFAULT_EXPECTED_STATUS),
                )
            ] = text
            for key in ("keyword", "keyword_absent", "json_path", "json_value"):
                fields[_optional(key, values)] = text
            fields[
                vol.Required("max_response_time", default=values.get("max_response_time", 0))
            ] = _number(0, 600000, "ms")
            fields[
                vol.Required("follow_redirects", default=values.get("follow_redirects", True))
            ] = BooleanSelector()
            fields[vol.Required("verify_ssl", default=values.get("verify_ssl", True))] = (
                BooleanSelector()
            )
            fields[_optional("headers", values)] = TextSelector(TextSelectorConfig(multiline=True))
        case ProbeType.TLS:
            fields[vol.Required("port", default=values.get("port", 443))] = _number(1, 65535)
            fields[vol.Required("days", default=values.get("days", DEFAULT_DAYS))] = _number(
                0, 365, "d"
            )
        case ProbeType.TCP:
            fields[vol.Required("port", default=values.get("port", vol.UNDEFINED))] = _number(
                1, 65535
            )
        case ProbeType.ICMP:
            fields[vol.Required("count", default=values.get("count", DEFAULT_PING_COUNT))] = (
                _number(1, 10)
            )
        case ProbeType.DNS:
            fields[vol.Required("record_type", default=values.get("record_type", "A"))] = _select(
                [r.value for r in RecordType], "record_type"
            )
            fields[_optional("expected", values)] = text
            fields[_optional("nameserver", values)] = text
    fields[vol.Required("interval", default=values.get("interval", DEFAULT_INTERVAL))] = _number(
        MIN_INTERVAL, MAX_INTERVAL, "s"
    )
    fields[vol.Required("timeout", default=values.get("timeout", DEFAULT_TIMEOUT))] = _number(
        1, MAX_TIMEOUT, "s"
    )
    fields[vol.Required("failures", default=values.get("failures", DEFAULT_FAILURES))] = _number(
        1, MAX_COUNT
    )
    fields[vol.Required("successes", default=values.get("successes", DEFAULT_SUCCESSES))] = _number(
        1, MAX_COUNT
    )
    fields[vol.Required("severity", default=values.get("severity", "warning"))] = _select(
        [s.value for s in Severity], "severity"
    )
    for key in ("group", CONF_TAGS, "docs", "maintenance"):
        fields[_optional(key, values)] = text
    return vol.Schema(fields)


def _form_values(data: dict[str, Any]) -> dict[str, Any]:
    """Return the values of a stored probe as the form shows them."""
    values = dict(data)
    if isinstance(values.get("tags"), list):
        values["tags"] = ", ".join(values["tags"])
    if isinstance(values.get("headers"), dict):
        values["headers"] = format_headers(tuple(values["headers"].items()))
    return values


class ProbeSubentryFlow(ConfigSubentryFlow):
    """Add or change an active probe."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Ask what kind of probe."""
        return self.async_show_menu(step_id="user", menu_options=[t.value for t in ProbeType])

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a probe: its own kind of form."""
        kind = ProbeType(self._get_reconfigure_subentry().data["type"])
        return await self._async_step_probe(kind, None)

    async def async_step_http(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """HTTP(S) probe."""
        return await self._async_step_probe(ProbeType.HTTP, user_input)

    async def async_step_tls(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """TLS certificate probe."""
        return await self._async_step_probe(ProbeType.TLS, user_input)

    async def async_step_tcp(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """TCP port probe."""
        return await self._async_step_probe(ProbeType.TCP, user_input)

    async def async_step_icmp(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """ICMP (ping) probe."""
        return await self._async_step_probe(ProbeType.ICMP, user_input)

    async def async_step_dns(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """DNS probe."""
        return await self._async_step_probe(ProbeType.DNS, user_input)

    async def _async_step_probe(
        self, kind: ProbeType, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        current = self._get_reconfigure_subentry() if self.source == "reconfigure" else None
        values: dict[str, Any] = _form_values(dict(current.data)) if current else {}
        errors: dict[str, str] = {}
        if user_input is not None:
            values = dict(user_input)
            definition = {
                key: value for key, value in user_input.items() if value not in (None, "")
            }
            definition["type"] = kind.value
            if current is not None:
                definition[CONF_PROBE_ID] = current.data[CONF_PROBE_ID]
            elif not definition.get(CONF_PROBE_ID):
                definition[CONF_PROBE_ID] = slugify(user_input[CONF_TITLE], separator="-")[:64]
            try:
                probe = parse_probe(definition)
            except InvalidProbe as err:
                field = err.key
                if field == CONF_PROBE_ID and CONF_PROBE_ID not in user_input:
                    field = CONF_TITLE  # The id was made from the title.
                errors[field if field in user_input else "base"] = PROBE_ERRORS.get(
                    err.key, "invalid_value"
                )
            else:
                for subentry in self._get_entry().subentries.values():
                    if (
                        subentry.subentry_type == SUBENTRY_PROBE
                        and subentry.unique_id == probe.id
                        and (current is None or subentry.subentry_id != current.subentry_id)
                    ):
                        return self.async_abort(reason="already_configured")
                data = probe_to_dict(probe)
                title = probe.text(None)
                if current is not None:
                    return self.async_update_and_abort(
                        self._get_entry(), current, data=data, title=title, unique_id=probe.id
                    )
                return self.async_create_entry(title=title, data=data, unique_id=probe.id)
        return self.async_show_form(
            step_id=kind.value,
            data_schema=_probe_schema(kind, values, adding=current is None),
            errors=errors,
        )
