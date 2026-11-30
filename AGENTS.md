Installing Tesseract for a user: follow [docs/AGENT_INSTALL.md](docs/AGENT_INSTALL.md) (ask the vault path first).
Consent rules for client-config and vault writes live there and below.

## Learned User Preferences

- Vault provisioning (`python -m tesseract_mcp.provision`, `scripts/install_conventions.py`): show the `--check` output (install_conventions.py has no `--check`: describe what it creates), ask, and run only after an explicit yes for that step on that vault. Trial runs use throwaway vaults.
- `python -m tesseract_mcp.mcp_sync` without `--check` writes client config: agents run `--check` only; the user runs the live command.
- Skill sync (`python -m tesseract_mcp.skill_sync`) and `python -m tesseract_mcp.hook_sync --install` write client config: agents run `--check` only (skill_sync takes a scratch `--dest`); the user runs the live command.
- Obsidian screenshots from the live vault need human review of every image before commit (LiveSync banner and personal content).

## Learned Workspace Facts

- `tesseract-mcp` repo: base branch `main`. Run Python from the repo venv; tests with `<venv python> -m pytest -q`.
- A live vault's markdown is the source of truth; agent writes are quarantined to `Claude/`.
- Sync recipe: the `server/` stack (CouchDB + Caddy + DuckDNS) with Obsidian Self-hosted LiveSync on the vault.
- Semantic graph markdown in `Claude/Graph/` is authoritative; derived cache at `~/.tesseract-mcp/graph.db`; run `--rebuild-only` when graph markdown changed without note re-indexing.
- Vault installer (`scripts/install_conventions.py`) is idempotent and never overwrites existing files.
- `mcp-servers.json` at repo root is the curated MCP manifest; `tesseract_mcp.mcp_sync` additively registers servers into `~/.claude.json` via `claude mcp add` (never modify or remove existing entries).
- `vault-template/plugins.json` pins Obsidian plugins; `provision.py` auto-enables every successfully installed pin (`[s.id for s in specs if s.id not in errors]`).
- On Windows, `mcp_sync` resolves the `claude` CLI via `shutil.which` (injectable in tests) so npm's `claude.cmd` shim is found.
- Obsidian plugin pins must use release tags whose manifest version matches the tag (avoids provision idempotency drift and LiveSync churn).
- Every pin's `sha256` lock must cover each asset its release ships; a pin bump updates the lock per `docs/PLUGIN_LOCK.md` (independently computed digests, cross-checked against GitHub's published digest when present).
- Host-specific facts (machine paths, vault location, server details, personal preferences) go in `AGENTS.local.md`, which is git-ignored. Never put them in this file.

## MCP server rule: no lazy heavy imports in tool bodies

Never import C-extension chains (numpy, torch, sentence_transformers)
inside an MCP tool body or anything a tool calls lazily. On Python 3.14 +
Windows, the first such import inside the FastMCP worker thread stalls
until the next stdin message arrives — the server appears to hang forever
on single requests (root-caused 2026-07-11; see the audit session log in
the vault). Eager-import at server startup in the main thread instead:
`server._warm_start()` exists for exactly this. Verify with
`python scripts/probe_server.py`.
