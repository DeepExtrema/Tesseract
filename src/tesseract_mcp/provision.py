"""Provision a fresh Obsidian vault as a Tesseract mind database.

Downloads the curated community-plugin set (pinned in
vault-template/plugins.json) from each plugin's GitHub release, enables
them, applies opinionated settings where the vault has none, and installs
the Claude/ conventions tree. Operator CLI only — deliberately NOT an MCP
tool.

Every pin carries a SHA-256 lock for each release asset it ships. A plugin
whose downloaded bytes do not match its lock is never written or enabled;
the rest of the set still installs.

All network access goes through an injectable fetch(url) -> bytes | None
callable (the same injection pattern CliExtractor uses for subprocess.run),
so tests never touch the network.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .conventions import constitution_warning, install as install_conventions

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TEMPLATE_DIR = REPO_ROOT / "vault-template"


class ProvisionError(Exception):
    """Raised when provisioning cannot proceed for a plugin or the vault."""


REQUIRED_ASSETS = ("manifest.json", "main.js")
OPTIONAL_ASSETS = ("styles.css",)
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


@dataclass
class PluginSpec:
    id: str
    repo: str
    version: str
    sha256: dict[str, str]


def _validate_lock(entry: dict) -> dict[str, str]:
    lock = entry.get("sha256")
    if not isinstance(lock, dict):
        raise ProvisionError(f"plugins.json entry missing 'sha256' lock: {entry}")
    for name in REQUIRED_ASSETS:
        if name not in lock:
            raise ProvisionError(f"{entry['id']}: sha256 lock missing '{name}'")
    for name, digest in lock.items():
        if name not in REQUIRED_ASSETS + OPTIONAL_ASSETS:
            raise ProvisionError(f"{entry['id']}: sha256 lock names unknown asset '{name}'")
        if not isinstance(digest, str) or not _SHA256_HEX.fullmatch(digest):
            raise ProvisionError(
                f"{entry['id']}: sha256 for '{name}' is not 64 lowercase hex chars"
            )
    return lock


def load_plugin_manifest(path: Path | None = None) -> list[PluginSpec]:
    p = path or TEMPLATE_DIR / "plugins.json"
    entries = json.loads(p.read_text(encoding="utf-8"))
    specs: list[PluginSpec] = []
    for entry in entries:
        for field in ("id", "repo", "version"):
            if not entry.get(field):
                raise ProvisionError(f"plugins.json entry missing '{field}': {entry}")
        specs.append(
            PluginSpec(entry["id"], entry["repo"], entry["version"], _validate_lock(entry))
        )
    return specs


RELEASE_URL = "https://github.com/{repo}/releases/download/{version}/{filename}"
USER_AGENT = "tesseract-mcp-provisioner"


def http_fetch(url: str) -> bytes | None:
    """GET a release asset. Returns None on 404 (asset simply not present);
    raises ProvisionError on any other network failure."""
    req = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(req, timeout=30) as resp:
            return resp.read()
    except HTTPError as e:
        if e.code == 404:
            return None
        raise ProvisionError(f"download failed {url}: HTTP {e.code}") from e
    except URLError as e:
        raise ProvisionError(f"download failed {url}: {e.reason}") from e


def _asset_url(spec: PluginSpec, filename: str) -> str:
    return RELEASE_URL.format(repo=spec.repo, version=spec.version, filename=filename)


def installed_version(vault_root: Path, plugin_id: str) -> str | None:
    mf = Path(vault_root) / ".obsidian" / "plugins" / plugin_id / "manifest.json"
    if not mf.is_file():
        return None
    try:
        return json.loads(mf.read_text(encoding="utf-8")).get("version")
    except (json.JSONDecodeError, OSError):
        return None


def _fetch_verified(spec: PluginSpec, filename: str, fetch) -> bytes:
    data = fetch(_asset_url(spec, filename))
    if data is None:
        raise ProvisionError(f"{spec.id}: no {filename} in release {spec.version} of {spec.repo}")
    actual = hashlib.sha256(data).hexdigest()
    if actual != spec.sha256[filename]:
        raise ProvisionError(
            f"{spec.id}: {filename} sha256 {actual} does not match lock "
            f"{spec.sha256[filename]} — refusing"
        )
    return data


def _matches_lock(vault_root: Path, spec: PluginSpec) -> bool:
    """True when every locked asset is on disk with the locked digest."""
    dest = Path(vault_root) / ".obsidian" / "plugins" / spec.id
    for name, digest in spec.sha256.items():
        f = dest / name
        if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() != digest:
            return False
    return True


def _twin_folders(vault_root: Path, plugin_id: str) -> list[str]:
    """Other plugin folders whose manifest declares `plugin_id`. Obsidian keys
    plugins by manifest id, so any of them could be the one it loads."""
    plugins = Path(vault_root) / ".obsidian" / "plugins"
    own = plugins / plugin_id
    twins = []
    for mf in sorted(plugins.glob("*/manifest.json")) if plugins.is_dir() else ():
        folder = mf.parent
        if folder.name == plugin_id or (own.exists() and folder.samefile(own)):
            continue
        try:
            declared = json.loads(mf.read_text(encoding="utf-8")).get("id")
        except (json.JSONDecodeError, OSError, AttributeError):
            continue
        if declared == plugin_id:
            twins.append(folder.name)
    return twins


def install_plugin(vault_root: Path, spec: PluginSpec, fetch=http_fetch) -> str:
    """Download, verify against the sha256 lock, then write. Nothing touches
    the vault until every locked asset has downloaded and matched. A folder
    that already claims the pinned version is trusted only if its files hash
    to the lock; otherwise it is replaced ("replaced": files the lock does not
    cover are deleted, except the plugin's data.json) or, if the verified
    download fails, reported as an error and left unenabled. Another folder
    that declares the same plugin id is an error: Obsidian could load it."""
    vault_root = Path(vault_root)
    twins = _twin_folders(vault_root, spec.id)
    if twins:
        raise ProvisionError(
            f"{spec.id}: plugin folder(s) {', '.join(twins)} also declare id "
            f"'{spec.id}', and Obsidian may load either. Remove them, then re-run."
        )
    at_pin = installed_version(vault_root, spec.id) == spec.version
    if at_pin and _matches_lock(vault_root, spec):
        return "ok"
    assets = {name: _fetch_verified(spec, name, fetch) for name in spec.sha256}
    manifest = json.loads(assets["manifest.json"])
    if manifest.get("id") != spec.id:
        raise ProvisionError(
            f"{spec.id}: release manifest declares id '{manifest.get('id')}' — refusing"
        )

    dest = vault_root / ".obsidian" / "plugins" / spec.id
    dest.mkdir(parents=True, exist_ok=True)
    if at_pin:
        for extra in dest.iterdir():
            if extra.name in assets or extra.name == "data.json":
                continue
            if extra.is_dir() and not extra.is_symlink():
                shutil.rmtree(extra)
            else:
                extra.unlink()
    for name, data in assets.items():
        (dest / name).write_bytes(data)
    return "replaced" if at_pin else "installed"


def enable_plugins(vault_root: Path, ids: list[str]) -> list[str]:
    """Merge ids into community-plugins.json. Never removes existing entries."""
    cfg = Path(vault_root) / ".obsidian" / "community-plugins.json"
    existing: list[str] = []
    if cfg.is_file():
        existing = json.loads(cfg.read_text(encoding="utf-8"))
    added = [i for i in ids if i not in existing]
    if added:
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps(existing + added, indent=2), encoding="utf-8")
    return added


def apply_overlays(vault_root: Path) -> list[str]:
    """Copy settings templates into the vault — only where nothing exists yet."""
    vault_root = Path(vault_root)
    applied: list[str] = []
    settings_dir = TEMPLATE_DIR / "settings"
    if not settings_dir.is_dir():
        return applied
    for src in sorted(settings_dir.glob("*/data.json")):
        plugin_id = src.parent.name
        dest = vault_root / ".obsidian" / "plugins" / plugin_id / "data.json"
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        applied.append(f"{plugin_id}/data.json")
    smart_env_src = settings_dir / "smart-env" / "smart_env.json"
    if smart_env_src.is_file():
        dest = vault_root / ".smart-env" / "smart_env.json"
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(smart_env_src.read_text(encoding="utf-8"), encoding="utf-8")
            applied.append(".smart-env/smart_env.json")
    return applied


NEXT_STEPS = """
Provisioning done. Remaining human steps:
 1. Open the vault in Obsidian once and turn OFF Restricted Mode
    (Settings -> Community plugins) so the installed plugins load.
 2. Complete LiveSync setup via its Setup-URI flow — server URI and the
    E2E passphrase live in your password manager, never in this repo.
 3. Register the vault with the MCP server (see README) and run the
    index_brain tool to build the semantic graph.
"""


def provision(vault_root: str | Path, fetch=http_fetch) -> dict:
    vault_root = Path(vault_root)
    if not vault_root.is_dir():
        raise ProvisionError(f"Vault root does not exist: {vault_root}")
    specs = load_plugin_manifest()
    (vault_root / ".obsidian").mkdir(exist_ok=True)
    had_settings = {s.id for s in specs if _plugin_data(vault_root, s.id).is_file()}

    plugins: dict[str, str] = {}
    errors: dict[str, str] = {}
    for spec in specs:
        try:
            plugins[spec.id] = install_plugin(vault_root, spec, fetch)
        except ProvisionError as e:
            errors[spec.id] = str(e)

    enabled = enable_plugins(
        vault_root, [s.id for s in specs if s.id not in errors]
    )
    overlays = apply_overlays(vault_root)
    conventions = install_conventions(vault_root)
    report = {
        "plugins": plugins,
        "errors": errors,
        "enabled": enabled,
        "overlays": overlays,
        "conventions": conventions,
    }
    # settings that came with the vault, not from this repo, in plugins now
    # turned on for the first time: worth a look (sync server, JS toggles)
    existing = [f"{i}/data.json" for i in enabled if i in had_settings]
    if existing:
        report["existing_settings"] = existing
    warning = constitution_warning(vault_root)
    if warning:
        report["constitution_warning"] = warning
    return report


def _plugin_data(vault_root: Path, plugin_id: str) -> Path:
    return Path(vault_root) / ".obsidian" / "plugins" / plugin_id / "data.json"


def _enabled_ids(vault_root: Path) -> list[str]:
    cfg = Path(vault_root) / ".obsidian" / "community-plugins.json"
    try:
        return json.loads(cfg.read_text(encoding="utf-8")) if cfg.is_file() else []
    except (json.JSONDecodeError, OSError):
        return []


def check(vault_root: str | Path) -> dict:
    vault_root = Path(vault_root)
    report: dict[str, dict] = {}
    enabled = _enabled_ids(vault_root)
    for spec in load_plugin_manifest():
        installed = installed_version(vault_root, spec.id)
        twins = _twin_folders(vault_root, spec.id)
        if twins:
            status = "tampered"
        elif installed == spec.version:
            status = "ok" if _matches_lock(vault_root, spec) else "tampered"
        elif installed is None:
            status = "missing"
        else:
            status = "drift"
        report[spec.id] = {
            "pinned": spec.version, "installed": installed, "status": status
        }
        if twins:
            report[spec.id]["also_declared_by"] = twins
        if spec.id not in enabled and _plugin_data(vault_root, spec.id).is_file():
            report[spec.id]["existing_settings"] = f"{spec.id}/data.json"
    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Provision an Obsidian vault as a Tesseract mind database."
    )
    parser.add_argument("vault", help="Path to the vault root")
    parser.add_argument(
        "--check", action="store_true",
        help="Report pinned vs installed plugin versions and plugin files that "
             "differ from the sha256 lock, without changing anything",
    )
    args = parser.parse_args()
    warning = constitution_warning(Path(args.vault))
    if args.check:
        print(json.dumps(check(args.vault), indent=2))
        if warning:
            print(f"\nWARNING: {warning}")
        return
    report = provision(args.vault)
    print(json.dumps(report, indent=2))
    if report["errors"]:
        print("\nWARNING: some plugins failed — re-run after checking pins/network.")
    if warning:
        print(f"\nWARNING: {warning}")
    print(NEXT_STEPS)


if __name__ == "__main__":
    main()
