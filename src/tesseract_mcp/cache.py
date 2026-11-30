"""Derived SQLite cache over the Claude/Graph markdown (rebuildable anytime)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path

from . import corpus
from .graphstore import (
    GRAPH_ROOT,
    MENTION_LINE,
    MENTIONS_HEADER,
    RELATION_LINE,
    RELATIONS_HEADER,
    section,
)
from .search import as_str_list, iter_note_files, parse_frontmatter
from .vault import Vault

SCHEMA = """
CREATE TABLE entities (path TEXT, name TEXT, type TEXT, summary TEXT, aliases TEXT);
CREATE TABLE edges (src_path TEXT, rel TEXT, dst_path TEXT);
CREATE TABLE mentions (entity_path TEXT, note_path TEXT, evidence TEXT);
"""

# Every lookup the read tools make is by one of these columns. A cache built
# before they existed gets them the first time a read tool opens it.
INDEXES = """
CREATE INDEX IF NOT EXISTS entities_path ON entities(path);
CREATE INDEX IF NOT EXISTS edges_src ON edges(src_path);
CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst_path);
CREATE INDEX IF NOT EXISTS mentions_entity ON mentions(entity_path);
CREATE INDEX IF NOT EXISTS mentions_note ON mentions(note_path);
"""
INDEX_NAMES = frozenset(re.findall(r"EXISTS (\w+) ON", INDEXES))


def rebuild(vault: Vault, db_path: Path) -> None:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    # the cache holds entity summaries, evidence quotes and note paths: create
    # it owner-only (0600 on POSIX); os.replace keeps the mode
    os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT, 0o600))
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    graph_dir = vault.resolve(GRAPH_ROOT)
    if graph_dir.is_dir():
        for p, _rel in iter_note_files(vault, GRAPH_ROOT):
            text = p.read_text(encoding="utf-8", errors="ignore")
            meta = parse_frontmatter(text)
            if meta.get("merged_into") or meta.get("retired"):
                continue
            etype = str(meta.get("entity") or "topic")
            name = p.stem
            m = re.search(r"^# (.+)$", text, re.MULTILINE)
            if m:
                name = m.group(1).strip()
            aliases = as_str_list(meta.get("aliases"))
            summary = ""
            after = text.split("\n# ", 1)[-1]
            for line in after.splitlines()[1:]:
                if line.strip() and not line.startswith("#"):
                    summary = line.strip()
                    break
            rel_path = "/".join(p.relative_to(vault.root).parts)
            entity_path = rel_path[:-3] if rel_path.endswith(".md") else rel_path
            con.execute(
                "INSERT INTO entities VALUES (?,?,?,?,?)",
                (entity_path, name, etype, summary, json.dumps(aliases)),
            )
            for line in section(text, MENTIONS_HEADER).splitlines():
                mm = MENTION_LINE.match(line.strip())
                if mm:
                    con.execute(
                        "INSERT INTO mentions VALUES (?,?,?)",
                        (entity_path, mm.group(1).strip(), mm.group(2) or ""),
                    )
            for line in section(text, RELATIONS_HEADER).splitlines():
                rm = RELATION_LINE.match(line.strip())
                if rm:
                    con.execute(
                        "INSERT INTO edges VALUES (?,?,?)",
                        (entity_path, rm.group(1), rm.group(2).strip()),
                    )
    con.executescript(INDEXES)
    con.commit()
    con.close()
    os.replace(tmp, db_path)


def _connect(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    if not INDEX_NAMES <= have:
        try:
            con.executescript(INDEXES)
        except sqlite3.OperationalError:
            pass  # a read-only cache answers the same, only slower
    return con


def note_entity_paths(db_path: Path, note_path: str) -> list[str]:
    """Entity paths (no .md) that a note currently mentions, per the cache."""
    lookup = note_path[:-3] if note_path.endswith(".md") else note_path
    con = _connect(db_path)
    rows = con.execute(
        "SELECT DISTINCT entity_path FROM mentions WHERE note_path = ?", (lookup,)
    ).fetchall()
    con.close()
    return sorted(r["entity_path"] for r in rows)


# db path -> (file stamp, entity path -> name). The map is the largest read a
# graph tool makes, and context_bundle makes it once per hit, so it is kept
# while the file's stamp holds; rebuild() replaces the file, which changes it.
# A file modified within corpus.RACY_NS is read every time, as notes are.
_name_maps: dict[str, tuple[tuple[int, int, int, int], dict[str, str]]] = {}


def _path_name_map(db_path: Path) -> dict[str, str]:
    """Entity path -> name for every entity in the cache. Call it before
    opening the connection the answer is read with: a stamp taken first can
    only be older than the data, which costs a re-read, never a stale map."""
    read_ns = time.time_ns()
    st = os.stat(db_path)
    stamp = corpus.file_stamp(st)
    cached = _name_maps.get(str(db_path))
    if cached is not None and cached[0] == stamp:
        return cached[1]
    con = _connect(db_path)
    try:
        names = {r["path"]: r["name"] for r in con.execute("SELECT path, name FROM entities")}
    finally:
        con.close()
    if not corpus.is_racy(st, read_ns):
        _name_maps[str(db_path)] = (stamp, names)
    return names


def _name(names_by_path: dict[str, str], path: str) -> str:
    """An entity's name, or its file name when the cache has no such entity."""
    return names_by_path[path] if path in names_by_path else Path(path).stem


