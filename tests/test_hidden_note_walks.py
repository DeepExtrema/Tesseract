"""Walks over the vault skip what Vault refuses to read: hidden (dot) notes
and symlinks that leave the vault. Each case below used to hand such a path
to Vault and abort the whole sweep with VaultError."""

import os
import stat
import sys

import pytest

from tesseract_mcp import cache, cleanup, consolidate, sheets, tasks
from tesseract_mcp.extractor import Extraction
from tesseract_mcp.graphstore import GraphStore
from tesseract_mcp.locking import LOCK_FILE, caretaker_lock
from tesseract_mcp.organizer import iter_candidates, iter_organized
from tesseract_mcp.vault import Vault

LEGACY_DOT_ENTITY = (
    "---\nentity: organization\naliases: []\n---\n\n# .NET\n\n"
    "A legacy note written before names lost their leading dot.\n\n"
    "## Mentions\n\n## Relations\n"
)


def _symlink_or_skip(link, target):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks need extra privileges on this platform")


def test_organizer_skips_hidden_notes_and_escaping_symlinks(vault_dir, tmp_path_factory):
    sub = vault_dir / "Projects" / "Sub"
    sub.mkdir()
    (sub / "Visible.md").write_text("plain note\n", encoding="utf-8")
    (sub / ".hidden.md").write_text("tool state\n", encoding="utf-8")
    (vault_dir / ".Root stash.md").write_text("tool state\n", encoding="utf-8")
    outside = tmp_path_factory.mktemp("outside") / "secret.md"
    outside.write_text("outside the vault\n", encoding="utf-8")
    _symlink_or_skip(vault_dir / "Projects" / "Linked.md", outside)
    vault = Vault(vault_dir)

    organized = iter_organized(vault)
    candidates = iter_candidates(vault, organized)

    assert "Projects/Sub/Visible.md" in candidates
    for rel in organized + candidates:
        assert not any(part.startswith(".") for part in rel.split("/")), rel
    assert "Projects/Linked.md" not in organized


def test_graph_walks_skip_a_legacy_dot_named_entity_note(vault, tmp_path):
    folder = vault.root / "Claude" / "Graph" / "Organizations"
    folder.mkdir(parents=True)
    (folder / ".NET.md").write_text(LEGACY_DOT_ENTITY, encoding="utf-8")
    store = GraphStore(vault)

    # a new mention of the same name lands on a readable note, not the dot one
    store.apply("Daily.md", Extraction(
        [{"name": ".NET", "type": "organization", "aliases": [], "summary": "Runtime."}], []))

    assert ".NET" not in {e["name"] for e in consolidate.gather_entities(vault)}
    db = tmp_path / "graph.db"
    cache.rebuild(vault, db)
    paths = {e["path"] for e in cache.find_entity(db, "net")}
    assert not any("/." in p for p in paths)
    assert all("/." not in o["path"] for o in cleanup.find_orphans(vault))
    assert cleanup.repair_relations(vault, dry=True) == {"fixed": 0, "removed": 0}


def test_tasks_ignore_checkbox_lines_inside_frontmatter(vault_dir):
    (vault_dir / "Projects" / "Plan.md").write_text(
        "---\nnotes: |\n  - [ ] planted in a field value\n---\n\n- [ ] a real task\n",
        encoding="utf-8")
    got = [t["text"] for t in tasks.list_tasks(Vault(vault_dir), folder="Projects")]
    assert got == ["a real task"]


def test_sheet_rows_skip_dot_named_files(vault_dir):
    folder = vault_dir / "Reading" / "Books"
    folder.mkdir(parents=True)
    (folder / "_schema.md").write_text(
        "---\nsheet: books\nfilename: \"{title}\"\nkey: [title]\ncolumns:\n"
        "  title: {type: string, required: true}\n---\n", encoding="utf-8")
    (folder / "Atlas.md").write_text("---\ntitle: Atlas\n---\n", encoding="utf-8")
    (folder / ".stash.md").write_text("---\ntitle: Hidden\n---\n", encoding="utf-8")
    vault = Vault(vault_dir)
    rows = sheets.iter_rows(vault, sheets.get_schema(vault, "books"))
    assert [rel for rel, _ in rows] == ["Reading/Books/Atlas.md"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_caretaker_lock_file_is_owner_only(tmp_path):
    with caretaker_lock(tmp_path):
        pass
    assert stat.S_IMODE((tmp_path / LOCK_FILE).stat().st_mode) == 0o600
