"""Config flow and repository subentries."""

from pathlib import Path

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronkeeper.config_flow import parse_patterns
from custom_components.cronkeeper.const import (
    CONF_INCLUDE,
    CONF_LOCAL_ONLY,
    CONF_PATH,
    CONF_SCAN_INTERVAL,
    CONF_WEBHOOK_SECRET,
    DOMAIN,
    SUBENTRY_REPOSITORY,
)


async def test_create_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Cronkeeper"


async def test_single_instance(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def _add_repository(hass: HomeAssistant, entry: MockConfigEntry, user_input: dict):
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_REPOSITORY), context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.subentries.async_configure(result["flow_id"], user_input)


async def test_add_repository(
    hass: HomeAssistant, entry: MockConfigEntry, config_dir: Path
) -> None:
    result = await _add_repository(
        hass,
        entry,
        {CONF_PATH: "scripts/cron", CONF_INCLUDE: "*.sh, *.py *.ps1", CONF_SCAN_INTERVAL: 30},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "cron"
    subentry = next(iter(entry.subentries.values()))
    expected = str((config_dir / "scripts" / "cron").resolve())
    assert subentry.unique_id == expected
    data = dict(subentry.data)
    assert len(data.pop(CONF_WEBHOOK_SECRET)) >= 16
    assert data == {
        CONF_PATH: expected,
        CONF_INCLUDE: ["*.sh", "*.py", "*.ps1"],
        CONF_SCAN_INTERVAL: 30,
        CONF_LOCAL_ONLY: True,
    }


async def test_secret_too_short(
    hass: HomeAssistant, entry: MockConfigEntry, config_dir: Path
) -> None:
    result = await _add_repository(
        hass,
        entry,
        {
            CONF_PATH: "scripts/cron",
            CONF_INCLUDE: "*.sh",
            CONF_SCAN_INTERVAL: 60,
            CONF_WEBHOOK_SECRET: "short",
        },
    )
    assert result["errors"] == {CONF_WEBHOOK_SECRET: "secret_too_short"}


@pytest.mark.parametrize(
    ("path", "error"),
    [
        ("missing", "not_found"),
        ("../elsewhere", "outside_config"),
        ("/", "outside_config"),
        ("file.txt", "not_a_directory"),
    ],
)
async def test_repository_path_errors(
    hass: HomeAssistant, entry: MockConfigEntry, config_dir: Path, path: str, error: str
) -> None:
    (config_dir / "file.txt").write_text("x")
    result = await _add_repository(
        hass, entry, {CONF_PATH: path, CONF_INCLUDE: "*.sh", CONF_SCAN_INTERVAL: 60}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_PATH: error}


async def test_repository_needs_a_pattern(
    hass: HomeAssistant, entry: MockConfigEntry, config_dir: Path
) -> None:
    result = await _add_repository(
        hass, entry, {CONF_PATH: "scripts/cron", CONF_INCLUDE: " , ", CONF_SCAN_INTERVAL: 60}
    )
    assert result["errors"] == {CONF_INCLUDE: "no_pattern"}


async def test_repository_once(
    hass: HomeAssistant, entry: MockConfigEntry, config_dir: Path
) -> None:
    user_input = {CONF_PATH: "scripts/cron", CONF_INCLUDE: "*.sh", CONF_SCAN_INTERVAL: 60}
    await _add_repository(hass, entry, user_input)
    absolute = {**user_input, CONF_PATH: str(config_dir / "scripts" / "cron")}
    result = await _add_repository(hass, entry, absolute)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reconfigure_repository(
    hass: HomeAssistant, entry: MockConfigEntry, config_dir: Path
) -> None:
    await _add_repository(
        hass, entry, {CONF_PATH: "scripts/cron", CONF_INCLUDE: "*.sh", CONF_SCAN_INTERVAL: 60}
    )
    (config_dir / "other").mkdir()
    subentry = next(iter(entry.subentries.values()))
    secret = subentry.data[CONF_WEBHOOK_SECRET]
    result = await entry.start_subentry_reconfigure_flow(hass, subentry.subentry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {CONF_PATH: "scripts/cron", CONF_INCLUDE: "*.py", CONF_SCAN_INTERVAL: 120},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    subentry = entry.subentries[subentry.subentry_id]
    assert subentry.data[CONF_INCLUDE] == ["*.py"]
    assert subentry.data[CONF_SCAN_INTERVAL] == 120
    # The secret is kept when reconfiguring.
    assert subentry.data[CONF_WEBHOOK_SECRET] == secret


def test_parse_patterns() -> None:
    assert parse_patterns("*.sh,*.py  backup-*") == ["*.sh", "*.py", "backup-*"]
    assert parse_patterns("  ") == []
