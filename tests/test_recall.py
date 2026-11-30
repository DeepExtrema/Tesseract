"""Tests for the recall bundle module (digest + resume raw material)."""

import os
from datetime import datetime

import pytest

from tesseract_mcp import recall
from tesseract_mcp.vault import VaultError


def test_digest_sections_present(vault):
    bundle = recall.digest_bundle(vault)
    assert bundle["mode"] == "digest"
    assert set(bundle) == {
        "mode", "generated", "since", "librarian", "recent_notes",
        "inbox_captures", "tasks", "proposals", "new_entities",
    }
    for name in ("librarian", "recent_notes", "inbox_captures",
                 "tasks", "proposals", "new_entities"):
        assert bundle[name]["status"] == "ok"


def test_digest_includes_fresh_notes(vault, vault_dir):
    (vault_dir / "Claude" / "Inbox" / "2026-07-10.md").write_text(
        "- 09:00 a fresh thought\n", encoding="utf-8"
    )
    bundle = recall.digest_bundle(vault)
    paths = [n["path"] for n in bundle["inbox_captures"]["notes"]]
    assert "Claude/Inbox/2026-07-10.md" in paths


def test_digest_since_filters_old_notes(vault, vault_dir):
    old = vault_dir / "Claude" / "Inbox" / "2020-01-01.md"
    old.write_text("- 09:00 ancient thought\n", encoding="utf-8")
    stamp = datetime(2020, 1, 2).timestamp()
    os.utime(old, (stamp, stamp))
    bundle = recall.digest_bundle(vault, since="2026-01-01")
    assert bundle["since"] == "2026-01-01"
    paths = [n["path"] for n in bundle["inbox_captures"]["notes"]]
    assert "Claude/Inbox/2020-01-01.md" not in paths


def test_digest_rejects_bad_since(vault):
    with pytest.raises(VaultError, match="YYYY-MM-DD"):
        recall.digest_bundle(vault, since="last tuesday")


def test_digest_tasks_split_open_and_recently_done(vault, vault_dir):
    (vault_dir / "Claude" / "Tasks.md").write_text(
        "# Tasks\n\n- [ ] open item\n- [x] finished item\n", encoding="utf-8"
    )
    bundle = recall.digest_bundle(vault)
    tasks = bundle["tasks"]
    assert [t["text"] for t in tasks["open"]] == ["open item"]
    # Tasks.md was just written, so it counts as changed since the cutoff
    assert [t["text"] for t in tasks["done_recently"]] == ["finished item"]


def test_digest_section_degrades_without_killing_bundle(vault, monkeypatch):
    def boom(v):
        raise RuntimeError("state file exploded")

    monkeypatch.setattr(recall.librarian_mod, "status", boom)
    bundle = recall.digest_bundle(vault)
    assert bundle["librarian"]["status"] == "error"
    assert "RuntimeError" in bundle["librarian"]["error"]
    assert bundle["recent_notes"]["status"] == "ok"


def test_digest_proposals_default_zero_without_sweep(vault):
    bundle = recall.digest_bundle(vault)
    assert bundle["proposals"]["pending"] == 0
    assert bundle["proposals"]["detail_note"] == "Claude/Organizer.md"


def test_digest_proposals_reads_last_sweep_health(vault):
    # a real post-sweep state file (written to the isolated TESSERACT_STATE_DIR)
    state = recall.librarian_mod.load_state(vault)
    state["health"] = {"pending_proposals": 3}
    recall.librarian_mod.save_state(vault, state)
    bundle = recall.digest_bundle(vault)
    assert bundle["proposals"]["pending"] == 3


def _write_session(vault_dir, name, project, created, body):
    (vault_dir / "Claude" / "Sessions" / name).write_text(
        f"---\ncreated: {created}\nagent: claude\n"
        f"project: {project}\ntags: []\n---\n\n{body}\n",
        encoding="utf-8",
    )


def test_resume_matches_project_substring_newest_first(vault, vault_dir):
    _write_session(vault_dir, "2026-07-01 Graph work.md",
                   "tesseract-mcp", "2026-07-01 10:00", "Built the graph.")
    _write_session(vault_dir, "2026-07-09 Evals.md",
                   "tesseract-mcp", "2026-07-09 10:00", "Shipped evals.")
    _write_session(vault_dir, "2026-07-05 Other.md",
                   "harbor", "2026-07-05 10:00", "Unrelated work.")
    bundle = recall.resume_bundle(vault, "tesseract")
    assert bundle["mode"] == "resume"
    assert bundle["project"] == "tesseract"
    notes = bundle["sessions"]["notes"]
    assert [n["path"] for n in notes] == [
        "Claude/Sessions/2026-07-09 Evals.md",
        "Claude/Sessions/2026-07-01 Graph work.md",
    ]
    assert "Shipped evals." in notes[0]["excerpt"]
    assert "---" not in notes[0]["excerpt"]  # frontmatter stripped


def test_resume_respects_limit(vault, vault_dir):
    for day in range(1, 5):
        _write_session(vault_dir, f"2026-07-0{day} S{day}.md",
                       "tesseract", f"2026-07-0{day} 10:00", f"Work {day}.")
    bundle = recall.resume_bundle(vault, "tesseract", limit=2)
    assert len(bundle["sessions"]["notes"]) == 2


