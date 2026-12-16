"""Config flow for Cronkeeper.

The integration has a single config entry. Each folder of scripts it watches is
a "repository" config subentry, added and changed from the integration page.
For now a repository is a local folder under the Home Assistant configuration
folder (kept in sync by any means: git pull, rsync, a network share).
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
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_INCLUDE,
    CONF_LOCAL_ONLY,
    CONF_NOTIFY_RECOVERY,
    CONF_NOTIFY_SCRIPT,
    CONF_NOTIFY_SERVICE,
    CONF_PATH,
    CONF_REMINDER_HOURS,
    CONF_SCAN_INTERVAL,
    CONF_WEBHOOK_SECRET,
    DEFAULT_FIELDS,
    DEFAULT_INCLUDE,
    DEFAULT_SCAN_INTERVAL_MIN,
    DOMAIN,
    MAX_SCAN_INTERVAL_MIN,
    MIN_SCAN_INTERVAL_MIN,
    SUBENTRY_REPOSITORY,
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
        """Folders of scripts are subentries."""
        return {SUBENTRY_REPOSITORY: RepositorySubentryFlow}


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
            if service and (
                "." not in service or not self.hass.services.has_service(*service.split(".", 1))
            ):
                errors[CONF_NOTIFY_SERVICE] = "unknown_service"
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
        }
        for key, default in DEFAULT_FIELDS.items():
            schema[vol.Optional(key, default=values.get(key, default))] = TextSelector()
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema), errors=errors)
