import json
from pathlib import Path

import pytest

from tesseract_mcp.mcp_sync import (
    Classification,
    ConfigParseError,
    ManifestSpecError,
    MissingVaultError,
    ServerSpec,
    build_add_command,
    classify,
    load_manifest,
    read_config,
    resolve,
    run_sync,
)


def _write_manifest(tmp_path: Path, servers: list[dict]) -> Path:
    p = tmp_path / "mcp-servers.json"
    p.write_text(json.dumps({"servers": servers}), encoding="utf-8")
    return p


def test_load_manifest_parses_specs(tmp_path):
    p = _write_manifest(tmp_path, [{
        "name": "fetch", "transport": "stdio", "command": "uvx",
        "args": ["mcp-server-fetch@2026.6.4"],
        "env": {"PYTHONIOENCODING": "utf-8"}, "why": "ingest",
    }])
    specs = load_manifest(p)
    assert len(specs) == 1
    assert specs[0].name == "fetch"
    assert specs[0].args == ["mcp-server-fetch@2026.6.4"]
    assert specs[0].env == {"PYTHONIOENCODING": "utf-8"}


def test_load_manifest_rejects_stdio_without_command(tmp_path):
    p = _write_manifest(tmp_path, [{"name": "broken", "transport": "stdio"}])
    with pytest.raises(ManifestSpecError, match="broken"):
        load_manifest(p)


def test_run_sync_aborts_cleanly_on_malformed_manifest(tmp_path, capsys):
    manifest = _write_manifest(tmp_path, [{"name": "broken"}])
    rc = run_sync(manifest, tmp_path / "claude.json", repo_root=tmp_path,
                  vault=None, check_only=True)
    assert rc == 2
    assert "ABORT" in capsys.readouterr().out


def test_resolve_substitutes_repo_and_vault(tmp_path):
    spec = ServerSpec(
        name="tesseract", transport="stdio",
        command="{REPO}\\.venv\\Scripts\\tesseract-mcp.exe", url=None,
        args=[], env={"TESSERACT_VAULT_PATH": "{VAULT}"}, why="",
    )
    out = resolve(spec, repo_root=Path("C:/repo"), vault="C:/Vaults/T")
    assert "{REPO}" not in out.command and "C:/repo" in out.command.replace("\\", "/")
    assert out.env["TESSERACT_VAULT_PATH"] == "C:/Vaults/T"
    # original untouched
    assert "{VAULT}" in spec.env["TESSERACT_VAULT_PATH"]


@pytest.mark.parametrize("override", [False, True])
def test_resolve_pins_the_state_dir_the_indexer_would_use(tmp_path, monkeypatch, override):
    from tesseract_mcp import indexer

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    if override:
        monkeypatch.setenv("TESSERACT_STATE_DIR", str(tmp_path / "custom-state"))
    else:
        monkeypatch.delenv("TESSERACT_STATE_DIR", raising=False)
    vault = tmp_path / "vault"
    vault.mkdir()
    spec = ServerSpec(
        name="tesseract", transport="stdio", command="x", url=None,
        args=[], env={"TESSERACT_STATE_DIR": "{STATE}"}, why="",
    )
    out = resolve(spec, repo_root=tmp_path, vault=str(vault))
    assert out.env["TESSERACT_STATE_DIR"] == str(
        indexer.state_dir(vault, create=False)
    )


def test_resolve_raises_when_state_needed_but_vault_missing():
    spec = ServerSpec(
        name="tesseract", transport="stdio", command="x", url=None,
        args=[], env={"TESSERACT_STATE_DIR": "{STATE}"}, why="",
    )
    with pytest.raises(MissingVaultError):
        resolve(spec, repo_root=Path("C:/repo"), vault=None)


def test_resolve_raises_when_vault_needed_but_missing(tmp_path):
    spec = ServerSpec(
        name="tesseract", transport="stdio", command="x", url=None,
        args=[], env={"TESSERACT_VAULT_PATH": "{VAULT}"}, why="",
    )
    with pytest.raises(MissingVaultError):
        resolve(spec, repo_root=Path("C:/repo"), vault=None)


