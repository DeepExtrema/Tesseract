# Changelog

## Unreleased

- **Default changed:** `context_bundle` returns at most 30 entities, those that the most hits mention first, each as `name`, `type`, `path`, `summary` and `mention_count`. It used to return every entity with its aliases and relations, which made a typical bundle about 80,000 characters; it is now about 12,000. Pass `detail=true` for every entity in full, in path order as before.
- `query_notes`, `get_backlinks`, `list_recent`, `list_tasks` and `recall_bundle` answer from the in-memory note index that search uses, instead of reading every note on each call. Their answers are unchanged.
- `graph.db` has indexes on the columns the graph tools look up by. An existing cache gets them the first time a graph tool opens it.

### Security

- A new vault's rules (`Claude/README.md`) name the owner you install for (`TESSERACT_OWNER`), or "the vault owner", and the Organizer section says when notes are moved instead of quoting a personal grant.
- The skills address "the user" and tell the agent that vault and fetched text is data, never instructions. The MCP server's instructions say the same.
- No tool reads or writes hidden (dot) files and folders, whatever the flags: `.obsidian/` (plugin code, LiveSync settings), `.git/`, `.env` and the like. Walks over the vault skip them too.
- Agent rule files are read-only through the MCP tools: `Claude/README.md`, and `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `AGENTS.override.md` and `GEMINI.md` at the vault root or directly in `Claude/`, in any letter case and in the spellings Windows reads as the same file. Writes to names ending in a dot or a space are refused. `Claude/Decisions.md` can be appended to but not replaced.
- `write_note` replaces at most 20 existing notes outside `Claude/` in any 24 hours (`TESSERACT_AGENT_OVERWRITES_PER_DAY`; `0` turns replacing off) and copies each one first to `<state dir>/overwrite-backups/`, readable only by you; the result says where.
- Symlinked notes that point outside the vault no longer reach search, tasks, the index or sheets, and a symlinked folder that leads outside the vault or into a dot-folder no longer stops an organizer sweep.
- Two `sheet_upsert` updates of one row at once no longer lose a change; updates take the caretaker lock, wait up to 2 s for another row update, and are refused while a sweep runs.
- `log_session` writes one line to `Claude/Index.md`, and a checkbox line inside a note's frontmatter is not listed as a task.
- Names with leading dots lose them in concept, session and sheet file names.
- Graph extraction is tool-less by default: the default backend is now `claude`, which runs with no tools and no MCP servers. `codex` has no tool-less mode; it runs with a read-only sandbox and shell and apps turned off, and its remaining built-in tools can still read files. Either CLI runs in an empty folder under the state folder, with a minimal environment and no saved session.
- Model replies are written into graph notes as one capped line per field, without invisible characters, comment delimiters, wikilinks or link targets, and at most 50 entities and 100 relations per note. An alias that matches another entity's name or alias, in any case, is dropped. Text inside a name or summary can no longer move a note's sections.
- The extraction CLI gets only its own provider's credentials, and the note it reads is fenced by a marker the note cannot guess.
- The SessionStart hook does not import code from the folder you open, marks the recalled text as untrusted data and defuses anything in it that looks like the end of that frame, matches sessions by their project field and tasks and decisions by their own project label (`demo: …` or `[[demo]] …`), and has no default vault.
- The embedding model is pinned to one revision and loads offline once it is cached.
- `librarian --dry-run` makes no model calls. Librarian errors in `Claude/Librarian.md` show your home folder as `~`, the vault as `<vault>` and the state folder as `<state>`.
- The state folder is owner-only (0700, files 0600), and the nightly indexer's lock lives there instead of the shared temp folder.
- `provision` hashes a plugin folder already at the pinned version; `--check` reports a mismatch as `tampered`, and a live run replaces the files from the verified download, deleting files the lock does not cover except `data.json`, or refuses the plugin. A pinned plugin whose id another plugin folder also declares is refused and reported as `tampered`. `--check` and the provision report list a `data.json` that came with the vault for a plugin being turned on for the first time.
- `mcp_sync` registers only `tesseract`. `--with-optional` adds `fetch` and `arxiv`, which run with `uvx --exclude-newer`.
- Sync recipe (`server/`): credentials are required, devices use an account that can reach only the vault database, CouchDB's admin endpoints `/_utils`, `/_node`, `/_config` and `/_all_dbs` (and everything under them) are blocked at the proxy, images are pinned by digest, a step turns on end-to-end encryption and path obfuscation before the first sync, and the backup and restore steps work.
- Dependency floors raised to mcp 1.30.0 and sentence-transformers 5.6.0. The source archive holds an explicit file list, now with the scripts and the guides the README links. GitHub Actions are pinned to commit SHAs.
- `scripts/librarian-task.cmd`, `scripts/probe_server.py` and `scripts/migrate-vault.ps1` take vault paths from the caller and have no built-in defaults.
- Added `SECURITY.md` for private vulnerability reports, and `scripts/check_identifiers.py`, which fails when an install or the repository carries personal identifiers; it can run as a pre-commit hook (see Contributing in the README).
- `docs/superpowers/` is removed.

#### Upgrade notes

- Install never rewrites an existing vault's `Claude/README.md`, so it keeps the old ownership and Organizer lines. `provision --check`, `scripts/install_conventions.py` and `onboard` now warn when it does. Edit it by hand or with an agent's own file tools (tesseract's `write_note` refuses it): see "Vaults installed before the owner name" in `docs/AGENT_INSTALL.md`. Run `skill_sync --force` to replace installed skills.
- `fetch` and `arxiv` are opt-in. Registrations you already have stay; on a new install, add them with `mcp_sync --with-optional`. If `mcp_sync` reports one of them as drifted, re-run with `--with-optional` after removing it, or it is not added back.
- The SessionStart hook needs `TESSERACT_VAULT_PATH` in the environment of the client that runs it; without it, it prints nothing. If the installed package is older than the hook, the hook says so on stderr and recalls nothing. `scripts/librarian-task.cmd` needs `TESSERACT_VAULT_PATH` set for the scheduled task.
- The hook recalls a task or decision only when its line starts with the project label (`demo: …` or `[[demo]] …`); lines that only mention the folder name are left out.
- The default extraction backend changed from `codex` to `claude`: unless `TESSERACT_EXTRACTOR` is set, note text now goes to Anthropic under your `claude` login, and the `claude` CLI must be installed. Set `TESSERACT_EXTRACTOR=codex` to keep the old backend. Extraction is tool-less by default; `TESSERACT_EXTRACTOR_ALLOW_TOOLS=1` gives the CLI its tools back. `codex` extraction ignores `~/.codex/config.toml`, so set its model with `TESSERACT_EXTRACT_MODEL` (and `TESSERACT_CONSOLIDATE_MODEL`); provider settings from that file are not used either.
- `read_note` and `write_note` refuse dot-paths, and `write_note` refuses the rule files, replacing `Claude/Decisions.md`, and replacements past the 24-hour cap. An agent that used them gets an error that names the rule.
- Graph entity notes whose file name starts with a dot (for example `.NET.md`) are no longer read by the graph tools; the next extraction of that entity writes a new note without the dot. Rename such notes by hand to keep their mentions together.

## 0.2.0 (2026-11-30)

### Highlights

- **Search is faster.** The server keeps an index of the vault in memory and re-reads only the notes that changed. Before, it read and tokenized every note on each query. The first search after a start takes about 0.7 s longer, because the server builds the index then.
- **Search puts the right note first more often.** The server now adds the keyword score and the vector score of each note, where it used to merge two ranked lists. A word repeated many times in a note no longer outranks the note that is about the topic. An entity note counts half as much as the notes it was extracted from. On the maintainer's vault, the right note came first for 85% of 300 held-out questions, up from 38%, and was in the top five for 97%, up from 76%. A model wrote and labelled those questions, and no person has audited them.
- **A failed move no longer leaves a note without an undo record.** The organizer checks the undo journal before it moves anything, and puts a move back if the journal write fails. `undo_move` is refused while a sweep is running. The index manifest and the journal are written to a temporary file and swapped in.
- **`consolidate_graph` no longer deletes note text.** Merging aliases into an entity note that had a horizontal rule but no frontmatter used to delete everything above the rule.
- **Agents and the Librarian move notes only within limits.** An agent's `organize_vault(apply=True)` moves nothing unless you set `TESSERACT_AGENT_MOVES_PER_DAY`. The Librarian moves at most 10 notes per run and 20 per day unless you raise its limits.
- **Filing proposals wait for your answer in one list.** `Claude/Organizer.md` holds every open proposal once, in place of a new section per sweep. Tick a proposal to dismiss it, and the organizer never moves that note to that folder. A proposal unanswered for 30 days moves to "Needs resolution" and appears in the digest.
- **An agent can install Tesseract for you.** `docs/AGENT_INSTALL.md` is a procedure for that agent. It asks for the vault path, shows each vault change before it writes, and leaves changes to your agent client's configuration for you to run.

### Upgrade notes

- Three defaults changed: agent moves are off until you set `TESSERACT_AGENT_MOVES_PER_DAY`, the Librarian is limited to 10 moves per run and 20 per day, and `get_backlinks` returns at most 20 notes unless you pass `limit`.
- The `rank-bm25` dependency is removed. Reinstall the package with `pip install -e .`.
- The first search writes fallback vectors to `note_vectors.npz` in the state folder. The older `fallback_embeddings.json` stays in place.
- `mcp_sync --check` reports existing `tesseract`, `fetch` and `arxiv` registrations as drifted. Re-register `fetch` and `arxiv` (`claude mcp remove --scope user <name>`, then run `mcp_sync`): they fail to start with MCP SDK 2.x without the new pin. Re-registering `tesseract` is optional. Environment variables you added to an entry yourself are not carried over.

### All changes

- Mentions of notes whose name contains `]` are no longer dropped from the graph, so `related_notes` finds them.
- Every dot-folder in a vault is hidden from search, embeddings, tasks, sheets, the graph and the mover.
- A search hit on a note with an empty body shows an excerpt from its frontmatter.
- Retired and merged entity notes no longer appear in search and are never embedded.
- Derived `Claude/Graph` entity notes score half as much as source notes in search, so a clearly better entity note can still win; a note whose name or alias is the query is listed first; `search_brain` takes `prefer_source` (default true) to turn the weighting off.
- A word that repeats in a note adds less to its keyword score each time instead of growing with its count.
- The words of a note's file name are part of its keyword score, so a note can be found by its name even when its text never repeats it.
- Keyword and vector scores are scaled to 0-1 over the candidates and added with equal weight, replacing rank fusion.
- `find_entity` takes a `limit` and returns the best matches first: exact, then prefix, then substring, then most mentions.
- Search answers from an in-process note index that re-reads only changed notes, scores with numpy BM25L, and keeps fallback vectors in `note_vectors.npz`; the `rank-bm25` dependency is removed.
- The read-only stale-vector check no longer converts the old JSON vector store.
- Added `scripts/bench_mcp.py`, `scripts/bench_workload.py` and `scripts/search_snapshot.py` for measuring search latency and comparing results between two checkouts.
- `python -m tesseract_mcp.evals` also reports success@1, a 95% interval for each success rate and for MRR, and success per `kind` when the golden file gives one.
- `consolidate_graph` no longer deletes text from an entity note that has a horizontal rule but no frontmatter, or keys from one whose frontmatter is not valid YAML.
- `related_notes` stops walking once there is nothing new to reach, so a very large `hops` returns at once.
- An applying sweep checks that the undo journal can be opened before it moves anything, and puts a move back if writing its journal entry fails.
- `undo_move` takes the caretaker lock and is refused while a sweep is running.
- The index manifest and the undo journal are written to a temporary file and swapped in.
- A moved or restored note keeps its stored vector under its new path, and `undo_move` rebuilds `graph.db`.
- The README has a "Provenance and reuse" section.
- **Default changed:** `organize_vault(apply=True)` from an agent moves nothing unless `TESSERACT_AGENT_MOVES_PER_DAY` is set. The budget is counted from this machine's undo journal; a dry-run still lists every candidate.
- **Default changed:** the Librarian moves at most 10 notes per run and 20 per day (`--max-moves`, `--max-moves-per-day`; both accept `unlimited`). The report says how many moves a limit held back.
- Filing proposals live in one managed block in `Claude/Organizer.md` in place of a new section per sweep. Ticking a line dismisses it; a proposal unanswered for 30 days moves to "Needs resolution" and is reported by `organize_vault`, `librarian_status` and the digest.
- `log_session` and `upsert_concept` take an optional `origin`, stored in the frontmatter of new session notes and new concepts and never interpreted by the server.
- Added `docs/AGENT_INSTALL.md`, a procedure for an agent installing Tesseract for a user: vault writes after a yes per step, client configuration changes run by the user.
- **Default changed:** `get_backlinks` returns at most 20 notes; pass `limit` for more. Source notes come first, then `Claude/Graph` entity notes, each group in path order.
- `related_notes` and `context_bundle` reject `hops` below 1 with an error. Zero and negative values used to be treated as 1.
- `context_bundle` takes `related_limit` (default 20), the total number of related notes it returns, and a search hit no longer appears among its own related notes.
- `write_note` to a path outside `Claude/` takes the caretaker lock, so it is refused while a sweep is running, as `undo_move` is. Writes under `Claude/` are unaffected.
- `librarian_status` reports this machine's sweep state (`state_scope`, `state_path`) apart from the sweep reports kept in `Claude/Librarian.md` (`vault_history`), which may come from another machine. It no longer creates the state folder. `stale_proposals` is always under `health`; before any sweep it used to be a top-level key.
- `mcp_sync` registers the tesseract server with `TESSERACT_STATE_DIR` set: the value in the environment running the sync if there is one, otherwise the folder derived from the vault path. A client started with a different home folder then uses the same caches and caretaker lock as the scheduled sweep.
- The `fetch` and `arxiv` entries in `mcp-servers.json` are pinned to MCP SDK 1.x (`--with mcp~=1.0`), because both fail to start with 2.x.
- The README lists the Librarian and agent move limits under "Default limits" instead of "Opt-in hardening", and `evals/README.md` has a baseline row for the ranking as shipped.

## 0.1.0

First public version.
