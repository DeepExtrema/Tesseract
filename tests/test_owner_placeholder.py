from tesseract_mcp import conventions


def test_owner_env_personalizes_new_root_guides(monkeypatch, tmp_path):
    monkeypatch.setenv("TESSERACT_OWNER", "Alex")
    conventions.install(tmp_path)
    agents = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "Alex" in agents
    assert "{OWNER}" not in agents
    assert agents == (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")


def test_existing_root_guides_are_never_overwritten(tmp_path):
    (tmp_path / "AGENTS.md").write_text("Keep my instructions", encoding="utf-8")
    conventions.install(tmp_path, owner="Someone Else")
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == "Keep my instructions"


def test_owner_defaults_to_neutral_wording(monkeypatch, tmp_path):
    monkeypatch.delenv("TESSERACT_OWNER", raising=False)
    conventions.install(tmp_path)
    agents = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "the vault owner" in agents
    assert "{OWNER}" not in agents


def test_constitution_names_the_installing_owner(tmp_path):
    conventions.install(tmp_path, owner="Alex")
    text = (tmp_path / "Claude" / "README.md").read_text(encoding="utf-8")
    assert "belongs to Alex." in text
    assert "{OWNER}" not in text


def test_constitution_owner_defaults_to_neutral_wording(monkeypatch, tmp_path):
    monkeypatch.delenv("TESSERACT_OWNER", raising=False)
    conventions.install(tmp_path)
    text = (tmp_path / "Claude" / "README.md").read_text(encoding="utf-8")
    assert "belongs to the vault owner." in text
    assert "{OWNER}" not in text


def test_organizer_rule_cites_no_personal_grant(tmp_path):
    # the Organizer section describes behaviour; it must not carry a grant
    # attributed to a named person on a date
    conventions.install(tmp_path, owner="Alex")
    text = (tmp_path / "Claude" / "README.md").read_text(encoding="utf-8")
    organizer = text.split("## Organizer", 1)[1]
    assert "granted by" not in organizer.lower()
    assert "Alex decides when one runs" in organizer


def _legacy_vault(tmp_path):
    (tmp_path / "Claude").mkdir()
    (tmp_path / "Claude" / "README.md").write_text(
        "## Organizer\n\n" + conventions.LEGACY_CONSTITUTION_MARK
        + " the author, 2026-07-08): move notes.\n", encoding="utf-8")
    return tmp_path


def test_old_constitution_is_reported_by_install_provision_and_onboard(tmp_path, monkeypatch):
    import subprocess
    import sys
    from pathlib import Path

    from tesseract_mcp import provision, server

    vault = _legacy_vault(tmp_path)
    assert conventions.constitution_warning(vault) == conventions.LEGACY_CONSTITUTION_WARNING
    script = Path(__file__).resolve().parent.parent / "scripts" / "install_conventions.py"
    out = subprocess.run([sys.executable, str(script), str(vault)],
                         capture_output=True, text=True, check=True).stdout
    assert "predates the owner-name fix" in out
    monkeypatch.setattr(provision, "load_plugin_manifest", lambda: [])
    assert provision.provision(vault)["constitution_warning"].startswith("Claude/README.md predates")
    monkeypatch.setenv("TESSERACT_VAULT_PATH", str(vault))
    monkeypatch.setenv("TESSERACT_STATE_DIR", str(tmp_path / "state"))
    server._vault = None
    try:
        assert "predates" in server.onboard()["constitution_warning"]
    finally:
        server._vault = None


def test_current_constitution_carries_no_warning(tmp_path, monkeypatch):
    from tesseract_mcp import server

    conventions.install(tmp_path)
    assert conventions.constitution_warning(tmp_path) is None
    monkeypatch.setenv("TESSERACT_VAULT_PATH", str(tmp_path))
    monkeypatch.setenv("TESSERACT_STATE_DIR", str(tmp_path / ".state"))
    server._vault = None
    try:
        assert "constitution_warning" not in server.onboard()
    finally:
        server._vault = None


def test_seed_files_are_dated_on_install(tmp_path):
    from datetime import date

    conventions.install(tmp_path)
    for rel in ("Claude/README.md", "Claude/Decisions.md"):
        text = (tmp_path / rel).read_text(encoding="utf-8")
        assert f"created: {date.today().isoformat()}\n" in text, rel
        assert "{DATE}" not in text
