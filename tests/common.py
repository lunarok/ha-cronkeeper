"""Shared test data and helpers."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cronkeeper.const import DOMAIN

SECRET = "test-secret-0123456789"
BACKUP = """#!/bin/sh
# --- cronkeeper ---
# id: nightly-backup
# title: Nightly backup
# title.fr: Sauvegarde nocturne
# cron: 0 3 * * * root /opt/nightly-backup.sh
# host: backup-host
# grace: 30m
# result: json
# result.fields: status(enum: ok|partial|failure), size(number, GB), failed(list)
# severity: critical
# --- end ---
"""
GPU = """#!/usr/bin/env python3
# --- cronkeeper ---
# id: gpu-watch
# title: GPU watch
# schedule: every 5m
# --- end ---
"""
REPO_ID = "repo1"


def entity_id(hass: HomeAssistant, entry: MockConfigEntry, script_id: str, key: str) -> str:
    registry = er.async_get(hass)
    for platform in ("sensor", "binary_sensor", "switch", "button"):
        found = registry.async_get_entity_id(
            platform, DOMAIN, f"{entry.entry_id}_{script_id}_{key}"
        )
        if found:
            return found
    raise AssertionError(f"no entity {script_id} {key}")


def state(hass, entry, script_id, key):
    return hass.states.get(entity_id(hass, entry, script_id, key))
