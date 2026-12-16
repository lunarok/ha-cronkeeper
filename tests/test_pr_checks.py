"""Repository rules checked on pull requests, and on the files themselves."""

import importlib.util
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]
_spec = importlib.util.spec_from_file_location("pr_checks", ROOT / ".github/scripts/pr_checks.py")
pr_checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr_checks)


def test_forbidden_links():
    text = "\n".join(
        [
            "Fix the parser",
            "Claude-Session: https://example.invalid/x",
            "see https://claude.ai/code/session_0123456789",
            "see https://claude.ai/chat/abc",
            "see https://claude.ai/project/abc",
            "Docs: https://code.claude.com/docs/en/overview",
            "Generated with [Claude Code](https://claude.com/claude-code)",
            "Co-Authored-By: Claude <noreply@anthropic.com>",
        ]
    )
    assert pr_checks.forbidden_links(text) == [
        "Claude-Session: https://example.invalid/x",
        "see https://claude.ai/code/session_0123456789",
        "see https://claude.ai/chat/abc",
        "see https://claude.ai/project/abc",
    ]


TEMPLATE = (ROOT / ".github/pull_request_template.md").read_text(encoding="utf-8")


def test_empty_template_is_refused():
    assert pr_checks.missing_notes(TEMPLATE) == ["English", "Français"]


def test_filled_notes():
    body = TEMPLATE.replace("### New\n", "### New\n- Folder of scripts\n").replace(
        "### Nouveautés\n", "### Nouveautés\n- Dossier de scripts\n"
    )
    assert pr_checks.missing_notes(body) == []
    assert pr_checks.missing_notes(body.split("## Français")[0]) == ["Français"]


def test_version():
    assert pr_checks.version_error("0.1.0", []) is None
    assert pr_checks.version_error("0.1.0", ["v0.0.9", "other"]) is None
    assert "higher" in pr_checks.version_error("0.1.0", ["v0.1.0"])
    assert "higher" in pr_checks.version_error("0.0.9", ["v0.1.0"])
    assert "not X.Y.Z" in pr_checks.version_error("1.0", [])


def test_tracked_files_have_no_conversation_link():
    files = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    for name in files:
        path = ROOT / name
        if name == "tests/test_pr_checks.py" or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        assert pr_checks.forbidden_links(text) == [], name


def test_changelog():
    text = (
        "# Changelog\n\n## 0.2.0\n\n### English\n\n- New\n\n### Français\n\n- Nouveau\n\n## 0.1.0\n"
    )
    assert pr_checks.changelog_error(text, "0.2.0") is None
    assert "no '## 0.3.0'" in pr_checks.changelog_error(text, "0.3.0")
    assert "Français" in pr_checks.changelog_error(text.replace("- Nouveau", ""), "0.2.0")
    assert pr_checks.changelog_section(text, "0.2.0").startswith("### English")


def test_current_changelog_matches_manifest():
    version = json.loads(
        (ROOT / "custom_components/cronkeeper/manifest.json").read_text(encoding="utf-8")
    )["version"]
    assert (
        pr_checks.changelog_error((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), version)
        is None
    )
