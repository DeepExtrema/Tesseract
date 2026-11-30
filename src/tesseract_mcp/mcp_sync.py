"""Curated MCP server bundle: manifest loading ({VAULT}/{STATE} placeholders)
and additive sync into
Claude Code's user-scope config (~/.claude.json).

Additive only: existing mcpServers entries are NEVER modified or removed.
Drift and extras are reported with remediation commands for the human.
Entries marked "optional" in the manifest are listed but registered only
with --with-optional.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import platforms


class MissingVaultError(RuntimeError):
    """A manifest entry needs {VAULT} but no vault path was provided."""


class ManifestSpecError(RuntimeError):
    """A manifest entry is malformed — stdio transport without a command."""


@dataclass(frozen=True)
class ServerSpec:
    name: str
    transport: str
    command: str | None
    url: str | None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    why: str = ""
    optional: bool = False


def load_manifest(path: Path) -> list[ServerSpec]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    specs = []
    for raw in data["servers"]:
        if not raw.get("url") and not raw.get("command"):
            raise ManifestSpecError(
                f"manifest entry {raw.get('name')!r}: stdio transport "
                "requires a command (or provide a url)"
            )
        specs.append(ServerSpec(
            name=raw["name"],
            transport=raw.get("transport", "stdio"),
            command=raw.get("command"),
            url=raw.get("url"),
            args=list(raw.get("args", [])),
            env=dict(raw.get("env", {})),
            why=raw.get("why", ""),
            optional=bool(raw.get("optional", False)),
        ))
    return specs


def _state_dir(vault: str) -> str:
    """The cache directory tesseract would use for this vault.

    Mirrors both rules of indexer.state_dir() on purpose rather than
    importing it: mcp_sync must stay free of the indexer's heavy deps. A
    non-empty TESSERACT_STATE_DIR in the environment running the sync wins;
    otherwise the folder derived from the vault path. Pinning this into the
    server env means the cache no longer follows $HOME, so a sandbox with a
    temporary HOME cannot silently build a second, empty one.
    """
    override = os.environ.get("TESSERACT_STATE_DIR")
    if override:
        return str(Path(override))
    digest = hashlib.sha256(str(Path(vault).resolve()).encode()).hexdigest()[:12]
    return str(Path.home() / ".tesseract-mcp" / digest)


def _sub(text: str, repo_root: Path, vault: str | None) -> str:
    out = text.replace(
        "{TESSERACT_BIN}",
        str(platforms.venv_script(repo_root, "tesseract-mcp")),
    )
    out = out.replace("{REPO}", str(repo_root))
    if "{VAULT}" in out or "{STATE}" in out:
        if vault is None:
            raise MissingVaultError(
                "manifest entry needs {VAULT}/{STATE}: pass --vault or set "
                "TESSERACT_VAULT_PATH"
            )
        out = out.replace("{VAULT}", vault).replace("{STATE}", _state_dir(vault))
    return out


def resolve(spec: ServerSpec, repo_root: Path, vault: str | None) -> ServerSpec:
    return replace(
        spec,
        command=_sub(spec.command, repo_root, vault) if spec.command else None,
        url=_sub(spec.url, repo_root, vault) if spec.url else None,
        args=[_sub(a, repo_root, vault) for a in spec.args],
        env={k: _sub(v, repo_root, vault) for k, v in spec.env.items()},
    )


class ConfigParseError(RuntimeError):
    """~/.claude.json exists but is not valid JSON — abort, zero writes."""


@dataclass
class Classification:
    present: list[str] = field(default_factory=list)
    drifted: list[tuple[str, str]] = field(default_factory=list)
    missing: list[ServerSpec] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)


def read_config(config_path: Path) -> dict[str, dict]:
    p = Path(config_path)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigParseError(f"cannot parse {p}: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise ConfigParseError(f"unexpected structure in {p}: mcpServers must be an object")
    return data.get("mcpServers", {})


def _diff(spec: ServerSpec, entry: dict) -> str | None:
    if spec.url:
        if entry.get("url") != spec.url:
            return f"url: config={entry.get('url')!r} manifest={spec.url!r}"
        return None
    if entry.get("command") != spec.command:
        return f"command: config={entry.get('command')!r} manifest={spec.command!r}"
    if list(entry.get("args", [])) != spec.args:
        return f"args: config={entry.get('args')!r} manifest={spec.args!r}"
    entry_env = entry.get("env", {})
    for k, v in spec.env.items():
        if entry_env.get(k) != v:
            return f"env[{k}]: config={entry_env.get(k)!r} manifest={v!r}"
    return None


def classify(resolved_specs: list[ServerSpec], config_servers: dict[str, dict]) -> Classification:
    result = Classification()
    manifest_names = {s.name for s in resolved_specs}
    for spec in resolved_specs:
        if spec.name not in config_servers:
            result.missing.append(spec)
        else:
            diff = _diff(spec, config_servers[spec.name])
            if diff is None:
                result.present.append(spec.name)
            else:
                result.drifted.append((spec.name, diff))
    result.extras = sorted(set(config_servers) - manifest_names)
    return result


def build_add_command(spec: ServerSpec) -> list[str]:
    cmd = ["claude", "mcp", "add", "--scope", "user"]
    if spec.url:
        return cmd + ["--transport", "http", spec.name, spec.url]
    cmd.append(spec.name)
    for k, v in spec.env.items():
        cmd += ["--env", f"{k}={v}"]
    cmd.append("--")
    cmd.append(spec.command)
    cmd += spec.args
    return cmd


def _format_command(argv: list[str]) -> str:
    """Human-pasteable command text for the operator's shell: PowerShell/cmd
    quoting on Windows, POSIX quoting elsewhere."""
    return platforms.current.quote_command(argv)


def _remediation(name: str, optional: bool = False) -> str:
    rerun = "re-run this sync with --with-optional" if optional else "re-run this sync"
    return (f"  to fix drift manually: claude mcp remove --scope user {name} "
            f"&& {rerun}")


def run_sync(manifest_path: Path, config_path: Path, repo_root: Path,
             vault: str | None, check_only: bool,
             runner=subprocess.run, which=shutil.which,
             include_optional: bool = False) -> int:
    try:
        config_servers = read_config(config_path)
    except ConfigParseError as e:
        print(f"ABORT (nothing changed): {e}")
        return 2
    try:
        manifest = load_manifest(manifest_path)
        # An optional server the user already registered is still checked
        # for drift; one they never added is only listed.
        skipped = [s for s in manifest if s.optional and not include_optional
                   and s.name not in config_servers]
        specs = [resolve(s, repo_root, vault) for s in manifest if s not in skipped]
    except (ManifestSpecError, MissingVaultError) as e:
        print(f"ABORT (nothing changed): {e}")
        return 2

    result = classify(specs, config_servers)
    for name in result.present:
        print(f"present : {name}")
    optional_names = {s.name for s in manifest if s.optional}
    for name, diff in result.drifted:
        print(f"DRIFTED : {name} — {diff}\n{_remediation(name, name in optional_names)}")
    for name in result.extras:
        print(f"extra   : {name} (not in manifest; left alone)")
    for spec in result.missing:
        print(f"MISSING : {spec.name} — {spec.why}")
    for spec in skipped:
        print(f"optional: {spec.name} — {spec.why} "
              "(not registered; add with --with-optional)")

    if check_only:
        return 1 if (result.missing or result.drifted) else 0

    # Windows: subprocess.run without shell=True resolves only .exe, so an
    # npm-shim claude.cmd needs the full path from which().
    claude_exe = which("claude")
    pending = [(spec, build_add_command(spec)) for spec in result.missing]
    if pending and claude_exe is None:
        for _, argv in pending:
            print(f"register: {_format_command(argv)}")
        print("claude CLI not found on PATH. Run the printed command(s) "
              "manually, or install Claude Code. Nothing was registered.")
        return 3

    failures = 0
    for i, (spec, argv) in enumerate(pending):
        print(f"register: {_format_command(argv)}")
        try:
            proc = runner([claude_exe] + argv[1:], check=False)
        except FileNotFoundError:
            # still print the commands we never got to run
            for _, rest in pending[i + 1:]:
                print(f"register: {_format_command(rest)}")
            print("claude CLI not found on PATH. Run the printed command(s) "
                  "manually, or install Claude Code.")
            return 3
        if getattr(proc, "returncode", 1) != 0:
            print(f"  FAILED (exit {proc.returncode}) — continuing with the rest")
            failures += 1
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(
        description="Additively sync the curated MCP server set into Claude Code (user scope).")
    parser.add_argument("--check", action="store_true",
                        help="report only; exit 1 if missing/drifted")
    parser.add_argument("--vault", default=os.environ.get("TESSERACT_VAULT_PATH"),
                        help="vault path for {VAULT}/{STATE} (default: TESSERACT_VAULT_PATH env)")
    parser.add_argument("--manifest", default=str(repo_root / "mcp-servers.json"))
    parser.add_argument("--with-optional", action="store_true",
                        help="also register the manifest's optional servers "
                             "(fetch, arxiv); read their 'why' first")
    parser.add_argument("--config", default=str(Path.home() / ".claude.json"))
    args = parser.parse_args(argv)
    if not Path(args.manifest).is_file():
        # the default assumes a source checkout; installed wheels don't
        # package the manifest, so fail fast with a clear pointer
        parser.error(f"manifest not found at {args.manifest} — pass --manifest "
                     "pointing at your checkout's mcp-servers.json")
    return run_sync(Path(args.manifest), Path(args.config), repo_root,
                    args.vault, check_only=args.check,
                    include_optional=args.with_optional)


if __name__ == "__main__":
    raise SystemExit(main())