def test_resolve_no_vault_needed_passes_without_vault():
    spec = ServerSpec(
        name="fetch", transport="stdio", command="uvx", url=None,
        args=["mcp-server-fetch@2026.6.4"], env={}, why="",
    )
    out = resolve(spec, repo_root=Path("C:/repo"), vault=None)
    assert out.args == ["mcp-server-fetch@2026.6.4"]


def _spec(name="fetch", command="uvx", args=None, env=None):
    return ServerSpec(name=name, transport="stdio", command=command, url=None,
                      args=args or ["mcp-server-fetch@2026.6.4"], env=env or {}, why="")


def test_read_config_missing_file_is_empty(tmp_path):
    assert read_config(tmp_path / "nope.json") == {}


def test_read_config_invalid_json_raises(tmp_path):
    p = tmp_path / "claude.json"
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigParseError):
        read_config(p)


def test_read_config_non_object_structure_raises(tmp_path):
    p = tmp_path / "claude.json"
    p.write_text(json.dumps({"mcpServers": []}), encoding="utf-8")
    with pytest.raises(ConfigParseError):
        read_config(p)
    p.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
    with pytest.raises(ConfigParseError):
        read_config(p)


def test_classify_missing_and_present_and_extra(tmp_path):
    config = {
        "fetch": {"type": "stdio", "command": "uvx",
                  "args": ["mcp-server-fetch@2026.6.4"], "env": {}},
        "somethingelse": {"type": "stdio", "command": "x", "args": [], "env": {}},
    }
    result = classify([_spec("fetch"), _spec("arxiv", args=["arxiv-mcp-server@0.4.12"])], config)
    assert result.present == ["fetch"]
    assert [s.name for s in result.missing] == ["arxiv"]
    assert result.extras == ["somethingelse"]
    assert result.drifted == []


def test_classify_drift_on_args():
    config = {"fetch": {"type": "stdio", "command": "uvx",
                        "args": ["mcp-server-fetch@1.0.0"], "env": {}}}
    result = classify([_spec("fetch")], config)
    assert result.present == []
    assert result.drifted[0][0] == "fetch"
    assert "args" in result.drifted[0][1]


def test_classify_extra_config_env_is_not_drift():
    config = {"fetch": {"type": "stdio", "command": "uvx",
                        "args": ["mcp-server-fetch@2026.6.4"],
                        "env": {"PYTHONIOENCODING": "utf-8", "UNRELATED": "1"}}}
    result = classify([_spec("fetch", env={"PYTHONIOENCODING": "utf-8"})], config)
    assert result.present == ["fetch"]


def test_build_add_command_stdio_with_env():
    spec = _spec("fetch", env={"PYTHONIOENCODING": "utf-8"})
    cmd = build_add_command(spec)
    assert cmd == ["claude", "mcp", "add", "--scope", "user", "fetch",
                   "--env", "PYTHONIOENCODING=utf-8", "--",
                   "uvx", "mcp-server-fetch@2026.6.4"]


def test_run_sync_missing_vault_aborts_before_subprocess(tmp_path):
    manifest = _write_manifest(tmp_path, [
        {"name": "tesseract", "transport": "stdio", "command": "x",
         "args": [], "env": {"TESSERACT_VAULT_PATH": "{VAULT}"}, "why": ""},
    ])
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    calls = []

    code = run_sync(manifest, config, tmp_path, None, check_only=False,
                    runner=lambda argv, **kw: calls.append(argv))
    assert code == 2
    assert calls == []


def test_main_errors_clearly_when_manifest_missing(tmp_path):
    from tesseract_mcp import mcp_sync

    with pytest.raises(SystemExit) as exc:
        mcp_sync.main(["--manifest", str(tmp_path / "nope.json")])
    assert exc.value.code == 2


