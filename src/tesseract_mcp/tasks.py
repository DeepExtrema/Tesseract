"""Task operations compatible with the Obsidian Tasks plugin format."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime

from . import corpus
from .frontmatter import body_text
from .vault import NoteExists, Vault

TASKS_FILE = "Claude/Tasks.md"
TASKS_SEED = (
    "---\nagent: claude\ntags: [tasks]\n---\n\n# Tasks\n\n"
    "## Live view (all open tasks, vault-wide)\n\n"
    "```tasks\nnot done\ngroup by filename\n```\n\n"
    "## Open\n\n"
)
_TASK_LINE = re.compile(r"^\s*[-*] \[(?P<state>[ xX])\] (?P<text>.+)$")
# Checkbox lines inside a server-managed block (the organizer's proposals)
# are that block's own state, not tasks.
_MANAGED_BLOCK = re.compile(r"^<!-- tesseract:[a-z-]+:(start|end) -->$")


def add_task(vault: Vault, content: str, due: str | None = None) -> str:
    """Append a Tasks-plugin-format checkbox to Claude/Tasks.md."""
    if not vault.resolve(TASKS_FILE).exists():
        try:
            vault.write(TASKS_FILE, TASKS_SEED)
        except NoteExists:
            pass  # another agent seeded it first; the seed is published whole
    line = f"- [ ] {' '.join(content.split())}"
    if due:
        datetime.strptime(due, "%Y-%m-%d")  # validate; raises ValueError if bad
        line += f" \U0001F4C5 {due}"
    vault.append(TASKS_FILE, line + "\n")
    return TASKS_FILE


def list_tasks(
    vault: Vault, include_done: bool = False, folder: str | None = None
) -> list[dict]:
    """Scan the vault for checkbox tasks. Returns path, text, done per task."""
    notes = corpus.refresh(vault).under(corpus.folder_parts(vault, folder))
    return tasks_in(notes, include_done)


def tasks_in(notes: Sequence[corpus.Note], include_done: bool = False) -> list[dict]:
    """The checkbox tasks of the given index notes, in their order."""
    found: list[dict] = []
    for note in notes:
        if not note.checkbox:  # no checkbox, so no line _TASK_LINE matches
            continue
        text, rel = note.text, note.rel
        managed = False
        # a "- [ ]" line inside the YAML frontmatter is a field value, not a task
        for line in body_text(text).splitlines():
            marker = _MANAGED_BLOCK.match(line)
            if marker:
                managed = marker.group(1) == "start"
                continue
            m = _TASK_LINE.match(line)
            if managed or not m:
                continue
            done = m.group("state") in "xX"
            if done and not include_done:
                continue
            found.append(
                {"path": rel, "text": m.group("text").strip(), "done": done}
            )
    return found
