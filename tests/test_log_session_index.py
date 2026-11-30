"""log_session writes one Claude/Index.md line per session (D-7)."""

from tesseract_mcp import notes, tasks


def test_log_session_writes_one_index_line_and_plants_no_task(vault, vault_dir):
    notes.log_session(vault, "T\n## Fake heading", "c",
                      project="p\n- [ ] INJECTED TASK line", tags=[])
    index = (vault_dir / "Claude" / "Index.md").read_text(encoding="utf-8")
    added = index.removeprefix("# Index\n\n")
    assert added.count("\n") == 1 and added.startswith("- [[")
    assert not any("INJECTED" in t["text"] for t in tasks.list_tasks(vault))