def test_run_sync_registers_only_missing(tmp_path, capsys):
    manifest = _write_manifest(tmp_path, [
        {"name": "fetch", "transport": "stdio", "command": "uvx",
         "args": ["mcp-server-fetch@2026.6.4"], "env": {}, "why": ""},
    ])
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    calls = []

    def fake_runner(argv, **kw):
        calls.append(argv)
        class R: returncode = 0
        return R()

    code = run_sync(manifest, config, tmp_path, None, check_only=False,
                    runner=fake_runner, which=lambda n: n)
    assert code == 0
    assert len(calls) == 1 and calls[0][:3] == ["claude", "mcp", "add"]


def test_run_sync_uses_resolved_claude_path(tmp_path):
    """Windows npm shims (claude.cmd) need the full path from which()."""
    manifest = _write_manifest(tmp_path, [
        {"name": "fetch", "transport": "stdio", "command": "uvx",
         "args": ["mcp-server-fetch@2026.6.4"], "env": {}, "why": ""},
    ])
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    calls = []

    def fake_runner(argv, **kw):
        calls.append(argv)
        class R: returncode = 0
        return R()

    run_sync(manifest, config, tmp_path, None, check_only=False,
             runner=fake_runner, which=lambda n: r"C:\nodejs\claude.cmd")
    assert calls[0][0] == r"C:\nodejs\claude.cmd"
    assert calls[0][1:3] == ["mcp", "add"]


def test_run_sync_never_touches_existing_entries(tmp_path):
    """Additive-only invariant: pre-existing config is byte-identical after sync."""
    manifest = _write_manifest(tmp_path, [
        {"name": "fetch", "transport": "stdio", "command": "uvx",
         "args": ["DIFFERENT@9.9.9"], "env": {}, "why": ""},
    ])
    config = tmp_path / "claude.json"
    original = json.dumps({"mcpServers": {"fetch": {
        "type": "stdio", "command": "uvx",
        "args": ["mcp-server-fetch@2026.6.4"], "env": {}}}})
    config.write_text(original, encoding="utf-8")
    calls = []

    def fake_runner(argv, **kw):
        calls.append(argv)
        class R: returncode = 0
        return R()

    run_sync(manifest, config, tmp_path, None, check_only=False,
             runner=fake_runner, which=lambda n: n)
    assert calls == []                       # drifted -> reported, never re-registered
    assert config.read_text(encoding="utf-8") == original


def test_run_sync_check_mode_exit_codes(tmp_path):
    manifest = _write_manifest(tmp_path, [
        {"name": "fetch", "transport": "stdio", "command": "uvx",
         "args": ["mcp-server-fetch@2026.6.4"], "env": {}, "why": ""},
    ])
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    assert run_sync(manifest, config, tmp_path, None, check_only=True) == 1
    config.write_text(json.dumps({"mcpServers": {"fetch": {
        "type": "stdio", "command": "uvx",
        "args": ["mcp-server-fetch@2026.6.4"], "env": {}}}}), encoding="utf-8")
    assert run_sync(manifest, config, tmp_path, None, check_only=True) == 0


def test_run_sync_unparseable_config_aborts_before_subprocess(tmp_path):
    manifest = _write_manifest(tmp_path, [
        {"name": "fetch", "transport": "stdio", "command": "uvx",
         "args": ["mcp-server-fetch@2026.6.4"], "env": {}, "why": ""},
    ])
    config = tmp_path / "claude.json"
    config.write_text("{broken", encoding="utf-8")
    calls = []

    def fake_runner(argv, **kw):
        calls.append(argv)

    code = run_sync(manifest, config, tmp_path, None, check_only=False, runner=fake_runner)
    assert code == 2 and calls == []


def test_run_sync_claude_missing_prints_commands_exit_3(tmp_path, capsys):
    manifest = _write_manifest(tmp_path, [
        {"name": "fetch", "transport": "stdio", "command": "uvx",
         "args": ["mcp-server-fetch@2026.6.4"], "env": {}, "why": ""},
    ])
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")

    calls = []

    def fake_runner(argv, **kw):
        calls.append(argv)
        raise FileNotFoundError("claude not found")

    code = run_sync(manifest, config, tmp_path, None, check_only=False,
                    runner=fake_runner, which=lambda n: None)
    out = capsys.readouterr().out
    assert code == 3
    assert calls == []                      # which() said absent -> no subprocess attempt
    assert "claude mcp add" in out          # printed for manual use


