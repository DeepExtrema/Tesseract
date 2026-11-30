"""Dump every read tool's answers for a benchmark workload, to compare two checkouts.

The read-tool counterpart of scripts/search_snapshot.py: a change that must
not alter what a tool returns (moving it onto the note index, a speed-up) is
proven by dumping answers before and after and comparing the files byte for
byte. Each distinct call in the workload runs once, plus edge cases the
workload does not reach (limits of 0 and 1, missing folders and notes,
negative hops). ``recall_bundle`` digest runs at a fixed clock so the dump
does not depend on the day it is made.

Run both sides against copies of the same vault, with the state folder at the
same path on both (the digest reports that path); the dump holds note paths
and text, so keep it outside the repository when the vault is private.

    TESSERACT_VAULT_PATH=VAULT TESSERACT_STATE_DIR=STATE \
        PYTHONPATH=<checkout>/src python scripts/read_snapshot.py WORKLOAD.json OUT.json
    cmp before.json after.json

The workload comes from scripts/bench_workload.py.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime

from tesseract_mcp import recall, server

# The bench vault is a backup from 2026-11-15; a digest one day later sees
# its last week of changes.
DIGEST_NOW = datetime(2026, 11, 16, 12, 0)


def _distinct(calls: list[dict]) -> list[dict]:
    out: list[dict] = []
    for args in calls:
        if args not in out:
            out.append(args)
    return out


def cases(workload: dict) -> list[tuple[str, dict]]:
    ops = workload["ops"]
    out: list[tuple[str, dict]] = []
    for tool in (
        "query_notes", "list_recent", "list_tasks", "get_backlinks",
        "recall_bundle", "find_entity", "related_notes", "context_bundle",
    ):
        out += [(tool, args) for args in _distinct(ops.get(tool, []))]
    note = ops["get_backlinks"][0]["path"]
    query = ops["context_bundle"][0]["query"]
    out += [
        ("query_notes", {"limit": 0}),
        ("query_notes", {"limit": 1}),
        ("query_notes", {"limit": -1}),
        ("query_notes", {"limit": 100000}),
        ("query_notes", {"project": "TESSERACT-MCP", "limit": 100000}),
        ("query_notes", {"tags": ["Tesseract", "backfill"]}),
        ("query_notes", {"folder": "Claude/Sessions/"}),
        ("query_notes", {"folder": "Claude/Graph", "limit": 100000}),
        ("query_notes", {"folder": "No Such Folder"}),
        ("query_notes", {"folder": "../outside"}),
        ("list_recent", {"n": 0}),
        ("list_recent", {"n": 1}),
        ("list_recent", {"n": 500}),
        ("list_tasks", {"include_done": True}),
        ("list_tasks", {"folder": "Claude"}),
        ("list_tasks", {"folder": "Claude/Tasks.md"}),
        ("list_tasks", {"folder": "No Such Folder"}),
        ("get_backlinks", {"path": "Claude/Tasks.md"}),
        ("get_backlinks", {"path": "Claude/Tasks.md", "limit": 100000}),
        ("get_backlinks", {"path": "Claude/Tasks.md", "limit": 1}),
        ("get_backlinks", {"path": "Claude/Tasks.md", "limit": 0}),
        ("get_backlinks", {"path": "Claude/Tasks.md", "limit": -1}),
        ("get_backlinks", {"path": "No Such Note.md"}),
        ("get_backlinks", {"path": "../outside.md"}),
        ("recall_bundle", {"mode": "digest", "since": "2026-11-01"}),
        ("recall_bundle", {"mode": "resume", "project": "no-such-project"}),
        ("find_entity", {"query": "tesseract", "limit": 100}),
        ("find_entity", {"query": "a", "type": "person", "limit": 5}),
        ("related_notes", {"path": note, "hops": 0}),
        ("related_notes", {"path": note, "hops": 1}),
        ("related_notes", {"path": note, "hops": -1}),
        ("related_notes", {"path": note, "hops": 2, "limit": 100}),
        ("context_bundle", {"query": query, "hops": 1}),
        ("context_bundle", {"query": query, "hops": 0}),
        ("context_bundle", {"query": query, "limit": 3, "related_limit": 5}),
        ("context_bundle", {"query": query, "related_limit": 0}),
    ]
    return out


def call(tool: str, args: dict):
    if tool == "recall_bundle" and args.get("mode") == "digest":
        return recall.digest_bundle(server.get_vault(), since=args.get("since"), now=DIGEST_NOW)
    return getattr(server, tool)(**args)


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    workload = json.load(open(sys.argv[1], encoding="utf-8"))
    dump = []
    start = time.perf_counter()
    for tool, args in cases(workload):
        try:
            dump.append({"tool": tool, "args": args, "result": call(tool, args)})
        except Exception as e:  # recorded, so both sides must fail the same way
            dump.append({"tool": tool, "args": args, "error": f"{type(e).__name__}: {e}"})
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        json.dump(dump, f, indent=0, ensure_ascii=False)
    print(f"{len(dump)} cases in {time.perf_counter() - start:.1f}s -> {sys.argv[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
