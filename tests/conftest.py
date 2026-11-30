import pytest

from tesseract_mcp import corpus, embeddings, sc_adapter
from tesseract_mcp.vault import Vault


@pytest.fixture(autouse=True)
def _fresh_process_memory():
    """The note index and vector memos are process-wide; every test starts
    with none, as if the server had just started."""
    for module in (corpus, sc_adapter, embeddings):
        module.reset()
    yield
    for module in (corpus, sc_adapter, embeddings):
        module.reset()


@pytest.fixture(autouse=True)
def _isolated_machine_state(tmp_path_factory, monkeypatch):
    """No test may ever touch the real ~/.tesseract-mcp (manifest + graph.db).

    test_consolidate.py once lacked per-file isolation and silently clobbered
    the live graph cache with fixture data; this global guard makes that
    class of bug impossible.
    """
    monkeypatch.setenv(
        "TESSERACT_STATE_DIR", str(tmp_path_factory.mktemp("tesseract-state"))
    )


@pytest.fixture
def vault_dir(tmp_path):
    """A miniature Obsidian vault with human notes and a Claude/ subtree."""
    (tmp_path / ".obsidian").mkdir()
    (tmp_path / ".obsidian" / "app.json").write_text("{}", encoding="utf-8")

    (tmp_path / "Projects").mkdir()
    (tmp_path / "Projects" / "Harbor Ledger.md").write_text(
        "---\ntags: [project, ops]\n---\n\n# Harbor Ledger\n\n"
        "Ops incident ingestion pipeline with CouchDB-free architecture.\n",
        encoding="utf-8",
    )
    (tmp_path / "Daily.md").write_text(
        "# Daily\n\nRemember to check the pipeline.\n", encoding="utf-8"
    )

    claude = tmp_path / "Claude"
    (claude / "Sessions").mkdir(parents=True)
    (claude / "Inbox").mkdir()
    (claude / "Concepts").mkdir()
    (claude / "Index.md").write_text("# Index\n\n", encoding="utf-8")
    (claude / "Concepts" / "CouchDB.md").write_text(
        "---\ntags: [concept]\n---\n\n# CouchDB\n\nDocument database used for LiveSync.\n",
        encoding="utf-8",
    )
    return tmp_path


@pytest.fixture
def vault(vault_dir):
    return Vault(vault_dir)
