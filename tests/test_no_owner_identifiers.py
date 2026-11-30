"""Nothing that ships names the project's author or their machine.

The checks live in scripts/check_identifiers.py, which also runs as a
pre-commit hook. Three passes here:
- what an install writes (the vault conventions for owner "Alex", plus the
  skills tree skill_sync copies) names no owner but Alex;
- the tracked tree carries no machine paths, personal hosts, mail addresses
  or requisition-style IDs, and names the author only in the credit lines;
- the owner's private nouns (one regex per line, kept outside the
  repository; see the script for where it looks) appear in neither.

The author's name is read from LICENSE, so this file holds only generic
shapes and synthetic names, never a private term.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from tesseract_mcp import conventions
from tesseract_mcp.skill_sync import REPO_SKILLS

ROOT = Path(__file__).resolve().parent.parent
OWNER = "Alex"

_spec = importlib.util.spec_from_file_location(
    "check_identifiers", ROOT / "scripts" / "check_identifiers.py")
assert _spec is not None and _spec.loader is not None
check = importlib.util.module_from_spec(_spec)
sys.modules["check_identifiers"] = check
_spec.loader.exec_module(check)


def _installed(tmp_path: Path) -> list[tuple[str, bytes]]:
    vault = tmp_path / "vault"
    vault.mkdir()
    conventions.install(vault, owner=OWNER)
    files = [(p.relative_to(vault).as_posix(), p.read_bytes())
             for p in sorted(vault.rglob("*")) if p.is_file()]
    files += [(p.relative_to(ROOT).as_posix(), p.read_bytes())
              for p in sorted(REPO_SKILLS.rglob("*")) if p.is_file()]
    return files


def _installed_hits(tmp_path: Path, terms=()) -> list[str]:
    # installed text has no credit lines: the author may appear nowhere
    return check.scan(_installed(tmp_path), check.author(ROOT),
                      allowed_owners={OWNER}, terms=terms)


def test_installed_files_name_only_the_installing_owner(tmp_path, monkeypatch):
    monkeypatch.delenv("TESSERACT_OWNER", raising=False)
    hits = _installed_hits(tmp_path)
    assert hits == [], f"{len(hits)} hits:\n" + "\n".join(hits)
    readme = (tmp_path / "vault" / "Claude" / "README.md").read_text(encoding="utf-8")
    assert f"belongs to {OWNER}" in readme


def test_tracked_tree_has_no_owner_identifiers(monkeypatch):
    monkeypatch.delenv(check.TERMS_ENV, raising=False)
    sources = check.tracked_sources(ROOT, skip=ROOT / check.TERMS_FILE)
    assert any(rel == "LICENSE" for rel, _ in sources)
    hits = check.scan(sources, check.author(ROOT), credit_lines=check.CREDIT_LINES)
    assert hits == [], f"{len(hits)} hits:\n" + "\n".join(hits)


def test_no_private_terms_in_tree_or_installed_files(tmp_path, monkeypatch):
    # a TESSERACT_PRIVATE_TERMS that names no file fails here (TermsError)
    path = check.terms_path(ROOT)
    if path is None:
        pytest.skip("no private-term list: set TESSERACT_PRIVATE_TERMS to a file "
                    "with one regex per line, or keep an untracked .private-terms "
                    "in this checkout or the main worktree")
    terms = check.load_terms(path)
    assert terms, "the private-term list holds no patterns"
    monkeypatch.delenv("TESSERACT_OWNER", raising=False)
    hits = [h for h in check.scan(check.tracked_sources(ROOT, skip=path),
                                  check.author(ROOT), terms=terms,
                                  credit_lines=check.CREDIT_LINES)
            if "private term" in h]
    hits += [h for h in _installed_hits(tmp_path, terms) if "private term" in h]
    assert hits == [], f"{len(hits)} hits:\n" + "\n".join(hits)


# The scanner itself, on synthetic text. "Quentin" stands in for the author.
NAME = "Quentin"


def _hits(text, rel="docs/p.md", **kw) -> list[str]:
    """Scan one synthetic file. A « in the text is dropped first: it keeps
    this file's own source from matching the shapes it plants."""
    data = text.encode("utf-8") if isinstance(text, str) else text
    return check.scan([(rel, data.replace("«".encode(), b""))],
                      NAME, credit_lines=check.CREDIT_LINES, **kw)


