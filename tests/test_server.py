import asyncio

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from tesseract_mcp import server
from tesseract_mcp.vault import VaultError


@pytest.fixture(autouse=True)
def point_at_fixture_vault(vault_dir, monkeypatch):
    monkeypatch.setenv("TESSERACT_VAULT_PATH", str(vault_dir))
    server._vault = None  # reset cache between tests
    yield
    server._vault = None


@pytest.fixture(autouse=True)
def isolated_graph_state(tmp_path, monkeypatch):
    monkeypatch.setenv("TESSERACT_STATE_DIR", str(tmp_path / "graph-state"))


def test_all_tools_registered():
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == {
        "search_brain", "read_note", "log_session", "capture",
        "upsert_concept", "write_note", "add_task", "list_tasks",
        "query_notes", "get_backlinks", "list_recent",
        "index_brain", "find_entity", "related_notes", "graph_stats",
        "consolidate_graph", "onboard", "context_bundle",
        "organize_vault", "undo_move", "librarian_status",
        "recall_bundle", "sheet_upsert", "sheet_query", "sheet_schema",
    }


def test_readonly_profile_registers_no_write_tools(monkeypatch):
    import importlib

    monkeypatch.setenv("TESSERACT_READONLY", "1")
    try:
        ro = importlib.reload(server)
        tools = {t.name for t in asyncio.run(ro.mcp.list_tools())}
    finally:
        monkeypatch.delenv("TESSERACT_READONLY")
        importlib.reload(server)
    assert tools == {
        "search_brain", "read_note", "list_tasks", "query_notes",
        "get_backlinks", "list_recent", "find_entity", "related_notes",
        "graph_stats", "onboard", "context_bundle", "librarian_status",
        "recall_bundle", "sheet_query", "sheet_schema",
    }


def test_missing_env_var_raises(monkeypatch):
    monkeypatch.delenv("TESSERACT_VAULT_PATH")
    with pytest.raises(VaultError, match="TESSERACT_VAULT_PATH"):
        server.get_vault()


def test_search_brain_returns_dicts():
    hits = server.search_brain("ingestion pipeline")
    assert hits[0] == {
        "path": "Projects/Harbor Ledger.md",
        "excerpt": "Ops incident ingestion pipeline with CouchDB-free architecture.",
    }


def test_search_brain_limit():
    assert len(server.search_brain("e", limit=1)) == 1


def test_search_brain_uses_hybrid_engine(monkeypatch):
    from tesseract_mcp import hybrid as hybrid_mod
    from tesseract_mcp.search import Hit

    called = {}

    def fake_hybrid_search(vault, state_root, embedder, query, tags=None,
                           folder=None, limit=20, prefer_source=True):
        called["query"] = query
        called["limit"] = limit
        called["prefer_source"] = prefer_source
        return [Hit("Fake.md", "fake excerpt")]

    monkeypatch.setattr(hybrid_mod, "hybrid_search", fake_hybrid_search)
    result = server.search_brain("anything", limit=5)
    assert called["query"] == "anything"
    assert called["limit"] == 5
    assert called["prefer_source"] is True
    assert result == [{"path": "Fake.md", "excerpt": "fake excerpt"}]

    assert server.search_brain("anything", prefer_source=False)
    assert called["prefer_source"] is False


def test_read_note():
    assert "Remember to check" in server.read_note("Daily.md")


def test_log_session_roundtrip():
    rel = server.log_session(
        "Test session", "Did things.", project="tesseract", tags=["test"]
    )
    assert rel.startswith("Claude/Sessions/")
    assert "Did things." in server.read_note(rel)


def test_capture_roundtrip():
    rel = server.capture("a quick thought")
    assert "a quick thought" in server.read_note(rel)


def test_upsert_concept_roundtrip():
    rel = server.upsert_concept("Testing", "Notes about testing.")
    assert "Notes about testing." in server.read_note(rel)


