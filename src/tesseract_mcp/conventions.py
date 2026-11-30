"""Install the Claude/ conventions tree into an Obsidian vault.

Moved from scripts/install_conventions.py so provision.py can import it;
the script remains as a thin CLI wrapper.
Idempotent: never overwrites anything that already exists.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
import os

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CONSTITUTION = REPO_ROOT / "vault" / "constitution.md"
ROOT_GUIDE = REPO_ROOT / "vault" / "root-guide.md"

INDEX_SEED = "# Index\n\nMap of agent-written notes. Session entries append below.\n\n"

DECISIONS_SEED = (
    "---\ncreated: {DATE}\nagent: claude\ntags: [decisions]\n---\n\n"
    "# Decisions\n\n"
    "Append-only log. One line per decision:\n"
    "`- YYYY-MM-DD — <decision> ([[session note]])`\n\n"
)

# Wording only constitutions installed before the owner-name change carry:
# their Organizer section quotes a personal grant from the project's author.
LEGACY_CONSTITUTION_MARK = "Standing permission (granted by"
LEGACY_CONSTITUTION_WARNING = (
    "Claude/README.md predates the owner-name fix: its Organizer section still "
    "quotes a standing permission from the person who wrote Tesseract, not "
    "from you. Edit it by hand as described in \"Vaults installed before the "
    "owner name\" in docs/AGENT_INSTALL.md."
)


def constitution_warning(vault_root: Path) -> str | None:
    """A warning when the vault's Claude/README.md is the old constitution."""
    try:
        text = (Path(vault_root) / "Claude" / "README.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return LEGACY_CONSTITUTION_WARNING if LEGACY_CONSTITUTION_MARK in text else None


def install(vault_root: Path, owner: str | None = None) -> list[str]:
    """Create missing pieces of the Claude/ tree. Returns what was created.

    New files name `owner` (else TESSERACT_OWNER, else a neutral phrase);
    existing files are never rewritten."""
    vault_root = Path(vault_root)
    claude = vault_root / "Claude"
    created: list[str] = []
    owner_name = owner if owner is not None else os.environ.get("TESSERACT_OWNER", "")
    owner_name = owner_name.strip().replace("\r", " ").replace("\n", " ")
    owner_name = owner_name or "the vault owner"
    today = date.today().isoformat()

    for folder in (
        claude / "Inbox",
        claude / "Sessions",
        claude / "Concepts",
        claude / "Answers",
        claude / "Digests",
    ):
        if not folder.is_dir():
            folder.mkdir(parents=True)
            created.append(str(folder.relative_to(vault_root)))

    readme = claude / "README.md"
    if not readme.exists():
        readme.write_text(
            CONSTITUTION.read_text(encoding="utf-8")
            .replace("{OWNER}", owner_name).replace("{DATE}", today),
            encoding="utf-8",
        )
        created.append("Claude/README.md")

    index = claude / "Index.md"
    if not index.exists():
        index.write_text(INDEX_SEED, encoding="utf-8")
        created.append("Claude/Index.md")

    decisions = claude / "Decisions.md"
    if not decisions.exists():
        decisions.write_text(DECISIONS_SEED.replace("{DATE}", today), encoding="utf-8")
        created.append("Claude/Decisions.md")

    guide_text = ROOT_GUIDE.read_text(encoding="utf-8").replace("{OWNER}", owner_name)
    for name in ("CLAUDE.md", "AGENTS.md"):
        guide = vault_root / name
        if not guide.exists():
            guide.write_text(guide_text, encoding="utf-8")
            created.append(name)

    return created
