# Architecture

This is a tour of how tesseract-mcp is put together, module by module. It
assumes you've read the [README](../README.md) pitch; this doc goes one
layer deeper into *how* each feature works and why it's built that way.

## 1. System overview

`src/tesseract_mcp/` is organized in four layers: the MCP surface that
Claude talks to, retrieval, the semantic graph, and vault I/O — plus a
provisioning/organizing layer that operates the vault itself.

```mermaid
flowchart TB
    subgraph "MCP surface"
        server[server.py — 21 tools]
    end
    subgraph "Retrieval"
        hybrid[hybrid.py — weighted sum]
        bm25[bm25.py]
        emb[embeddings.py]
        sca[sc_adapter.py — Smart Connections reader]
        search[search.py — candidates, filters]
    end
    subgraph "Graph"
        indexer[indexer.py — incremental index]
        extractor[extractor.py — codex/claude backends]
        cache[cache.py — SQLite mirror, GraphRAG traversal]
        gstore[graphstore.py — entity notes under Claude/Graph]
        consolidate[consolidate.py — dedupe]
    end
    subgraph "Vault IO"
        vault[vault.py — quarantine enforcement]
        notes[notes.py]
        tasks[tasks.py]
        graphmod[graph.py — backlinks, frontmatter, recent]
    end
    subgraph "Provision and organize"
        provision[provision.py]
        conventions[conventions.py]
        organize[organize.py — CLI]
        organizer[organizer.py — neighbor vote]
        mover[mover.py — link-rewriting moves]
        librarian[librarian.py — caretaker sweep]
    end
    server --> hybrid --> bm25 & emb & search
    emb --> sca
    server --> cache --> gstore
    server --> graphmod
    server --> indexer --> extractor & gstore
    indexer --> cache
    consolidate --> cache & gstore & extractor
    server --> vault
    hybrid --> vault
    graphmod --> vault
    provision --> conventions
    organize --> organizer
    organizer --> mover --> vault
    librarian --> indexer
    librarian --> organizer
    librarian --> consolidate
```

`server.py` is a thin FastMCP wrapper: it registers 21 tools and delegates
every one of them to a plain-Python function in one of the other modules.
None of the interesting logic lives in `server.py` itself — that keeps the
MCP-specific plumbing (decorators, docstrings-as-tool-descriptions) separate
from behavior that's tested directly against `Vault` objects and temp
directories.

## 2. The retrieval pipeline

`search_brain` and `context_bundle` both go through `hybrid.hybrid_search`,
which scores every candidate note on a keyword lane and a vector lane and
adds the two scores:

- **Candidate set.** `search.iter_candidate_notes` reads the in-process note
  index (`corpus.py`), which each search brings up to date with one `stat` per
  file and re-reads only the notes that changed. It applies the optional
  tag/folder filters, and skips every dot-entry — `.obsidian`,
  `.trash`, `.git` and anything else hidden (`search.is_skipped`, shared with
  the indexer, embeddings, tasks, sheets, the graph and the mover). Every
  scoring step below only ever sees this filtered set, and scores all of it:
  there is no per-lane depth cut.
- **Keyword score.** `bm25.scores` tokenizes with a simple `[a-z0-9]+` regex
  and scores the candidates with the `BM25L` variant, computed with numpy
  (chosen over the more common `BM25Okapi` because Okapi's IDF term collapses
  to zero scores on the small corpora typical of a personal vault). A term's
  contribution levels off as the word repeats in a note, and is zero for a
  note that does not contain it. The note index adds the tokens of each file
  name to the note's term counts and to its length, once per note when it is
  read, so a note is found by the words of its name. `corpus.TITLE_WEIGHT`
  (1) is how many times they are added.
- **Vector score.** Every candidate's embedding is compared to the query
  embedding by cosine similarity, floored at 0.
