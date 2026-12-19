"""The guide exists in English and French with the same structure."""

import re
from pathlib import Path

DOCS = Path(__file__).parents[1] / "docs"


def structure(language: str) -> tuple[list[int], int, int]:
    text = (DOCS / language / "guide.md").read_text(encoding="utf-8")
    headings = [len(match) for match in re.findall(r"^(#+) ", text, flags=re.MULTILINE)]
    table_rows = len(re.findall(r"^\|", text, flags=re.MULTILINE))
    code_blocks = text.count("```")
    return headings, table_rows, code_blocks


def test_same_structure():
    assert structure("en") == structure("fr")


def test_every_header_field_is_documented():
    from custom_components.cronkeeper.header import REPEATABLE_FIELDS, SINGLE_FIELDS  # noqa: PLC0415

    for language in ("en", "fr"):
        text = (DOCS / language / "guide.md").read_text(encoding="utf-8")
        for name in SINGLE_FIELDS | REPEATABLE_FIELDS:
            assert f"`{name}`" in text, (language, name)


def test_readmes_link_each_other():
    root = DOCS.parent
    assert "README.fr.md" in (root / "README.md").read_text(encoding="utf-8")
    assert "README.md" in (root / "README.fr.md").read_text(encoding="utf-8")


def test_every_probe_key_is_documented():
    from custom_components.cronkeeper.probe import KNOWN_KEYS  # noqa: PLC0415

    for language in ("en", "fr"):
        text = (DOCS / language / "guide.md").read_text(encoding="utf-8")
        for name in KNOWN_KEYS:
            assert f"`{name}`" in text, (language, name)


def test_probes_template_is_valid():
    import yaml  # noqa: PLC0415

    from custom_components.cronkeeper.probe import parse_probe  # noqa: PLC0415

    template = DOCS.parent / "templates" / "cronkeeper.yaml"
    probes = [parse_probe(item) for item in yaml.safe_load(template.read_text())["probes"]]
    assert len({probe.type for probe in probes}) == 5
