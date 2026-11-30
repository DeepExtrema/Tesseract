"""Read-only bundle composition for the recall harness (digest/resume).

Deterministic packaging of what the /digest and /resume skills render —
no LLM calls, no writes. Each section degrades independently: a failure
becomes {"status": "error", ...} instead of killing the bundle.
"""

from __future__ import annotations

import argparse
import functools
import re
import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from . import corpus
from . import librarian as librarian_mod
from . import organizer as organizer_mod
from . import tasks as tasks_mod
from .cache import find_entity
from .indexer import db_path
from .organizer import ORGANIZER_NOTE
from .search import body_text
from .vault import Vault, VaultError

DIGEST_DEFAULT_DAYS = 7
TS_FMT = "%Y-%m-%d %H:%M"
DECISIONS_NOTE = "Claude/Decisions.md"


def _section(fn) -> dict:
    """Run one bundle section; failures degrade to a status payload."""
    try:
        out = fn()
        out["status"] = "ok"
        return out
    except Exception as e:  # noqa: BLE001 — a section must not kill the bundle
        return {"status": "error", "error": f"{type(e).__name__}: {e}"}


def _notes_since(notes: Sequence[corpus.Note], cutoff: datetime) -> list[dict]:
    out = []
    for note in notes:
        mtime = datetime.fromtimestamp(note.mtime)
        if mtime >= cutoff:
            out.append({"path": note.rel, "modified": mtime.strftime(TS_FMT)})
    out.sort(key=lambda n: n["modified"], reverse=True)
    return out


def _snapshot(vault: Vault) -> Callable[[], corpus.Snapshot]:
    """One index refresh shared by a bundle's sections, taken by the first
    section that needs it, so a failed refresh fails only that section."""
    return functools.cache(lambda: corpus.refresh(vault))


def digest_bundle(
    vault: Vault, since: str | None = None, now: datetime | None = None
) -> dict:
    now = now or datetime.now()
    if since:
        try:
            cutoff = datetime.strptime(since, "%Y-%m-%d")
        except ValueError as e:
            raise VaultError(f"since must be YYYY-MM-DD: {since!r}") from e
    else:
        cutoff = now - timedelta(days=DIGEST_DEFAULT_DAYS)
    snapshot = _snapshot(vault)

    def _since(folder: str | None = None) -> list[dict]:
        return _notes_since(snapshot().under(corpus.folder_parts(vault, folder)), cutoff)

    def _tasks() -> dict:
        all_tasks = tasks_mod.tasks_in(snapshot().ordered, include_done=True)
        changed = {n["path"] for n in _since()}
        return {
            "open": [t for t in all_tasks if not t["done"]],
            "done_recently": [
                t for t in all_tasks if t["done"] and t["path"] in changed
            ],
        }

    def _proposals() -> dict:
        state = librarian_mod.status(vault)
        pending = (state.get("health") or {}).get("pending_proposals", 0)
        stale = organizer_mod.stale_proposals(vault, now.date())
        return {"pending": pending, "stale": len(stale), "stale_items": stale,
                "detail_note": ORGANIZER_NOTE}

    return {
        "mode": "digest",
        "generated": now.strftime(TS_FMT),
        "since": cutoff.strftime("%Y-%m-%d"),
        "librarian": _section(lambda: {"report": librarian_mod.status(vault)}),
        "recent_notes": _section(lambda: {"notes": _since()}),
        "inbox_captures": _section(lambda: {"notes": _since("Claude/Inbox")}),
        "tasks": _section(_tasks),
        "proposals": _section(_proposals),
        "new_entities": _section(lambda: {"notes": _since("Claude/Graph")}),
    }


def _body_excerpt(text: str, limit: int = 400) -> str:
    """First `limit` chars of the note body, frontmatter stripped."""
    return " ".join(body_text(text).split())[:limit]


# A line's own project label: after an optional "- " and "YYYY-MM-DD — ",
# either "name:" or "[[name]]" at the start ("- [ ] demo: ship it",
# "- 2026-11-29 — [[demo]] ships weekly").
_PROJECT_LABEL = re.compile(
    r"^(?:- )?(?:\d{4}-\d{2}-\d{2}\s*[—–-]\s*)?(?:\[\[([^\]|]+)(?:\|[^\]]*)?\]\]|([^:\[\]\n]+):\s)")


