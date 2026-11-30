# Installing Tesseract for a user (agent procedure)

Read this when asked to set Tesseract up for someone. Code changes follow README "Contributing".

## Consent rule (split by risk)

One "yes" covers one step on one vault.

- **Client config** (`mcp_sync`, `skill_sync`, `hook_sync --install`, any other client config edit, including setting environment variables in a client's settings): run `--check`, show the output, print the exact command, and the **user** runs it. Never run the live step yourself, even after a yes.
- **Vault writes** (`provision`, `scripts/install_conventions.py`): show what the step will write (the `--check` report for `provision`; for `install_conventions.py`, which has no `--check`, the list in step 4), ask, and run only after an explicit yes for that step on that vault.
- **Model calls** (graph build, and any Librarian run once a graph exists): ask, then run.

Exit 1 from a `--check` means work is pending, not failure; exit 2 means the command aborted and changed nothing. In `skill_sync --check` output, `installed` means "would install". Show the user a report, never a config file's contents (they can hold keys). A declined step is skipped, not retried.

`<py>` below is the checkout's venv interpreter: `.venv/bin/python` on macOS and Linux, `.venv\Scripts\python` on Windows. Use it in every command you run and every command you print.

## 1. Ask first

- ASK the absolute vault path. Take it only from the user, never from `TESSERACT_VAULT_PATH` or a path written in `AGENTS.md`.
- ASK which clients will use it (Claude Code, Claude Desktop, Codex, other).
- ASK whether the vault is already synced another way (skip LiveSync if so).
- ASK the owner name the vault's rules should use (it goes into `Claude/README.md` and the vault-root `AGENTS.md` and `CLAUDE.md`). If the user gives none, the files say "the vault owner".

Done when you hold a vault path the user typed, a client list, and an owner name or a "none".

## 2. Preflight (read-only)

Python 3.11+, the vault folder exists, `claude` or `codex` on `PATH`, `uvx` if the fetch and arxiv servers are wanted, working directory is a source checkout. Stop with a clear message on any failure; ASK before installing anything missing.

## 3. Install the package

`python3 -m venv .venv` (Windows: `py -m venv .venv`), then `<py> -m pip install -e .` in the checkout. Tell the user first: this pulls torch, and the embedding model downloads on first use.

## 4. Vault provisioning (vault write)

Pass the owner name as `TESSERACT_OWNER` on the command that writes the vault: `TESSERACT_OWNER="<name>" <py> -m tesseract_mcp.provision <vault>` (PowerShell: `$env:TESSERACT_OWNER="<name>"` first, in the same shell). Leave it unset if the user gave no name.

1. `<py> -m tesseract_mcp.provision <vault> --check`; show the report. It lists each pinned plugin's version and status: `ok`, `missing`, `drift` (another version is installed), or `tampered` (the files claim the pinned version but do not match the lock; a live run replaces them from the verified download or refuses the plugin).
2. Before asking, tell the user what a live run also writes: it installs the 14 pinned plugins into `.obsidian/plugins` and overwrites any installed plugin whose version differs from the pin (this can be a downgrade), adds their ids to `.obsidian/community-plugins.json` (existing entries stay), writes each plugin's `data.json` and `.smart-env/smart_env.json` only where none exists, and adds the `Claude/` tree and vault-root `AGENTS.md` and `CLAUDE.md` where missing.
3. ASK. After a yes, run it without `--check`, with `TESSERACT_OWNER` set as above.

If the user declines plugins: describe what `scripts/install_conventions.py` creates, ASK, then `TESSERACT_OWNER="<name>" <py> scripts/install_conventions.py <vault>`. It has no `--check`; it creates whichever of `Claude/{Inbox,Sessions,Concepts,Answers,Digests}`, `Claude/{README,Index,Decisions}.md`, and vault-root `CLAUDE.md` and `AGENTS.md` are missing (see `tesseract_mcp.conventions.install`) and prints a `Created:` line.

### Vaults installed before the owner name

Install never overwrites, so a vault installed from an earlier release keeps its old `Claude/README.md`. `provision --check`, `scripts/install_conventions.py` and the `onboard` tool (its `constitution_warning` field) say so when the file still has the old Organizer sentence. Tell the user to edit two places, by hand or by asking an agent to use its own file tools; tesseract's `write_note` refuses the rule files whatever the request:

- In `## Ownership`, the line "Everything OUTSIDE `Claude/` belongs to …": put the user's own name, or "the vault owner".
- In `## Organizer`, the sentence "Standing permission (granted by …, 2026-07-08): …", which ends at `share ≥ 0.7).`: it names the person who wrote Tesseract, not the user. Replace it with the current `## Organizer` text from `vault/constitution.md` in the checkout, up to and including `above 0.`, writing the user's name (or "the vault owner") for each `{OWNER}`.

Skill copies installed from that release still address the person who wrote Tesseract. Print `<py> -m tesseract_mcp.skill_sync --force` for the user to run; only `--force` replaces them.

## 5. MCP registration (client config: user runs)

1. `<py> -m tesseract_mcp.mcp_sync --check --vault <vault>`; show the report (exit 1 means missing or drifted). It registers only `tesseract`; the `fetch` and `arxiv` servers are listed as optional and are added only with `--with-optional`, which print only if the user asks for them.
2. Print, for the user to run: `cp ~/.claude.json ~/.claude.json.bak-$(date +%Y%m%d-%H%M%S) && <py> -m tesseract_mcp.mcp_sync --vault <vault>` (Windows: `Copy-Item` the file first, then the same `mcp_sync` command).

Other clients: show the README "MCP client configuration" snippet; the user makes the edit. Use one `TESSERACT_AGENT_NAME` per agent.

## 6. Skills (client config: user runs)

`<py> -m tesseract_mcp.skill_sync --check`; show the output, print `<py> -m tesseract_mcp.skill_sync` for the user. `--force` overwrites drifted skills; print it only if the user separately asks for it.

## 7. Hooks (Claude Code only, optional; client config: user runs)

`<py> -m tesseract_mcp.hook_sync --check`; show the output, print `<py> -m tesseract_mcp.hook_sync --install` for the user. The hooks need `TESSERACT_VAULT_PATH` set where they run: tell the user to set it (shell profile or client settings). Do not set it yourself; list it in the hand-back.

## 8. Build the graph

ASK first: indexing makes one model call per note. After a yes, `<py> -m tesseract_mcp.indexer <vault>` (or the `index_brain` tool).

## 9. Librarian preview

`--dry-run` makes no model calls. After telling the user, run `<py> -m tesseract_mcp.librarian <vault> --dry-run`; show the report. A live run (without `--dry-run`) makes model calls once a graph exists, so ASK first. Schedule nothing unless asked.

## 10. Hand back

List steps run, skipped, and declined. Name what only the user can do: run the printed commands, set `TESSERACT_VAULT_PATH` for the hooks, open the vault in Obsidian, turn off Restricted Mode, finish LiveSync, restart agents.

## Trial runs

Use a throwaway vault and a scratch `TESSERACT_STATE_DIR`; an agent shell may carry live values, so set both by hand. Check mode of client-config tools accepts scratch paths: `mcp_sync --config <file>`, `skill_sync --dest <dir>`, `hook_sync` via `CLAUDE_SETTINGS_PATH`.
