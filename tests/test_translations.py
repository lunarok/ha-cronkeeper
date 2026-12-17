"""Every label exists, non-empty, in English and French, with the same placeholders."""

import json
import re
from pathlib import Path

import pytest

from custom_components.cronkeeper.header import ErrorCode, HeaderError

COMPONENT = Path(__file__).parents[1] / "custom_components" / "cronkeeper"
TRANSLATIONS = COMPONENT / "translations"
LANGUAGES = ("en", "fr")
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def flatten(tree: dict, prefix: str = "") -> dict[str, str]:
    flat: dict[str, str] = {}
    for key, value in tree.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(flatten(value, path))
        else:
            flat[path] = value
    return flat


REFERENCE = flatten(load(COMPONENT / "strings.json"))


def test_no_unexpected_language_file():
    assert {p.stem for p in TRANSLATIONS.glob("*.json")} == set(LANGUAGES)


def test_english_matches_strings():
    assert flatten(load(TRANSLATIONS / "en.json")) == REFERENCE


@pytest.mark.parametrize("language", LANGUAGES)
def test_same_keys(language):
    labels = flatten(load(TRANSLATIONS / f"{language}.json"))
    assert sorted(set(REFERENCE) - set(labels)) == [], f"{language}: missing keys"
    assert sorted(set(labels) - set(REFERENCE)) == [], f"{language}: unknown keys"


# Same rule as hassfest: no URL in labels (use placeholders instead).
URL = re.compile(
    r"(((ftp|ftps|scp|http|https|mqtt|mqtts|socket|socks5):\/\/|www\.)"
    r"[a-z0-9]+([\-\.]{1}[a-z0-9]+)*\.[a-z]{2,5}(:[0-9]{1,5})?(\/.*)?)",
    re.IGNORECASE,
)


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_url_nor_html(language):
    for key, value in flatten(load(TRANSLATIONS / f"{language}.json")).items():
        assert not URL.search(value), (language, key)
        assert "<" not in value, (language, key)


@pytest.mark.parametrize("language", LANGUAGES)
def test_labels_non_empty_with_same_placeholders(language):
    for key, value in flatten(load(TRANSLATIONS / f"{language}.json")).items():
        assert isinstance(value, str), f"{language}: {key} is not a string"
        assert value.strip(), f"{language}: {key} is empty"
        assert set(PLACEHOLDER.findall(value)) == set(PLACEHOLDER.findall(REFERENCE[key])), key


def test_every_flow_error_is_translated():
    source = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
    errors = {
        *re.findall(r'return None, "([a-z_]+)"', source),
        *re.findall(r'errors\[[A-Z_]+\] = "([a-z_]+)"', source),
    }
    errors |= set(re.findall(r'^    "[a-z_]+": "([a-z_]+)",$', source, flags=re.MULTILINE))
    errors.add("invalid_value")
    assert errors
    for error in errors:
        assert (
            f"config_subentries.repository.error.{error}" in REFERENCE
            or f"config_subentries.probe.error.{error}" in REFERENCE
            or f"options.error.{error}" in REFERENCE
        ), error


def test_every_header_error_has_a_repair():
    for code in ErrorCode:
        if HeaderError(code, 1).is_warning:
            continue
        assert f"issues.header_{code}.title" in REFERENCE, code
        assert f"issues.header_{code}.description" in REFERENCE, code


def test_services_are_translated():
    services = (COMPONENT / "services.yaml").read_text(encoding="utf-8")
    for name in re.findall(r"^([a-z_]+):", services, flags=re.MULTILINE):
        assert f"services.{name}.name" in REFERENCE, name


def test_every_probe_reason_and_status_is_translated():
    from custom_components.cronkeeper.probe import (  # noqa: PLC0415
        CheckError,
        ProbeReason,
        ProbeStatus,
    )

    prefix = "entity.sensor.probe_status"
    for status in ProbeStatus:
        assert f"{prefix}.state.{status}" in REFERENCE, status
    for reason in (*ProbeReason, *CheckError):
        assert f"{prefix}.state_attributes.reason.state.{reason}" in REFERENCE, reason


def test_every_probe_form_field_is_labelled():
    from custom_components.cronkeeper.config_flow import _probe_schema  # noqa: PLC0415
    from custom_components.cronkeeper.probe import ProbeType  # noqa: PLC0415

    for kind in ProbeType:
        assert f"config_subentries.probe.step.user.menu_options.{kind}" in REFERENCE
        for key in _probe_schema(kind, {}, adding=True).schema:
            step = f"config_subentries.probe.step.{kind}"
            assert f"{step}.data.{key}" in REFERENCE, (kind, key)
            assert f"{step}.data_description.{key}" in REFERENCE, (kind, key)