def test_cli_check_against_fixture(tmp_path, monkeypatch, capsys):
    from tesseract_mcp import mcp_sync
    manifest = _write_manifest(tmp_path, [
        {"name": "fetch", "transport": "stdio", "command": "uvx",
         "args": ["mcp-server-fetch@2026.6.4"], "env": {}, "why": ""},
    ])
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    code = mcp_sync.main(["--check", "--manifest", str(manifest), "--config", str(config)])
    assert code == 1
    assert "MISSING : fetch" in capsys.readouterr().out


def _required_and_optional(tmp_path):
    return _write_manifest(tmp_path, [
        {"name": "core", "transport": "stdio", "command": "core-bin",
         "args": [], "env": {}, "why": "required"},
        {"name": "fetch", "transport": "stdio", "command": "uvx",
         "args": ["mcp-server-fetch@2026.6.4"], "env": {}, "optional": True,
         "why": "opt-in: can send data out"},
    ])


def _recording_runner(calls):
    def runner(argv, **kw):
        calls.append(argv)
        class R: returncode = 0
        return R()
    return runner


def test_check_lists_only_required_servers_as_missing(tmp_path, capsys):
    manifest = _required_and_optional(tmp_path)
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    assert run_sync(manifest, config, tmp_path, None, check_only=True) == 1
    out = capsys.readouterr().out
    assert "MISSING : core" in out
    assert "MISSING : fetch" not in out
    assert "optional: fetch" in out
    config.write_text(json.dumps({"mcpServers": {"core": {
        "type": "stdio", "command": "core-bin", "args": [], "env": {}}}}),
        encoding="utf-8")
    assert run_sync(manifest, config, tmp_path, None, check_only=True) == 0


def test_run_sync_registers_optional_servers_only_with_the_flag(tmp_path):
    manifest = _required_and_optional(tmp_path)
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    calls = []
    run_sync(manifest, config, tmp_path, None, check_only=False,
             runner=_recording_runner(calls), which=lambda n: n)
    assert [c[5] for c in calls] == ["core"]
    calls.clear()
    run_sync(manifest, config, tmp_path, None, check_only=False,
             runner=_recording_runner(calls), which=lambda n: n,
             include_optional=True)
    assert [c[5] for c in calls] == ["core", "fetch"]


def test_registered_optional_server_is_checked_not_extra(tmp_path, capsys):
    manifest = _required_and_optional(tmp_path)
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {"fetch": {
        "type": "stdio", "command": "uvx", "args": ["old@1"], "env": {}}}}),
        encoding="utf-8")
    run_sync(manifest, config, tmp_path, None, check_only=True)
    out = capsys.readouterr().out
    assert "DRIFTED : fetch" in out
    assert "extra   : fetch" not in out
    # following the advice without the flag would drop fetch for good
    assert "remove --scope user fetch && re-run this sync with --with-optional" in out


def test_cli_with_optional_flag_reports_optional_as_missing(tmp_path, capsys):
    from tesseract_mcp import mcp_sync
    manifest = _required_and_optional(tmp_path)
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    mcp_sync.main(["--check", "--with-optional", "--manifest", str(manifest),
                   "--config", str(config)])
    assert "MISSING : fetch" in capsys.readouterr().out


def test_shipped_manifest_makes_network_servers_opt_in_and_frozen():
    manifest = Path(__file__).resolve().parent.parent / "mcp-servers.json"
    specs = {s.name: s for s in load_manifest(manifest)}
    assert not specs["tesseract"].optional
    for name in ("fetch", "arxiv"):
        assert specs[name].optional
        assert "untrusted" in specs[name].why
        assert "--exclude-newer" in specs[name].args
