"""The call libraries, run for real against the webhooks of a test Home Assistant."""

import asyncio
import os
import shutil
import sys
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests.common import SECRET, state

CLIENT = Path(__file__).parents[1] / "client"

BASH_SCRIPT = f"""#!/usr/bin/env bash
# --- cronkeeper ---
# id: nightly-backup
# title: Nightly backup
# cron: 0 3 * * * root /opt/nightly-backup.sh
# --- end ---
set -euo pipefail
. {CLIENT / "cronkeeper.sh"}
ck_start
ck_log 'copying "data" \\ step 1'
ck_ok "done" '{{"status": "partial", "size": 3, "failed": ["usb"]}}'
ck_data '{{"size": 7}}'
"""

BASH_TRAP = f"""#!/usr/bin/env bash
# --- cronkeeper ---
# id: nightly-backup
# title: Nightly backup
# cron: 0 3 * * * root /opt/nightly-backup.sh
# --- end ---
set -euo pipefail
. {CLIENT / "cronkeeper.sh"}
ck_start
ck_trap
false
"""

PYTHON_SCRIPT = f"""#!/usr/bin/env python3
# --- cronkeeper ---
# id: gpu-watch
# title: GPU watch
# schedule: every 5m
# --- end ---
import sys
sys.path.insert(0, {str(CLIENT)!r})
import cronkeeper

with cronkeeper.run() as job:
    job.log("reading")
    job.data({{"temperature": 71}})
    raise RuntimeError("no GPU")
"""

pytestmark = pytest.mark.skipif(shutil.which("curl") is None, reason="needs curl")


@pytest.fixture
async def base_url(hass_client_no_auth) -> str:
    client = await hass_client_no_auth()
    return str(client.make_url("")).rstrip("/")


async def run_script(tmp_path: Path, name: str, text: str, base_url: str, **env) -> int:
    path = tmp_path / name
    path.write_text(text)
    path.chmod(0o755)
    environment = {
        "PATH": os.environ["PATH"],
        "CRONKEEPER_CONF": str(tmp_path / "missing.conf"),
        "CRONKEEPER_URL": base_url,
        "CRONKEEPER_TOKEN": SECRET,
        **env,
    }
    command = [sys.executable, "-I", str(path)] if name.endswith(".py") else ["bash", str(path)]
    process = await asyncio.create_subprocess_exec(*command, env=environment)
    return await asyncio.wait_for(process.wait(), timeout=60)


async def test_bash_library(
    hass: HomeAssistant, loaded: MockConfigEntry, base_url: str, tmp_path: Path
) -> None:
    assert await run_script(tmp_path, "nightly-backup.sh", BASH_SCRIPT, base_url) == 0
    await hass.async_block_till_done()
    status = state(hass, loaded, "nightly-backup", "status")
    assert status.state == "partial"
    assert status.attributes["last_message"] == "done"
    assert status.attributes["log"] == ['copying "data" \\ step 1']
    # The data report after the end: the field changes, the run stays as it ended.
    assert state(hass, loaded, "nightly-backup", "result_size").state == "7.0"


async def test_bash_trap_reports_failure(
    hass: HomeAssistant, loaded: MockConfigEntry, base_url: str, tmp_path: Path
) -> None:
    assert await run_script(tmp_path, "nightly-backup.sh", BASH_TRAP, base_url) == 1
    await hass.async_block_till_done()
    status = state(hass, loaded, "nightly-backup", "status")
    assert (status.state, status.attributes["last_exit_code"]) == ("failed", 1)


async def test_bash_never_breaks_the_script(tmp_path: Path) -> None:
    # Nothing listens there: the script still succeeds, quickly enough.
    code = await run_script(
        tmp_path, "nightly-backup.sh", BASH_SCRIPT, "http://127.0.0.1:9", CRONKEEPER_TOKEN="x"
    )
    assert code == 0


async def test_python_library(
    hass: HomeAssistant, loaded: MockConfigEntry, base_url: str, tmp_path: Path
) -> None:
    assert await run_script(tmp_path, "gpu-watch.py", PYTHON_SCRIPT, base_url) == 1
    await hass.async_block_till_done()
    status = state(hass, loaded, "gpu-watch", "status")
    assert status.state == "failed"
    assert status.attributes["last_message"] == "RuntimeError: no GPU"
    assert status.attributes["log"] == ["reading"]
