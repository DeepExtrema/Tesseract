"""Daily cap and backups for agent overwrites of notes outside Claude/ (D-3)."""

import os
import stat
from datetime import datetime

import pytest

from tesseract_mcp import indexer, server
from tesseract_mcp.locking import LockBusy, caretaker_lock
from tesseract_mcp.vault import VaultError


@pytest.fixture
def tool_vault(vault_dir, monkeypatch):
    monkeypatch.setenv("TESSERACT_VAULT_PATH", str(vault_dir))
    monkeypatch.delenv("TESSERACT_AGENT_OVERWRITES_PER_DAY", raising=False)
    server._vault = None
    yield vault_dir
    server._vault = None



def _backups(vault_dir):
    root = indexer.state_dir(vault_dir) / server.OVERWRITE_BACKUPS
    return sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []


def _human_notes(vault_dir, n):
    (vault_dir / "People").mkdir()
    for i in range(n):
        (vault_dir / "People" / f"p{i}.md").write_text(f"original {i}\n", encoding="utf-8")


def test_overwrites_outside_claude_stop_at_the_daily_cap_with_backups(tool_vault, monkeypatch):
    monkeypatch.setenv("TESSERACT_AGENT_OVERWRITES_PER_DAY", "2")
    _human_notes(tool_vault, 3)
    server.write_note("People/p0.md", "", confirm_outside_claude=True, overwrite=True)
    server.write_note("People/p1.md", "", confirm_outside_claude=True, overwrite=True)
    with pytest.raises(VaultError, match="0 left") as err:
        server.write_note("People/p2.md", "", confirm_outside_claude=True, overwrite=True)
    assert server.OVERWRITE_BACKUPS in str(err.value)
    assert (tool_vault / "People" / "p2.md").read_text(encoding="utf-8") == "original 2\n"
    backups = _backups(tool_vault)
    assert sorted(p.read_text(encoding="utf-8") for p in backups) == ["original 0\n", "original 1\n"]
    assert {p.name for p in backups} == {"p0.md", "p1.md"}


def test_overwrite_cap_defaults_to_twenty(tool_vault):
    _human_notes(tool_vault, 21)
    for i in range(20):
        server.write_note(f"People/p{i}.md", "", confirm_outside_claude=True, overwrite=True)
    with pytest.raises(VaultError, match="default 20"):
        server.write_note("People/p20.md", "", confirm_outside_claude=True, overwrite=True)
    assert len(_backups(tool_vault)) == 20


def test_zero_turns_overwrites_off_but_not_creates_or_claude_writes(tool_vault, monkeypatch):
    monkeypatch.setenv("TESSERACT_AGENT_OVERWRITES_PER_DAY", "0")
    _human_notes(tool_vault, 1)
    with pytest.raises(VaultError, match="0 left"):
        server.write_note("People/p0.md", "", confirm_outside_claude=True, overwrite=True)
    server.write_note("People/new.md", "hi\n", confirm_outside_claude=True)
    server.write_note("People/newer.md", "hi\n", confirm_outside_claude=True, overwrite=True)
    for _ in range(3):
        server.write_note("Claude/Inbox/x.md", "hi\n", overwrite=True)
    assert (tool_vault / "People" / "p0.md").read_text(encoding="utf-8") == "original 0\n"
    assert _backups(tool_vault) == []


def test_refused_overwrite_does_not_use_up_the_budget(tool_vault, monkeypatch):
    monkeypatch.setenv("TESSERACT_AGENT_OVERWRITES_PER_DAY", "1")
    _human_notes(tool_vault, 1)
    with caretaker_lock(indexer.state_dir(tool_vault)):
        with pytest.raises(LockBusy):
            server.write_note("People/p0.md", "", confirm_outside_claude=True, overwrite=True)
    server.write_note("People/p0.md", "", confirm_outside_claude=True, overwrite=True)
    assert len(_backups(tool_vault)) == 1


def _at(monkeypatch, when):
    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return when
    monkeypatch.setattr(server, "datetime", Fixed)


def test_cap_counts_the_last_24_hours_not_the_calendar_day(tool_vault, monkeypatch):
    monkeypatch.setenv("TESSERACT_AGENT_OVERWRITES_PER_DAY", "2")
    _human_notes(tool_vault, 4)
    _at(monkeypatch, datetime(2026, 11, 30, 23, 59, 30))
    for i in range(2):
        server.write_note(f"People/p{i}.md", "", confirm_outside_claude=True, overwrite=True)
    _at(monkeypatch, datetime(2026, 12, 1, 0, 0, 30))  # past midnight
    with pytest.raises(VaultError, match="0 left"):
        server.write_note("People/p2.md", "", confirm_outside_claude=True, overwrite=True)
    _at(monkeypatch, datetime(2026, 12, 1, 23, 59, 31))  # 24 hours later
    server.write_note("People/p2.md", "", confirm_outside_claude=True, overwrite=True)


def test_backups_are_private_and_named_in_the_result(tool_vault):
    _human_notes(tool_vault, 1)
    result = server.write_note("People/p0.md", "", confirm_outside_claude=True, overwrite=True)
    root = indexer.state_dir(tool_vault) / server.OVERWRITE_BACKUPS
    (backup,) = _backups(tool_vault)
    assert server._short_path(backup.parent.parent) in result
    if os.name == "posix":
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
        d = backup.parent
        while d != root.parent:
            assert stat.S_IMODE(d.stat().st_mode) == 0o700, d
            d = d.parent


def test_cap_message_writes_home_as_tilde(tool_vault, monkeypatch, tmp_path):
    monkeypatch.setenv("TESSERACT_AGENT_OVERWRITES_PER_DAY", "0")
    monkeypatch.setenv("TESSERACT_STATE_DIR", str(tmp_path / "home" / "state"))
    monkeypatch.setattr(server.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    _human_notes(tool_vault, 1)
    with pytest.raises(VaultError) as err:
        server.write_note("People/p0.md", "", confirm_outside_claude=True, overwrite=True)
    assert "~/state/" in str(err.value) and str(tmp_path) not in str(err.value)
