# Working on this repository

Cronkeeper is a Home Assistant custom integration (HACS), domain `cronkeeper`.

## Rules

- **Public repository, no personal context.** No real IP address, host name,
  person name, real entity id, password or token anywhere: code, tests,
  fixtures, screenshots, docs, release notes. Use neutral examples
  (`192.0.2.10`, `example.com`, `backup-host`, `nightly-backup.sh`).
- **No link to a Claude conversation** in commits, pull requests, releases or
  docs: no session trailer line and no claude.ai URL that points to a session,
  a chat, a project or a share. Generic links (Claude Code or Home Assistant
  public documentation) are fine. CI enforces it
  (`.github/scripts/pr_checks.py`).
- Code and technical identifiers in English. User interface, docs, release
  notes: English **and** French, same translation keys (`strings.json`,
  `translations/en.json`, `translations/fr.json`; checked by the tests).
- Modern integration: config flow and subentries (no YAML), coordinators,
  stable `unique_id`, `has_entity_name`, `translation_key` on every entity,
  diagnostics with secrets masked, repairs, translated exceptions.
- Every pull request: bilingual release notes (`## English`, `## Français`),
  `manifest.json` version bumped above the last tag.
- One branch per change, pull request reviewed before merge, never push to `main`.

## Checks

```bash
pip install -r requirements_test.txt
pytest
ruff check . && ruff format --check .
```