def test_write_note_quarantine_enforced():
    with pytest.raises(VaultError, match="outside Claude/"):
        server.write_note("Projects/Injected.md", "nope")


def test_write_note_with_confirmation():
    server.write_note("Projects/Asked For.md", "yes", confirm_outside_claude=True)
    assert server.read_note("Projects/Asked For.md") == "yes"


def test_quarantine_error_reaches_mcp_client_verbatim():
    # In the installed mcp 1.28, FastMCP.call_tool does not return an error
    # result — it raises mcp.server.fastmcp.exceptions.ToolError, wrapping
    # the original exception message as "Error executing tool {name}: {msg}".
    # We assert the quarantine message survives verbatim inside that wrapper.
    with pytest.raises(ToolError, match="outside Claude/"):
        asyncio.run(
            server.mcp.call_tool(
                "write_note", {"path": "Projects/x.md", "content": "no"}
            )
        )


def test_add_and_list_tasks_roundtrip():
    server.add_task("torture the tests", due="2026-07-09")
    got = server.list_tasks()
    assert any(t["text"].startswith("torture the tests") for t in got)


def test_query_notes_roundtrip():
    assert any(
        r["path"] == "Projects/Harbor Ledger.md"
        for r in server.query_notes(tags=["ops"])
    )


def test_backlinks_and_recent_roundtrip():
    server.capture("see [[CouchDB]] note")
    assert any("Inbox" in p for p in server.get_backlinks("Claude/Concepts/CouchDB.md"))
    assert server.list_recent(n=3)


def test_index_and_graph_tools_roundtrip(monkeypatch):
    from tesseract_mcp.extractor import Extraction

    class FakeExtractor:
        def extract(self, path, content):
            if "Harbor" in path:
                return Extraction(
                    [{"name": "Acme Corp", "type": "organization", "aliases": [], "summary": "Co."}],
                    [],
                )
            return Extraction()

    monkeypatch.setattr(server, "_make_extractor", lambda: FakeExtractor())
    counts = server.index_brain()
    assert counts["processed"] > 0 and counts["entities_created"] == 1

    found = server.find_entity("acme")
    assert found and found[0]["type"] == "organization"

    related = server.related_notes("Projects/Harbor Ledger.md")
    assert isinstance(related, list)

    s = server.graph_stats()
    assert s["entities"]["organization"] == 1


def test_graph_tools_without_cache_raise_helpful_error():
    with pytest.raises(VaultError, match="index_brain"):
        server.find_entity("anything")


def test_consolidate_graph_dry_run(monkeypatch):
    class FakeBackend:
        def complete_json(self, prompt):
            return {"merges": []}

    monkeypatch.setattr(server, "_make_consolidator", lambda: FakeBackend())
    result = server.consolidate_graph()
    assert result["applied"] is False and result["proposed"] == []


def test_server_instructions_orient_clients():
    text = server.mcp.instructions or ""
    assert "Claude/" in text
    assert "search_brain" in text
    assert "quarantine" in text.lower() or "outside Claude/" in text


def test_onboard_returns_orientation(vault_dir):
    (vault_dir / "Claude" / "README.md").write_text(
        "# The Claude/ Constitution\n\nRules here.\n", encoding="utf-8"
    )
    (vault_dir / "CLAUDE.md").write_text(
        "# Vault Guide\n\nRouting rules.\n", encoding="utf-8"
    )
    got = server.onboard()
    assert "Constitution" in got["constitution"]
    assert "Routing rules" in got["vault_guide"]
    assert any("search_brain" in t for t in got["tools"])
    assert got["graph"] == "not built yet — call index_brain"


def test_onboard_tolerates_missing_guides():
    got = server.onboard()  # fixture vault has neither guide file
    assert "not installed" in got["constitution"]
    assert "not installed" in got["vault_guide"]


