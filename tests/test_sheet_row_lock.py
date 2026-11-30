"""A sheet row update is read, patched and written under the caretaker lock (D-6)."""

import pytest

from tesseract_mcp import indexer, sheets
from tesseract_mcp.locking import LockBusy, caretaker_lock
from tesseract_mcp.vault import Vault

SCHEMA = """---
sheet: books
filename: "{author} - {title}"
key: [author, title]
columns:
  author: {type: string, required: true}
  title: {type: string, required: true}
  status: {type: enum, values: [Wishlist, Reading]}
  notes: {type: string}
---
"""


@pytest.fixture
def books(vault_dir):
    (vault_dir / "Books").mkdir()
    (vault_dir / "Books" / "_schema.md").write_text(SCHEMA, encoding="utf-8")
    v = Vault(vault_dir)
    sheets.upsert(v, "books", {"author": "Example Press", "title": "Atlas", "status": "Wishlist"})
    return v


def test_sheet_update_between_another_writers_read_and_write_is_kept(books, monkeypatch):
    original_read = Vault.read
    fired = []

    def read_then_let_b_write(self, rel):
        text = original_read(self, rel)
        if rel.startswith("Books/") and not fired:
            fired.append(1)
            sheets.upsert(self, "books", {"author": "Example Press", "title": "Atlas",
                                         "status": "Reading"})
        return text

    monkeypatch.setattr(Vault, "read", read_then_let_b_write)
    sheets.upsert(books, "books", {"author": "Example Press", "title": "Atlas",
                                 "notes": "lent to a friend"})
    monkeypatch.setattr(Vault, "read", original_read)

    row = books.read("Books/Example Press - Atlas.md")
    meta = sheets.parse_frontmatter(row)
    assert meta["status"] == "Reading"
    assert meta["notes"] == "lent to a friend"
    assert "Wishlist → Reading" in row


def test_sheet_update_is_refused_while_a_caretaker_holds_the_lock(books, vault_dir, monkeypatch):
    monkeypatch.setattr(sheets, "ROW_LOCK_WAIT_S", 0.1)
    before = books.read("Books/Example Press - Atlas.md")
    with caretaker_lock(indexer.state_dir(vault_dir)):
        with pytest.raises(LockBusy):
            sheets.upsert(books, "books", {"author": "Example Press", "title": "Atlas",
                                         "status": "Reading"})
        # an update that changes nothing needs no lock
        sheets.upsert(books, "books", {"author": "Example Press", "title": "Atlas",
                                     "status": "Wishlist"})
    assert books.read("Books/Example Press - Atlas.md") == before
