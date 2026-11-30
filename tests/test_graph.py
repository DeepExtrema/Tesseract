from tesseract_mcp import graph


def test_query_notes_by_project(vault):
    vault.write(
        "Claude/Sessions/2026-07-05 Q.md",
        "---\ncreated: 2026-07-05 10:00\nagent: claude\nproject: tesseract\ntags: [infra]\n---\n\nBody.\n",
    )
    got = graph.query_notes(vault, project="tesseract")
    assert [r["path"] for r in got] == ["Claude/Sessions/2026-07-05 Q.md"]
    assert got[0]["frontmatter"]["project"] == "tesseract"


def test_query_notes_by_tags_case_insensitive(vault):
    got = graph.query_notes(vault, tags=["OPS"])
    assert [r["path"] for r in got] == ["Projects/Harbor Ledger.md"]


def test_query_notes_plain_lists_frontmattered_only(vault):
    got = graph.query_notes(vault)
    paths = {r["path"] for r in got}
    assert "Projects/Harbor Ledger.md" in paths
    assert "Daily.md" not in paths  # no frontmatter


def test_query_notes_limit(vault):
    assert len(graph.query_notes(vault, limit=1)) == 1


def test_backlinks_found_case_insensitive(vault):
    vault.write("Claude/Inbox/ref.md", "See [[couchdb]] for details.\n")
    vault.write("Claude/Inbox/ref2.md", "Also [[Claude/Concepts/CouchDB|the db]].\n")
    got = graph.get_backlinks(vault, "Claude/Concepts/CouchDB.md")
    assert set(got) == {"Claude/Inbox/ref.md", "Claude/Inbox/ref2.md"}


def test_backlinks_ranked_source_first_and_limited(vault):
    vault.write("Claude/Graph/Derived.md", "[[Hub]]\n")
    vault.write("Claude/Inbox/Zeta.md", "[[Hub]]\n")
    vault.write("Claude/Inbox/Alpha.md", "[[Hub]]\n")
    vault.write("Claude/Concepts/Hub.md", "hub\n")
    assert graph.get_backlinks(vault, "Claude/Concepts/Hub.md") == [
        "Claude/Inbox/Alpha.md", "Claude/Inbox/Zeta.md", "Claude/Graph/Derived.md",
    ]
    assert graph.get_backlinks(vault, "Claude/Concepts/Hub.md", limit=2) == [
        "Claude/Inbox/Alpha.md", "Claude/Inbox/Zeta.md",
    ]
    assert graph.get_backlinks(vault, "Claude/Concepts/Hub.md", limit=0) == []
    assert graph.get_backlinks(vault, "Claude/Concepts/Hub.md", limit=-1) == []


def test_backlinks_none(vault):
    assert graph.get_backlinks(vault, "Daily.md") == []


def test_backlinks_excludes_self(vault):
    vault.write(
        "Claude/Concepts/SelfRef.md", "I link to [[SelfRef]] myself.\n"
    )
    assert graph.get_backlinks(vault, "Claude/Concepts/SelfRef.md") == []


def test_query_notes_preserves_json_types(vault):
    vault.write(
        "Claude/Concepts/Typed.md",
        "---\ncreated: 2026-07-05\nproject: typed\ntags: [a, b]\ncount: 3\ndone: true\n---\n\nBody.\n",
    )
    got = graph.query_notes(vault, project="typed")
    fm = got[0]["frontmatter"]
    assert fm["tags"] == ["a", "b"]
    assert fm["count"] == 3
    assert fm["done"] is True
    assert isinstance(fm["created"], str) and fm["created"].startswith("2026-07-05")


def test_query_notes_output_is_json_serializable(vault):
    import json

    vault.write(
        "Claude/Concepts/Dated.md",
        "---\ncreated: 2026-07-05\nproject: dated\n---\n\nBody.\n",
    )
    json.dumps(graph.query_notes(vault, project="dated"))  # must not raise


def test_list_recent_orders_newest_first(vault):
    import os
    import time

    vault.write("Claude/Inbox/old.md", "old")
    vault.write("Claude/Inbox/new.md", "new")
    # time.time() can lag filesystem write stamps (coarse Windows tick), so
    # fixture files written just now may carry an mtime above it; keep "new"
    # well clear of them.
    now = time.time()
    os.utime(vault.resolve("Claude/Inbox/old.md"), (now - 1000, now - 1000))
    os.utime(vault.resolve("Claude/Inbox/new.md"), (now + 1000, now + 1000))
    got = graph.list_recent(vault, n=2)
    assert got[0]["path"] == "Claude/Inbox/new.md"
    assert len(got) == 2 and all("modified" in r for r in got)


def test_tools_on_the_note_index_see_a_note_changed_between_calls(vault):
    from tesseract_mcp import tasks

    vault.write("Claude/Inbox/ref.md", "Nothing yet.\n")
    assert graph.get_backlinks(vault, "Claude/Concepts/CouchDB.md") == []
    assert tasks.list_tasks(vault) == []
    vault.write(
        "Claude/Inbox/ref.md", "See [[CouchDB]].\n- [ ] read it\n", overwrite=True
    )
    assert graph.get_backlinks(vault, "Claude/Concepts/CouchDB.md") == ["Claude/Inbox/ref.md"]
    assert tasks.list_tasks(vault) == [
        {"path": "Claude/Inbox/ref.md", "text": "read it", "done": False}
    ]
    vault.resolve("Claude/Inbox/ref.md").unlink()
    assert graph.get_backlinks(vault, "Claude/Concepts/CouchDB.md") == []
    assert [r["path"] for r in graph.list_recent(vault, n=100)].count("Claude/Inbox/ref.md") == 0