- **Weighted sum.** Each lane is min-max normalised over the candidates, and a
  note's score is `KEYWORD_SHARE * keyword + (1 - KEYWORD_SHARE) * vector`
  (`hybrid.KEYWORD_SHARE`, 0.5). Normalising puts BM25 scores and cosine
  similarities, two numbers on different scales, on one scale before they are
  added. A lane whose values are all equal has no spread to normalise: all
  zeros if the value is 0, all ones otherwise, so a search scoped to a single
  note still returns it. Only notes with a score above 0 are returned.
- **Substring fallback — only when no candidate has a keyword score.** The
  tokenizer splits on `[a-z0-9]+`, so a query that's a single character or
  pure punctuation never token-matches anything. Only in that case does
  substring matching take the keyword lane's place: a note whose name or any
  line contains the query gets a keyword score of 1, every other note 0.
- **Entity notes are weighted (`prefer_source`, default on).** The score of a
  derived `Claude/Graph` entity note is multiplied by
  `hybrid.DERIVED_WEIGHT` (0.5). On a mature vault entity notes outnumber the
  notes they were extracted from, and being short and name-dense they would
  take most of the unscoped top-10 slots and crowd out the sources that
  actually answer the query; the weight lets a clearly better entity note
  still win. A search scoped to `Claude/Graph` ranks the same notes in the
  same order, since every score is scaled alike. `prefer_source=false` leaves
  the weight at 1.
- **A note named by the query goes first.** A note whose own name (file name
  without `.md`) or alias *is* the query is placed ahead of every other
  result. The comparison is token equality, not containment: "who is Alice
  Zhang" is a question about her, and the notes that answer it are the
  sources, while "Alice Zhang" asks for her entity note. Notes sharing the
  name are ordered source first when `prefer_source` is on, otherwise by
  score. The name lookup is part of the index snapshot (`Snapshot.named`),
  built when the index changes, not per query.
- **Vector source.** Vectors come from Obsidian's Smart Connections plugin
  (`sc_adapter.py`) when its cached embedding for a note is fresh — i.e.
  computed after the note's last edit. When Smart Connections' embedding is
  stale or absent, `embeddings.py` falls back to a local
  `sentence-transformers` model, `TaylorAI/bge-micro-v2`, and caches the
  result (keyed by note path, valid while the content hash matches) in `note_vectors.npz` next to the
  rest of this vault's state. That fallback model is not an arbitrary
  choice: it's pinned to be *identical* to what Smart Connections uses,
  because embedding vectors from two different models live in unrelated
  vector spaces — mixing them into one similarity ranking would silently
  corrupt it.