def test_context_bundle_composes_search_and_graph(monkeypatch):
    from tesseract_mcp.extractor import Extraction

    class FakeExtractor:
        def extract(self, path, content):
            if "Harbor" in path:
                return Extraction(
                    [{"name": "Acme Corp", "type": "organization", "aliases": [], "summary": "Co."}],
                    [],
                )
            return Extraction()

    monkeypatch.setattr(server, "_make_extractor", lambda: FakeExtractor())
    server.index_brain()

    bundle = server.context_bundle("ingestion pipeline")
    assert bundle["hits"]
    assert bundle["hits"][0]["path"] == "Projects/Harbor Ledger.md"
    assert any(e["name"] == "Acme Corp" for e in bundle["entities"])
    assert isinstance(bundle["related_notes"], list)


@pytest.fixture
def shared_entity_graph(monkeypatch):
    """Every note mentions Acme Corp, so every note is related to every other."""
    from tesseract_mcp.extractor import Extraction

    class FakeExtractor:
        def extract(self, path, content):
            return Extraction(
                [{"name": "Acme Corp", "type": "organization", "aliases": [], "summary": "Co."}],
                [],
            )

    monkeypatch.setattr(server, "_make_extractor", lambda: FakeExtractor())
    server.index_brain()


def test_context_bundle_hit_never_in_its_own_related_notes(shared_entity_graph):
    bundle = server.context_bundle("ingestion pipeline")
    hit_paths = {h["path"] for h in bundle["hits"]}
    assert hit_paths
    assert bundle["related_notes"]
    assert not hit_paths & {r["path"] for r in bundle["related_notes"]}


def test_context_bundle_related_limit_caps_related_notes(shared_entity_graph):
    assert len(server.context_bundle("ingestion pipeline", limit=1)["related_notes"]) > 1
    one = server.context_bundle("ingestion pipeline", limit=1, related_limit=1)
    assert len(one["related_notes"]) == 1
    zero = server.context_bundle("ingestion pipeline", limit=1, related_limit=0)
    assert zero["related_notes"] == []


def test_context_bundle_rejects_negative_related_limit():
    with pytest.raises(VaultError, match="related_limit must be >= 0"):
        server.context_bundle("ingestion pipeline", related_limit=-1)


def test_context_bundle_rejects_hops_below_one():
    with pytest.raises(VaultError, match="hops must be >= 1"):
        server.context_bundle("ingestion pipeline", hops=0)


def test_context_bundle_fills_related_limit_past_other_hits(
    shared_entity_graph, monkeypatch
):
    from tesseract_mcp import cache, hybrid as hybrid_mod, indexer
    from tesseract_mcp.search import Hit

    for name in ("a", "b", "c"):
        server.write_note(f"Claude/Inbox/{name}.md", f"note {name}\n")
    server.index_brain()
    vault = server.get_vault()
    ranked = [r["path"] for r in cache.related_notes(
        indexer.db_path(vault.root), vault, "Daily.md", hops=1, limit=100)]
    assert len(ranked) >= 5
    # every note ties, so ranking is by path: each hit heads the other's list
    first, second = ranked[:2]
    monkeypatch.setattr(
        hybrid_mod, "hybrid_search",
        lambda *args, **kwargs: [Hit(first, ""), Hit(second, "")])
    bundle = server.context_bundle("anything", related_limit=3)
    assert len(bundle["related_notes"]) == 3


def test_write_note_outside_claude_refused_while_caretaker_lock_held(vault_dir):
    from tesseract_mcp import indexer
    from tesseract_mcp.locking import LockBusy, caretaker_lock

    with caretaker_lock(indexer.state_dir(vault_dir)):
        with pytest.raises(LockBusy):
            server.write_note("Human Note.md", "hi\n", confirm_outside_claude=True)
        assert not (vault_dir / "Human Note.md").exists()
        with pytest.raises(VaultError, match="outside Claude/"):
            server.write_note("Human Note.md", "hi\n")
        server.write_note("Claude/Inbox/free.md", "hi\n")
        assert (vault_dir / "Claude/Inbox/free.md").is_file()
    server.write_note("Human Note.md", "hi\n", confirm_outside_claude=True)
    assert (vault_dir / "Human Note.md").is_file()