def _entity_dict(
    con: sqlite3.Connection, row, names_by_path: dict[str, str], detail: bool = True
) -> dict:
    count = con.execute(
        "SELECT COUNT(*) FROM mentions WHERE entity_path = ?", (row["path"],)
    ).fetchone()[0]
    brief = {"name": row["name"], "type": row["type"], "path": row["path"] + ".md",
             "summary": row["summary"]}
    if not detail:
        return {**brief, "mention_count": count}
    relations = [
        {"rel": e["rel"], "to": _name(names_by_path, e["dst_path"])}
        for e in con.execute(
            "SELECT rel, dst_path FROM edges WHERE src_path = ?", (row["path"],)
        )
    ]
    return {**brief, "aliases": json.loads(row["aliases"]),
            "relations": relations, "mention_count": count}


def find_entity(
    db_path: Path, query: str, type: str | None = None, limit: int = 20
) -> list[dict]:
    """Entities whose name or alias contains `query` (case-insensitive).

    Ranked by match tier (exact name/alias, then prefix, then substring), then
    most mentions, then name, then path so the order is stable. Truncated to
    `limit` after ranking.
    """
    names_by_path = _path_name_map(db_path)
    con = _connect(db_path)
    q = query.casefold()
    mention_counts = {
        r[0]: r[1]
        for r in con.execute(
            "SELECT entity_path, COUNT(*) FROM mentions GROUP BY entity_path"
        )
    }
    ranked = []
    for row in con.execute("SELECT * FROM entities"):
        aliases = json.loads(row["aliases"])
        names = [n.casefold() for n in [row["name"]] + aliases]
        if not any(q in n for n in names):
            continue
        if type and row["type"] != type:
            continue
        tier = 0 if q in names else 1 if any(n.startswith(q) for n in names) else 2
        ranked.append(
            ((tier, -mention_counts.get(row["path"], 0), row["name"].casefold(),
              row["path"]), row)
        )
    ranked.sort(key=lambda t: t[0])
    results = [
        _entity_dict(con, row, names_by_path) for _, row in ranked[: max(0, limit)]
    ]
    con.close()
    return results


def entities_at(
    db_path: Path, entity_paths: list[str], detail: bool = True
) -> list[dict]:
    """find_entity-shaped dicts for exact entity paths (no .md), in order.
    detail=False leaves out aliases and relations, most of a record's size."""
    names_by_path = _path_name_map(db_path)
    con = _connect(db_path)
    results = []
    for path in entity_paths:
        row = con.execute(
            "SELECT * FROM entities WHERE path = ?", (path,)
        ).fetchone()
        if row:
            results.append(_entity_dict(con, row, names_by_path, detail))
    con.close()
    return results


RELATED_LIMIT = 20


def related_notes(
    db_path: Path, vault: Vault, path: str, hops: int = 2,
    limit: int = RELATED_LIMIT,
) -> list[dict]:
    """Notes connected through shared graph entities, ranked and capped.

    A note's score sums 1/hop over every reached entity that mentions it,
    so notes tied by direct shared entities beat distant chains, and notes
    sharing several entities beat single-link ones. A hub entity two hops
    out can no longer flood the result — the cap keeps the K strongest."""
    if limit < 0:
        raise ValueError(f"limit must be >= 0, got {limit}")
    if hops < 1:
        raise ValueError(f"hops must be >= 1, got {hops}")
    names_by_path = _path_name_map(db_path)
    con = _connect(db_path)
    # normalize once: entity_path/mentions.note_path are stored without .md
    lookup = path[:-3] if path.endswith(".md") else path
    seed = [
        r["entity_path"]
        for r in con.execute(
            "SELECT entity_path FROM mentions WHERE note_path = ?", (lookup,)
        )
    ]
    # entity_path -> (chain rendered with names, hop distance from the note)
    reached: dict[str, tuple[str, int]] = {
        e: (_name(names_by_path, e), 1) for e in seed
    }
    frontier = list(seed)
    hop = 1
    for _ in range(max(0, hops - 1)):
        if not frontier:
            break
        hop += 1
        nxt = []
        for ent in frontier:
            for row in con.execute(
                "SELECT rel, dst_path FROM edges WHERE src_path = ? "
                "UNION SELECT rel, src_path FROM edges WHERE dst_path = ?",
                (ent, ent),
            ):
                other = row[1]
                if other not in reached:
                    other_name = _name(names_by_path, other)
                    reached[other] = (
                        f"{reached[ent][0]} ({row[0]}) {other_name}", hop
                    )
                    nxt.append(other)
        frontier = nxt
    results: dict[str, dict] = {}
    for ent, (chain, ent_hop) in reached.items():
        for row in con.execute(
            "SELECT note_path FROM mentions WHERE entity_path = ?", (ent,)
        ):
            note = row["note_path"]
            if note == lookup or note.startswith("Claude/Graph/"):
                continue
            note_full = note + ".md"
            entry = results.setdefault(
                note_full,
                {"path": note_full, "via": chain,
                 "_score": 0.0, "_hop": ent_hop},
            )
            entry["_score"] += 1.0 / ent_hop
            if ent_hop < entry["_hop"]:  # via = closest connecting chain
                entry["_hop"] = ent_hop
                entry["via"] = chain
    con.close()
    ranked = sorted(results.values(), key=lambda r: (-r["_score"], r["path"]))
    return [{"path": r["path"], "via": r["via"]} for r in ranked[:limit]]


def stats(db_path: Path) -> dict:
    con = _connect(db_path)
    by_type: dict[str, int] = {}
    for row in con.execute("SELECT type, COUNT(*) c FROM entities GROUP BY type"):
        by_type[row["type"]] = row["c"]
    edges = con.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
    mentions = con.execute("SELECT COUNT(*) FROM mentions").fetchone()[0]
    con.close()
    return {"entities": by_type, "edges": edges, "mentions": mentions}