- **Indexing keeps the cache warm; search isn't fully exempt.**
  `indexer.run` resolves vectors through the same `embeddings` code that
  `hybrid_search` uses, right after each incremental indexing pass — so
  immediately after an `index_brain` run, every note's vector is already
  cached and a search usually just reads it back. But `get_note_vectors` is
  not purely read-only: for any note edited *since* the last indexing pass
  (whose Smart Connections vector also isn't fresh), the fallback-cache
  content hash no longer matches, and `search_brain` / `context_bundle`
  will synchronously call the embedder inline for that note before ranking
  proceeds. In practice, only notes changed since the last `index_brain`
  run pay this cost — everything else is served from cache.

## 3. The semantic graph

Entity notes are **real markdown files**, not a hidden database. Extraction
writes them under `Claude/Graph/`, split by type into `People/`,
`Organizations/`, `Domains/`, `Topics/`, `Projects/`, and `Sources/`
(`graphstore.TYPE_FOLDERS`). Because they're ordinary notes, they show up in
Obsidian's own graph view, sync to every machine via LiveSync exactly like
the rest of the vault, and can be hand-edited without breaking anything.

![An extracted entity note with typed wikilinks](assets/entity-note.png)

Alongside the markdown, a SQLite database (`graph.db`, under
`~/.tesseract-mcp/`) mirrors the same information for fast traversal
queries — joins and multi-hop walks that would be painful to do by
re-parsing markdown on every call. This mirror is fully derived from the
`Claude/Graph/` notes and rebuilt with `cache.rebuild` whenever needed; it
is never the source of truth.

- **Extraction.** `indexer.run` hash-diffs the vault against a manifest and
  only sends *new or changed* notes through extraction — a full LLM pass
  over an unchanged vault costs nothing. Extraction itself is delegated to
  `extractor.CliExtractor`, which shells out to either the `codex` or the
  `claude` CLI, selected by the `TESSERACT_EXTRACTOR` environment variable
  (`claude` is the default). Both backends are given the same prompt asking
  for entities (typed as person / organization / domain / topic / project /
  source) and relations between them, returned as JSON; the note is fenced
  in the prompt as data, and malformed replies get one repair retry before
  failing that note. The CLI child runs in an empty folder under the state
  dir, with a minimal environment and session persistence off. Extraction is
  tool-less by default for `claude` (`--tools "" --strict-mcp-config`;
  `TESSERACT_EXTRACTOR_ALLOW_TOOLS=1` gives tools back). `codex` has no
  tool-less mode: it runs read-only with shell and apps disabled, but its
  remaining built-in tools can still read files the sandbox allows. Each
  field of the reply is cut to one line of capped length before it is
  written into a graph note.
- **Traversal.** `related_notes` (backed by `cache.related_notes`) starts
  from the entities a given note mentions and walks the entity graph
  outward for a configurable number of `hops`, returning every other note
  connected through that chain along with a human-readable description of
  the entity path (e.g. `Acme (operates_in) Cloud Infra` — the chain names
  the entities and the typed edges between them; the note→entity mention
  hops at either end carry no relation label, only entity-to-entity edges
  do). `context_bundle` composes this with hybrid search in a single MCP
  call: it runs `search_brain`, collects the entities mentioned by the hits
  (the 30 that the most hits mention, in short form, unless `detail` asks for
  every entity in full), and returns their `related_notes` alongside the
  hits — so a client doesn't need three separate round-trips to assemble
  GraphRAG-style context.
- **Consolidation.** LLM extraction inevitably produces near-duplicate
  entities ("Oracle VM" vs. "Oracle VM deploy"). `consolidate.py` gathers
  every entity note, asks the extractor backend to propose merge groups,
  and — dry-run by default — only actually folds duplicates into a
  canonical entity (rewriting mentions, relations, and aliases, and leaving
  a `merged_into` stub behind) when called with `apply=True`.

## 4. The write contract

Every write goes through `vault.Vault`, and two rules are enforced there in
code, not left to convention: no path may resolve outside the vault root,
and any write to a path outside `Claude/` requires the caller to pass
`confirm_outside_claude=True`. `write_note` is the only tool that exposes
this flag, and the tool's own docstring instructs the calling model to set
it "ONLY when the user explicitly asked for the write." Every other write
tool (`log_session`, `capture`, `upsert_concept`, `add_task`, entity/graph
writes) targets a fixed path under `Claude/` and never needs the flag at
all.

The human-readable half of this contract lives *in* the vault itself, as a
constitution at `Claude/README.md` — rules for what agents should and
shouldn't do, written for a human to read and edit directly in Obsidian.
Connecting MCP clients get a short version of the same orientation for free
through the server's `instructions` string (shown to every client on
connection); the `onboard` tool goes further and returns the full
constitution text, a vault-guide file, and a tool cheat-sheet in one call,
so a fresh agent session can orient itself before writing anything.

## 5. The organizer

`organizer.py` implements a scheduled, mostly-autonomous filing pass over
the vault's top-level folders.