@pytest.fixture
def many_entities(monkeypatch):
    """Harbor Ledger mentions 35 entities of its own and one it shares with
    Daily; "Zeta Shared" sorts last by path."""
    from tesseract_mcp.extractor import Extraction

    shared = {"name": "Zeta Shared", "type": "topic", "aliases": ["ZS"], "summary": "Both."}
    own = [
        {"name": f"Entity {i:02}", "type": "topic", "aliases": [], "summary": f"Own {i}."}
        for i in range(35)
    ]
    relation = {"from": "Zeta Shared", "from_type": "topic", "rel": "includes",
                "to": "Entity 00", "to_type": "topic", "evidence": ""}

    class FakeExtractor:
        def extract(self, path, content):
            if "Harbor" in path:
                return Extraction(own + [shared], [relation])
            if path == "Daily.md":
                return Extraction([shared], [])
            return Extraction()

    monkeypatch.setattr(server, "_make_extractor", lambda: FakeExtractor())
    server.index_brain()


def test_context_bundle_entities_are_short_capped_and_most_shared_first(many_entities):
    bundle = server.context_bundle("pipeline")
    assert {"Projects/Harbor Ledger.md", "Daily.md"} <= {h["path"] for h in bundle["hits"]}
    entities = bundle["entities"]
    assert len(entities) == server.BUNDLE_ENTITIES == 30
    assert entities[0] == {
        "name": "Zeta Shared", "type": "topic",
        "path": "Claude/Graph/Topics/Zeta Shared.md",
        "summary": "Both.", "mention_count": 2,
    }
    # entities one hit mentions follow in path order
    assert [e["name"] for e in entities[1:]] == [f"Entity {i:02}" for i in range(29)]


def test_context_bundle_detail_returns_every_entity_in_full(many_entities):
    brief = server.context_bundle("pipeline")
    full = server.context_bundle("pipeline", detail=True)
    assert full["hits"] == brief["hits"]
    assert full["related_notes"] == brief["related_notes"]
    names = [e["name"] for e in full["entities"]]
    assert names == [f"Entity {i:02}" for i in range(35)] + ["Zeta Shared"]
    assert full["entities"][-1]["aliases"] == ["ZS"]
    assert full["entities"][-1]["relations"] == [{"rel": "includes", "to": "Entity 00"}]


def test_context_bundle_without_graph_still_returns_hits():
    bundle = server.context_bundle("ingestion pipeline")
    assert bundle["hits"]
    assert bundle["entities"] == []
    assert bundle["related_notes"] == []


def test_organize_vault_dry_run_default(vault_dir):
    (vault_dir / "02 - Astronomy").mkdir()
    (vault_dir / "02 - Astronomy" / "Orbits.md").write_text("space orbits\n", encoding="utf-8")
    (vault_dir / "Loose.md").write_text("space loose note\n", encoding="utf-8")

    class FakeEmbedder:
        def embed_batch(self, texts):
            return [[1.0, 0.0] if "space" in t.lower() else [0.0, 1.0] for t in texts]

    import tesseract_mcp.server as srv
    srv._embedder = FakeEmbedder()
    try:
        report = server.organize_vault()
        assert (vault_dir / "Loose.md").is_file()  # dry-run: nothing moved
        assert any(m["from"] == "Loose.md" for m in report["moved"])
    finally:
        srv._embedder = None


def test_undo_move_tool_raises_cleanly_when_nothing_to_undo():
    with pytest.raises(VaultError, match="No undoable move"):
        server.undo_move("02 - Astronomy/Nope.md")


def test_librarian_status_before_first_sweep():
    result = server.librarian_status()
    assert result["status"] == "no sweep yet"
    assert result["state_scope"] == "selected_machine_state"
    assert result["vault_history"]["status"] == "missing"
    assert result["health"] == {"stale_proposals": 0}
    assert "stale_proposals" not in result