def _text_matcher(project: str, exact: bool) -> Callable[[str], bool]:
    """Whether a line of text is about `project`. Default: the name appears
    anywhere (case-folded substring), as the recall skills want. exact: the
    line's own project label equals the name, as the session hook wants; a
    line without a label, or that only mentions the name, is left out."""
    q = project.casefold()
    if not exact:
        return lambda text: q in text.casefold()

    def labelled(text: str) -> bool:
        m = _PROJECT_LABEL.match(text.strip())
        return bool(m) and (m.group(1) or m.group(2)).strip().casefold() == q
    return labelled


def _session_notes(
    notes: Sequence[corpus.Note], project: str, limit: int, exact: bool = False
) -> list[dict]:
    q = project.casefold()
    sessions = []
    for note in notes:
        text, meta, rel = note.text, note.meta, note.rel
        if exact:
            # the session's own project field, equal after case-folding
            if str(meta.get("project") or "").strip().casefold() != q:
                continue
        elif q not in f"{meta.get('project', '')} {note.parts[-1][:-3]}".casefold():
            continue
        created = str(meta.get("created") or "")
        if not created:
            created = datetime.fromtimestamp(note.mtime).strftime(TS_FMT)
        sessions.append(
            {"path": rel, "created": created, "excerpt": _body_excerpt(text)}
        )
    sessions.sort(key=lambda s: s["created"], reverse=True)
    return sessions[:limit]


def resume_bundle(
    vault: Vault, project: str, limit: int = 10, exact: bool = False
) -> dict:
    matches = _text_matcher(project, exact)
    snapshot = _snapshot(vault)

    def _decisions() -> dict:
        target = vault.resolve(DECISIONS_NOTE)
        if not target.is_file():
            return {"lines": []}
        lines = [
            ln for ln in target.read_text(encoding="utf-8").splitlines()
            if ln.startswith("- ") and matches(ln)
        ]
        return {"lines": lines}

    def _open_tasks() -> dict:
        tasks = tasks_mod.tasks_in(snapshot().ordered)
        return {"tasks": [t for t in tasks if matches(t["text"])]}

    def _entities() -> dict:
        db = db_path(vault.root)
        if not db.exists():
            return {"entities": [], "note": "graph cache not built"}
        found = find_entity(db, project)
        return {
            "entities": [
                {"name": e["name"], "type": e["type"],
                 "path": e["path"], "summary": e["summary"]}
                for e in found
            ]
        }

    return {
        "mode": "resume",
        "project": project,
        "sessions": _section(
            lambda: {"notes": _session_notes(
                snapshot().under(corpus.folder_parts(vault, "Claude/Sessions")),
                project, limit, exact,
            )}
        ),
        "decisions": _section(_decisions),
        "tasks": _section(_open_tasks),
        "entities": _section(_entities),
    }


def context_block(
    vault: Vault, project: str | None, budget: int = 2000, exact: bool = False
) -> str:
    """Hook-friendly context snippet: latest sessions, open tasks, decisions.
    exact: match the project by whole name, not substring (resume_bundle)."""
    if not project:
        return ""
    bundle = resume_bundle(vault, project, limit=10, exact=exact)
    parts: list[str] = []
    sessions = bundle.get("sessions") or {}
    if sessions.get("status") == "ok":
        for note in sessions.get("notes", [])[:3]:
            title = note["path"].rsplit("/", 1)[-1].removesuffix(".md")
            parts.append(f"Session: {title} — {note.get('excerpt', '')[:300]}")
    tasks_sec = bundle.get("tasks") or {}
    if tasks_sec.get("status") == "ok":
        for task in tasks_sec.get("tasks", [])[:5]:
            parts.append(f"Open task: {task['text']}")
    decisions = bundle.get("decisions") or {}
    if decisions.get("status") == "ok":
        parts.extend(decisions.get("lines", [])[:3])
    text = "\n".join(parts)
    if len(text) <= budget:
        return text
    cut = text[:budget]
    boundary = cut.rfind("\n")
    return cut[:boundary] if boundary > 0 else cut


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        parser = argparse.ArgumentParser(
            description="Recall harness helpers for hooks and skills.")
        parser.add_argument("--vault", required=True)
        parser.add_argument("--context", action="store_true")
        parser.add_argument("--project")
        parser.add_argument("--budget", type=int, default=2000)
        parser.add_argument("--exact", action="store_true",
                            help="match the project by whole name, not substring")
        args = parser.parse_args()
        if args.context:
            block = context_block(Vault(args.vault), args.project,
                                  budget=args.budget, exact=args.exact)
            print(block, end="")
    except Exception:
        return


if __name__ == "__main__":
    main()
