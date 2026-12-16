"""Every label exists, non-empty, in English and French, with the same placeholders."""

import json
import re
from pathlib import Path

import pytest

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
    assert errors
    for error in errors:
        assert f"config_subentries.repository.error.{error}" in REFERENCE, error