def test_librarian_status_after_sweep(vault_dir):
    from tesseract_mcp import librarian
    from tesseract_mcp.vault import Vault

    state = librarian.load_state(Vault(vault_dir))
    state["last_sweep"] = "2026-07-09 12:00:00"
    librarian.save_state(Vault(vault_dir), state)
    assert server.librarian_status()["last_sweep"] == "2026-07-09 12:00:00"


def test_recall_bundle_digest_via_server():
    bundle = server.recall_bundle("digest")
    assert bundle["mode"] == "digest"
    assert bundle["recent_notes"]["status"] == "ok"


def test_recall_bundle_resume_requires_project():
    with pytest.raises(VaultError, match="requires project"):
        server.recall_bundle("resume")


def test_recall_bundle_rejects_unknown_mode():
    with pytest.raises(VaultError, match="digest"):
        server.recall_bundle("weekly")


def test_warm_start_constructs_embedder(monkeypatch):
    class FakeEmbedder:
        pass

    monkeypatch.setattr(server, "SentenceTransformerEmbedder", FakeEmbedder)
    monkeypatch.setattr(server, "_embedder", None)
    server._warm_start()
    assert isinstance(server._embedder, FakeEmbedder)


def test_main_warm_starts_before_run(monkeypatch):
    order = []
    monkeypatch.setattr(server, "_warm_start", lambda: order.append("warm"))
    monkeypatch.setattr(server.mcp, "run", lambda: order.append("run"))
    server.main()
    assert order == ["warm", "run"]


def test_sheet_tools_smoke(vault_dir, monkeypatch):
    folder = vault_dir / "Records"
    folder.mkdir()
    (folder / "_schema.md").write_text(
        "---\nsheet: things\nfilename: \"{name}\"\nkey: [name]\n"
        "columns:\n  name: {type: string, required: true}\n"
        "  when: {type: date}\n"
        "  status: {type: enum, required: true, values: [New]}\n"
        "---\nFile one note per thing.\n",
        encoding="utf-8")
    out = server.sheet_upsert(
        "things", {"name": "First", "status": "New"}, agent="cowork"
    )
    assert out["result"] == "created"
    rows = server.sheet_query("things", {"when": {"missing": True}})
    assert rows[0]["name"] == "First"
    assert "things" in server.sheet_schema()
    text = server.read_note(out["path"])
    assert "(agent: cowork)" in text
    assert "## Log" in text


def test_sheet_upsert_tool_schema_has_agent_param():
    tools = asyncio.run(server.mcp.list_tools())
    upsert_tool = next(t for t in tools if t.name == "sheet_upsert")
    assert "agent" in upsert_tool.inputSchema["properties"]


@pytest.mark.parametrize("call", [
    lambda: server.organize_vault(apply=True),
    lambda: server.consolidate_graph(apply=True),
    lambda: server.index_brain(force=True),
])
def test_no_tool_apply_refuses_caretaker_actions(call, monkeypatch):
    monkeypatch.setenv("TESSERACT_NO_TOOL_APPLY", "1")
    with pytest.raises(VaultError, match="TESSERACT_NO_TOOL_APPLY"):
        call()


def test_no_tool_apply_keeps_dry_runs(monkeypatch):
    monkeypatch.setenv("TESSERACT_NO_TOOL_APPLY", "1")

    class FakeBackend:
        def complete_json(self, prompt):
            return {"merges": []}

    monkeypatch.setattr(server, "_make_consolidator", lambda: FakeBackend())
    assert server.consolidate_graph()["applied"] is False


def test_origin_passes_through_tools():
    from tesseract_mcp.search import parse_frontmatter

    o = "t3-thread://v2/env/thread:abc"
    rel = server.log_session("Orig", "b", project="p", origin=o)
    assert parse_frontmatter(server.read_note(rel))["origin"] == o
    rel = server.upsert_concept("OrigConcept", "b", origin=o)
    assert parse_frontmatter(server.read_note(rel))["origin"] == o