def test_resume_decisions_and_tasks_filter_by_project(vault, vault_dir):
    (vault_dir / "Claude" / "Decisions.md").write_text(
        "# Decisions\n\n"
        "- 2026-07-08 — hybrid search ships in tesseract ([[x]])\n"
        "- 2026-07-09 — harbor retired\n",
        encoding="utf-8",
    )
    (vault_dir / "Claude" / "Tasks.md").write_text(
        "# Tasks\n\n- [ ] tune tesseract eval gate\n"
        "- [ ] water plants\n- [x] tesseract done thing\n",
        encoding="utf-8",
    )
    bundle = recall.resume_bundle(vault, "Tesseract")  # case-insensitive
    assert bundle["decisions"]["lines"] == [
        "- 2026-07-08 — hybrid search ships in tesseract ([[x]])"
    ]
    assert [t["text"] for t in bundle["tasks"]["tasks"]] == [
        "tune tesseract eval gate"
    ]


def test_resume_decisions_missing_file_is_empty_not_error(vault):
    bundle = recall.resume_bundle(vault, "tesseract")
    assert bundle["decisions"]["status"] == "ok"
    assert bundle["decisions"]["lines"] == []


def test_resume_entities_without_graph_cache(vault):
    bundle = recall.resume_bundle(vault, "tesseract")
    assert bundle["entities"]["status"] == "ok"
    assert bundle["entities"]["entities"] == []


def test_resume_entities_with_populated_graph_cache(vault, vault_dir):
    from tesseract_mcp import cache, indexer

    graph_dir = vault_dir / "Claude" / "Graph" / "Projects"
    graph_dir.mkdir(parents=True)
    (graph_dir / "Tesseract.md").write_text(
        "---\nentity: project\naliases: [tesseract-mcp]\n---\n\n"
        "# Tesseract\n\nThe mind database project.\n",
        encoding="utf-8",
    )
    cache.rebuild(vault, indexer.db_path(vault.root))
    bundle = recall.resume_bundle(vault, "tesseract")
    assert bundle["entities"]["status"] == "ok"
    assert bundle["entities"]["entities"] == [{
        "name": "Tesseract",
        "type": "project",
        "path": "Claude/Graph/Projects/Tesseract.md",
        "summary": "The mind database project.",
    }]


def test_context_block_names_latest_session(vault):
    from tesseract_mcp import notes

    notes.log_session(vault, "Fixed the flux capacitor", "Did things.",
                      "tesseract-mcp", [])
    block = recall.context_block(vault, "tesseract-mcp")
    assert "flux capacitor" in block
    assert len(block) <= 2000


def test_context_block_budget_truncates(vault):
    from tesseract_mcp import notes

    notes.log_session(vault, "Session", "x" * 5000, "p", [])
    assert len(recall.context_block(vault, "p", budget=500)) <= 500


def test_context_cli_survives_missing_vault(tmp_path):
    import subprocess
    import sys

    r = subprocess.run(
        [sys.executable, "-m", "tesseract_mcp.recall",
         "--vault", str(tmp_path / "nope"), "--context"],
        capture_output=True, text=True, env={**os.environ,
                                             "PYTHONPATH": "src"},
    )
    assert r.returncode == 0 and r.stdout.strip() == ""


def _exact_fixture(vault_dir):
    _write_session(vault_dir, "2026-11-29 demo.md", "demo", "2026-11-29 10:00",
                   "Demo work.")
    (vault_dir / "Claude" / "Tasks.md").write_text(
        "# Tasks\n\n- [ ] demo: push the release\n- [ ] I'm checking a.m. slots\n",
        encoding="utf-8")
    (vault_dir / "Claude" / "Decisions.md").write_text(
        "# Decisions\n\n- 2026-11-29 — [[demo]] ships weekly\n", encoding="utf-8")


def test_exact_context_does_not_match_a_folder_name_inside_another_project(vault, vault_dir):
    _exact_fixture(vault_dir)
    assert recall.context_block(vault, "m", exact=True) == ""
    assert recall.context_block(vault, "dem", exact=True) == ""
    assert "Demo work." in recall.context_block(vault, "m")  # skills keep substring


def test_exact_context_matches_the_whole_project_name(vault, vault_dir):
    _exact_fixture(vault_dir)
    block = recall.context_block(vault, "Demo", exact=True)
    assert "Session: 2026-11-29 demo — Demo work." in block
    assert "Open task: demo: push the release" in block
    assert "- 2026-11-29 — [[demo]] ships weekly" in block
    assert "a.m." not in block


def test_context_cli_exact_flag(vault, vault_dir):
    import subprocess
    import sys

    _exact_fixture(vault_dir)
    args = [sys.executable, "-m", "tesseract_mcp.recall", "--vault", str(vault_dir),
            "--context", "--exact", "--project"]
    env = {**os.environ, "PYTHONPATH": "src"}
    m = subprocess.run(args + ["m"], capture_output=True, text=True, env=env)
    demo = subprocess.run(args + ["demo"], capture_output=True, text=True, env=env)
    assert m.returncode == 0 and m.stdout == ""
    assert "Demo work." in demo.stdout


@pytest.mark.parametrize("folder, task, decision", [
    ("m", "buy 5 m of cable for the garage", "- 2026-11-01 — decided m is fine"),
    ("app", "fix the app login for clientX", "- 2026-11-01 — the app ships"),
    ("src", "tesseract: review the src folder", "- 2026-11-01 — tesseract: src stays"),
])
def test_exact_context_needs_the_lines_own_project_label(vault, vault_dir, folder, task,
                                                         decision):
    (vault_dir / "Claude" / "Tasks.md").write_text(
        f"# Tasks\n\n- [ ] {task}\n- [ ] {folder}: labelled task\n", encoding="utf-8")
    (vault_dir / "Claude" / "Decisions.md").write_text(
        f"# Decisions\n\n{decision}\n- 2026-11-02 — {folder}: labelled decision\n",
        encoding="utf-8")
    block = recall.context_block(vault, folder, exact=True)
    assert block.splitlines() == [f"Open task: {folder}: labelled task",
                                  f"- 2026-11-02 — {folder}: labelled decision"]