- **Taxonomy discovery.** The taxonomy isn't hard-coded: `discover_taxonomy`
  just lists the vault's existing top-level directories, minus three
  hard-excluded categories. First, a fixed set of named directories that are
  never topical: `Claude` (agent-owned, out of the organizer's scope
  entirely), `00 - Maps of Content` (Obsidian's map-of-content convention),
  and infrastructure/tooling dirs `.obsidian`, `.smart-env`, `.trash`,
  `.space`, and `copilot` (`organizer.EXCLUDED_DIRS`). Second, a catch-all:
  *any* other directory starting with `.` is treated as config/tooling and
  excluded regardless of name. Third, a fixed set of vault-root agent guide
  files (`CLAUDE.md`, `AGENTS.md`, `README.md`) that Claude and Codex read
  directly from the vault root and must never be moved.
- **The vote.** Each candidate note's embedding is compared against every
  already-organized note's embedding; the top-K (K=10) most similar notes
  vote for their own top-level folder, weighted by cosine similarity. If the
  winning folder's share of that vote is **≥ 0.7**, the note moves there
  automatically. Below that threshold, what happens depends on where the
  note already sits: an unfiled, vault-root note is queued as a proposal in
  `Claude/Organizer.md` for a human to review and act on manually, while a
  note that's already filed inside a taxonomy folder is left exactly where
  it is — a low-confidence disagreement about an already-filed note is
  silently skipped rather than surfaced as a proposal.
- **Proposal lifecycle.** Every open proposal lives in one managed block in
  `Claude/Organizer.md`, between `<!-- tesseract:proposals:start -->` and
  `<!-- tesseract:proposals:end -->`, as three checkbox lists: Needs
  resolution, Pending, Dismissed. Identity is (path, suggested folder); each
  line carries share, reason, `proposed` date and, once stale, `stale since`.
  Each applying sweep (under the caretaker lock, writing only when the block
  or log text changes) applies four transitions: a ticked line becomes
  dismissed and is never proposed again while the note stays at that path
  (reported in `skipped` as `proposal dismissed`); a stored pair no longer
  proposed leaves as applied (note now in the suggested folder) or withdrawn,
  with one `## Log` line; a pending pair still proposed after
  `PROPOSAL_STALE_DAYS` (30) whole days becomes needs-resolution with one log
  line and its `proposed` date kept; a new pair is added as pending. Needs
  resolution never expires; it leaves only as applied, dismissed or
  withdrawn. A dry-run reads the block and writes nothing. Reports carry
  `state`, `proposed`, `age_days` per proposal; `stale_proposals` appears in
  Librarian health, `librarian_status` and the digest's `proposals` section,
  all read from the synced block so any machine sees the same items.
  Older `### Proposals {date}` sections stay untouched. A stored pair whose
  move a cap holds back stays in the block. A box ticked while a sweep runs
  is kept (the block is re-read after the moves). Text a human adds inside
  the block is dropped on the next rewrite. Not covered: a cap on open
  proposals.
- **Safe moves.** Applying a move is delegated to `mover.py`, which rewrites
  every path-qualified `[[wikilink]]` that pointed at the note's old
  location (bare `[[Stem]]` links are untouched, since the organizer refuses
  to move a note if that would create a duplicate filename elsewhere in the
  vault) and transfers its entry in the indexing manifest and fallback
  vector cache so the note isn't needlessly re-extracted or re-embedded.
  Every move — automatic or via `undo_move` — is
  appended to a journal (`organizer_journal.jsonl`) and mirrored as a
  human-readable log line in `Claude/Organizer.md`; `undo_move` reads the
  journal to restore the file, reverse the link rewrites, mark the
  entry undone and rebuild `graph.db`. An applying sweep checks that the
  journal opens before moving anything, and if the append fails it moves
  the note back and stops. Not covered: a process killed between the move
  and the append, a rollback that itself fails, and power loss (nothing is
  fsynced).
- **Agent move budget.** MCP `organize_vault(apply=True)` passes
  `max_moves = max(0, TESSERACT_AGENT_MOVES_PER_DAY - moves_today)` to
  `run_sweep`, computed inside the caretaker lock. The default is 0, so agent
  apply calls move nothing unless the variable is set; capped candidates show
  in `skipped` as "move cap reached" and the result carries `move_budget`.
  `moves_today` counts every journal entry whose local-date `ts` is today,
  undone ones included, whoever made the move; no new state exists. The
  budget is per machine (the journal is) and shared with other moves
  journaled that day. Dry-runs are not capped; the CLI is unaffected. The Librarian has its
  own limits (§6) and does not use this budget. An apply call that moves nothing writes nothing to
  `Claude/Organizer.md` unless the proposals block text changes (see
  "Proposal lifecycle").
- **Running it.** The organizer sweep is normally invoked by the Librarian
  caretaker loop (see §6); the standalone CLI
  `python -m tesseract_mcp.organize <vault> [--dry-run]` remains available
  for ad-hoc runs. Default behavior is to *apply* moves — that's the
  intended unattended path — but the very first run against any real vault
  must be done with `--dry-run` and the output reviewed by a human before
  ever letting it apply.

## 6. The Librarian

`librarian.py` is a thin orchestrator — one scheduled caretaker loop that
replaces separate indexer and organizer cron jobs. It owns no indexing,
organizing, or caching logic of its own; it calls the existing modules in
sequence and records what happened.

- **The sweep.** `python -m tesseract_mcp.librarian <vault> [--dry-run]`
  runs index → organize → cache → throttled consolidation proposals →
  health checks → report. Each step is isolated: a failure in one step
  records an error, leaves that step's slot as `None`, and lets later steps
  continue. The CLI exits non-zero when any step failed, so a scheduler can
  alert on a bad run.
- **Move limits.** The sweep files at most `--max-moves` notes per run
  (default 10) and `--max-moves-per-day` per day (default 20); both accept
  `unlimited`. This changed the default from unlimited. The organizer gets
  `min(per-run, max(0, per-day - organizer.moves_today))`, so the day count
  includes undone moves and moves by any maker. Dry-runs use the same
  limit. Candidates skipped with "move cap reached" are counted in the
  report and `Claude/Librarian.md`, naming the binding limit and the flag
  that raises it. Shipped schedules pass no flags and get the defaults.
- **Index drain.** The index step loops `indexer.run` until nothing remains
  (bounded at 40 rounds), so a single sweep can drain a backlog of
  changed notes without a separate indexer schedule.
- **Consolidation throttle.** Consolidation proposals are dry-run only —
  the Librarian never applies merges. A pass runs when ≥15 new entities have
  accumulated since the last pass, or when ≥14 days have elapsed with at
  least one new entity; the first pass runs as soon as any entity exists.
  Proposals land in state for human review via `consolidate_graph(apply=True)`.
- **Health checks.** After the sweep steps, six read-only checks run (each
  survives independently): stale embeddings (notes that would pay an inline
  embed on the next search), manifest drift (tracked vs. present notes),
  orphaned entities (graph mentions pointing at missing notes), cache
  consistency (SQLite entity count vs. markdown), pending proposals (organize
  + consolidate queues), and sweep errors from the steps themselves.
- **State and report.** Sweep metadata is persisted to `librarian_state.json`
  in the per-vault state dir (`~/.tesseract-mcp/<vault-hash>/`). A
  human-readable report is appended to `Claude/Librarian.md`, trimmed to
  the most recent 30 `## Sweep` sections. Dry-run touches nothing — no
  state file, no report note, no moves, no throttle reset.
- **Model selection.** Per-purpose model env vars apply to the `claude`
  backend only (`codex` ignores them): `TESSERACT_EXTRACT_MODEL` (default
  `haiku`) for per-note extraction, `TESSERACT_CONSOLIDATE_MODEL` (default
  `sonnet`) for consolidation proposals. The read-only `librarian_status`
  MCP tool returns this machine's last sweep state (step summaries, health
  results, pending proposal counts) and, labelled separately as
  `vault_history`, the sweep reports kept in the synced vault note.

