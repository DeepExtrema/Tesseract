"""Symlinked notes whose target is outside the vault reach no walk (D-5)."""

import pytest

from tesseract_mcp import corpus, indexer, tasks
from tesseract_mcp.search import iter_candidate_notes, iter_note_files


def test_symlinked_note_outside_the_vault_reaches_no_walk(vault, vault_dir, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "canary.md").write_text("- [ ] OUTSIDE-CANARY task\n", encoding="utf-8")
    try:
        (vault_dir / "Projects" / "linked.md").symlink_to(outside / "canary.md")
        (vault_dir / "Projects" / "inside.md").symlink_to(vault_dir / "Daily.md")
        (vault_dir / "Projects" / "hidden.md").symlink_to(vault_dir / ".obsidian" / "app.json")
    except OSError:
        pytest.skip("symlinks unavailable")

    walked = {rel for _, rel in iter_note_files(vault)}
    indexed = {n.rel for n in corpus.refresh(vault).ordered}
    candidates = {rel for rel, _ in iter_candidate_notes(vault)}
    for found in (walked, indexed, candidates):
        assert "Projects/linked.md" not in found
        assert "Projects/hidden.md" not in found
        assert "Projects/inside.md" in found
    assert not any("OUTSIDE" in t["text"] for t in tasks.list_tasks(vault))
    assert "Projects/linked.md" not in indexer.scan_notes(vault)


def test_sheet_row_linked_in_from_outside_is_not_a_row(vault, vault_dir, tmp_path_factory):
    from tesseract_mcp import sheets

    from test_sheets import BOOKS_SCHEMA

    folder = vault_dir / "Reading" / "Books"
    folder.mkdir(parents=True)
    (folder / "_schema.md").write_text(BOOKS_SCHEMA, encoding="utf-8")
    row = "---\nauthor: {a}\ntitle: T\nstatus: Reading\n---\n"
    (folder / "In - T.md").write_text(row.format(a="In"), encoding="utf-8")
    outside = tmp_path_factory.mktemp("outside")
    (outside / "row.md").write_text(row.format(a="OUTSIDE-CANARY"), encoding="utf-8")
    try:
        (folder / "Out - T.md").symlink_to(outside / "row.md")
        (folder / "Alias - T.md").symlink_to(folder / "In - T.md")
    except OSError:
        pytest.skip("symlinks unavailable")
    authors = sorted(r["author"] for r in sheets.query(vault, "books"))
    assert authors == ["In", "In"]  # the in-vault alias stays a row