@pytest.mark.parametrize("text, kind", [
    ("handle quentinxyz and quentin_doe", "author's name"),
    ("Maintainer: Quen\u200btin", "author's name"),
    ('{"owner": "\\u0051uentin"}', "author's name"),
    ("vault /ho«me/runner-qd/vault", "home folder"),
    ("vault /ho«me/user.qd/vault", "home folder"),
    ("path \\\\wsl.localhost\\Ubuntu\\ho«me\\qd\\vault", "home folder"),
    ("share \\\\file«server.lan\\team", "network share path"),
    ('{"vault": "C:«\\\\\\\\Us«ers\\\\\\\\qd\\\\\\\\vault"}', "Windows user folder"),
    ("C:«\\Documents and Settings\\qd\\x", "Windows user folder"),
    ("state ~/.tesseract-mcp/«0123456789ab/graph.db", "state-dir hash"),
    ("server 203.«0.113.7 behind Caddy", "IPv4 address"),
    ("Everything here is owned by «Zed", "named owner"),
    ("Applied: R«123456 (synthetic per spec)", "requisition-style ID"),
    ("mail qd+noreply«@example.com", "mail address"),
    ("mail noreply.qd«@example.com", "mail address"),
])
def test_scanner_catches(text, kind):
    assert any(h.endswith(f": {kind}") for h in _hits(text)), _hits(text)


@pytest.mark.parametrize("text", [
    "/home/alex/vault and C:\\Users\\alex\\vault and /Users/you/x",
    "/home/<you>/vault",
    "1234567+qd@users.noreply.github.com and noreply@github.com",
    "bind 127.0.0.1:5984 and 0.0.0.0/0",
    "Everything belongs to Alex",
])
def test_scanner_passes_placeholders(text):
    assert _hits(text) == []


def test_file_names_utf16_and_binary_runs_are_scanned():
    assert _hits("clean\n", rel="docs/quentin-notes.md") == [
        "docs/quentin-notes.md (file name):0: author's name"]
    utf16 = "Maintainer: Quentin\n".encode("utf-16")
    assert _hits(utf16) == ["docs/p.md:1: author's name"]
    png = b"\x89PNG\r\n\x1a\n\0\0\0tEXtAuthor\0Quentin /ho" b"me/qd\0\0"
    assert set(_hits(png, rel="a.png")) == {
        "a.png:0: author's name", "a.png:0: home folder"}


def test_credit_line_waives_only_the_name():
    line = "Copyright (c) 2026 Quentin see /ho«me/qd and qd«@example.com\n"
    hits = _hits(line, rel="README.md")
    assert sorted(h.split(": ", 1)[1] for h in hits) == ["home folder", "mail address"]


def test_private_term_hit_names_list_line_not_pattern(tmp_path):
    terms_file = tmp_path / "terms"
    terms_file.write_text("# comment\nzephyrine\n", encoding="utf-8")
    terms = check.load_terms(terms_file)
    hits = _hits("about Zephyrine\n", rel="docs/zephyrine.md", terms=terms)
    assert hits == ["docs/zephyrine.md (file name):0: private term (line 2 of the list)",
                    "docs/zephyrine.md:1: private term (line 2 of the list)"]
    assert not any("zephyrine" in h.split(": ", 1)[1].lower() for h in hits)


def test_terms_env_naming_no_file_fails(tmp_path, monkeypatch):
    monkeypatch.setenv(check.TERMS_ENV, str(tmp_path / "missing"))
    with pytest.raises(check.TermsError):
        check.terms_path(ROOT)


def test_terms_found_in_main_worktree_from_a_linked_one(tmp_path, monkeypatch):
    monkeypatch.delenv(check.TERMS_ENV, raising=False)
    main, linked = tmp_path / "main", tmp_path / "linked"
    git = ["git", "-c", "user.email=t@users.noreply.github.com", "-c", "user.name=t"]
    subprocess.run(git + ["init", "-q", str(main)], check=True)
    subprocess.run(git + ["-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"],
                   check=True)
    subprocess.run(git + ["-C", str(main), "worktree", "add", "-q", str(linked)],
                   check=True)
    (main / ".private-terms").write_text("zephyrine\n", encoding="utf-8")
    assert check.terms_path(linked) == main / ".private-terms"


def test_walk_skips_term_file_and_worktrees(tmp_path):
    (tmp_path / ".private-terms").write_text("quentin\n", encoding="utf-8")
    (tmp_path / ".worktrees" / "w").mkdir(parents=True)
    (tmp_path / ".worktrees" / "w" / "n.md").write_text("Quentin", encoding="utf-8")
    (tmp_path / "a.md").write_text("clean", encoding="utf-8")
    rels = [rel for rel, _ in check.tracked_sources(tmp_path, skip=tmp_path / ".private-terms")]
    assert rels == ["a.md"]


def test_staged_mode_reads_the_index(tmp_path, monkeypatch):
    monkeypatch.delenv(check.TERMS_ENV, raising=False)
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "LICENSE").write_text("Copyright (c) 2026 Quentin\n", encoding="utf-8")
    (repo / "n.md").write_text("vault /ho" "me/qd/x\n", encoding="utf-8")
    (repo / "quentin.md").write_text("clean\n", encoding="utf-8")  # never staged
    subprocess.run(["git", "-C", str(repo), "add", "n.md"], check=True)
    (repo / "n.md").write_text("clean\n", encoding="utf-8")  # unstaged edit
    assert check.run(repo, staged=True) == ["n.md:1: home folder"]
    assert check.run(repo, staged=False) == []  # the working tree is clean