## 7. Sync & storage

The vault's markdown is the single source of truth for everything: notes,
entity graph, tasks, the organizer's log. Every other file the server
produces — the in-memory search index (built from the files by the first
search of a server process, never persisted), the fallback embedding cache,
and the `graph.db` SQLite mirror — lives under `~/.tesseract-mcp/` and is derived, disposable state.
Delete that entire directory and running `index_brain` (or
`python -m tesseract_mcp.indexer <vault> --rebuild-only`) rebuilds it from the
markdown alone; nothing is lost.

That separation is what makes sync simple: Self-hosted LiveSync, backed by
a CouchDB instance, replicates the vault's markdown — including
`Claude/Graph/`, since entity notes are just notes — to every machine that
has the vault open. The disposable caches under `~/.tesseract-mcp/` never
need to sync at all; each machine rebuilds its own. The server-side
infrastructure for that CouchDB instance (a Docker Compose stack fronted by
Caddy for TLS) lives in `server/`; see [`server/DEPLOY.md`](../server/DEPLOY.md)
for how to stand it up.

## 8. Module map

| Module | Responsibility |
|---|---|
| `bm25.py` | In-memory BM25L keyword scoring over per-note term counts held by the note index. |
| `cache.py` | Derived SQLite cache over the `Claude/Graph` markdown, rebuildable anytime. |
| `consolidate.py` | LLM-driven consolidation of duplicate graph entities. |
| `conventions.py` | Installs the `Claude/` conventions tree (constitution, seed notes, root guides) into a vault; idempotent. |
| `embeddings.py` | Vector source for hybrid search: Smart Connections' embeddings where fresh, a same-model local fallback (cached) where stale or missing. |
| `evals.py` | Golden-query eval harness: scores hybrid search (success@k, recall@k, MRR) against the fixture corpus in `evals/` or a private `Claude/Evals.md` set in the live vault. |
| `extractor.py` | LLM entity extraction via pluggable CLI backends (`codex` / `claude`). |
| `graph.py` | Vault metadata queries: frontmatter filtering, wikilink backlinks, recent files. |
| `graphstore.py` | Markdown-native graph store: reads and writes entity notes under `Claude/Graph/`. |
| `hybrid.py` | Hybrid retrieval: BM25 keyword score + vector similarity, min-max normalised and added as a weighted sum; entity notes weighted down, a note named by the query first. |
| `indexer.py` | Incremental vault indexing: hash-diff manifest → extract → store → cache. |
| `librarian.py` | Caretaker sweep: orchestrates index → organize → cache → throttled consolidation proposals → health checks; reports to `Claude/Librarian.md`. |
| `mcp_sync.py` | Curated MCP server manifest sync — additive registration into Claude Code user scope. |
| `mover.py` | Moves a vault note while keeping every inbound link resolvable. |
| `notes.py` | Structured note operations for the `Claude/` subtree (sessions, inbox captures, concepts). |
| `organize.py` | CLI entry point for the autonomous filing sweep (`python -m tesseract_mcp.organize`). |
| `organizer.py` | Autonomous vault organizer: files notes where their semantic neighbors live, via cosine-weighted K-nearest-neighbor folder vote. |
| `platforms/` | Every OS-specific behaviour behind one contract: `posix.py` (Linux, macOS) and `windows.py` provide venv layout, shell quoting, the caretaker file lock and hard-link error rules; `platforms.current` is the running OS's backend. Nothing else branches on `os.name`. |
| `provision.py` | Provisions a fresh Obsidian vault as a Tesseract mind database (plugins, settings, conventions). |
| `sc_adapter.py` | Reads Smart Connections' local embeddings directly from disk. |
| `search.py` | Shared note-parsing and vault-scanning helpers: frontmatter parsing, the canonical note walk, and the candidate filtering used by hybrid search. |
| `server.py` | FastMCP server exposing the Tesseract vault to Claude. |
| `tasks.py` | Task operations compatible with the Obsidian Tasks plugin format. |
| `vault.py` | Filesystem access to the Obsidian vault with safety rules (path containment, `Claude/` write quarantine). |

## Appendix: the worker-thread import stall (2026-07-11)

`server.main()` calls `_warm_start()` before `mcp.run()` to construct the
embedder — forcing sentence_transformers/torch/numpy imports and the model
load onto the main thread. Without it, the first heavy C-extension import
inside a FastMCP tool worker thread (Python 3.14, Windows, mcp 1.28.x)
does not complete until the *next* client message arrives on stdin, so
single tool calls time out indefinitely. `scripts/probe_server.py` is the
regression guard: one search_brain request over stdio, no wake-up message.
