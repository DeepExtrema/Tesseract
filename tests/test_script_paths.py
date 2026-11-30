"""Shipped helper scripts take machine paths from their caller, never from
a hard-coded user or vault location."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

pytestmark = pytest.mark.skipif(
    not (SCRIPTS / "probe_server.py").is_file(), reason="scripts/ is not in the source archive; run these tests from a git checkout")
# a Windows absolute path: drive letter, colon, backslash
_DRIVE_PATH = re.compile(r"\b[A-Za-z]:\\")


def test_scripts_carry_no_absolute_windows_paths():
    for name in ("librarian-task.cmd", "migrate-vault.ps1", "probe_server.py",
                 "install_conventions.py"):
        text = (SCRIPTS / name).read_text(encoding="utf-8")
        hits = [line for line in text.splitlines() if _DRIVE_PATH.search(line)]
        assert hits == [], f"{name}: {hits}"


def test_librarian_task_takes_vault_from_env_and_venv_from_its_folder():
    text = (SCRIPTS / "librarian-task.cmd").read_text(encoding="utf-8")
    assert "%TESSERACT_VAULT_PATH%" in text
    assert "%~dp0..\\.venv\\" in text


def test_migrate_vault_requires_source_and_dest():
    text = (SCRIPTS / "migrate-vault.ps1").read_text(encoding="utf-8")
    assert "[Parameter(Mandatory=$true)][string]$Source" in text
    assert "[Parameter(Mandatory=$true)][string]$Dest" in text


def test_probe_server_needs_a_vault_when_env_is_unset(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "TESSERACT_VAULT_PATH"}
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "probe_server.py"),
         "--exe", str(tmp_path / "missing-exe")],
        capture_output=True, text=True, env=env, timeout=30,
    )
    assert proc.returncode == 2
    assert "--vault" in proc.stderr
