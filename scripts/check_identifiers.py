#!/usr/bin/env python3
"""Find the author's name and machine identifiers in text that would ship.

    python scripts/check_identifiers.py            # every tracked file
    python scripts/check_identifiers.py --staged   # what the next commit adds

Prints one line per hit, ``path:line: kind``, and exits 1 when there is any;
line 0 means the file name itself or a binary file. Exit 2: the private-term
list could not be read. A hit never prints the matched text or a private
pattern, so the output is safe to paste or to show in a CI log.

What is checked, in contents and in path names:
- the author's name (from the LICENSE copyright line) as a case-insensitive
  substring, everywhere except the credit lines in CREDIT_LINES;
- generic shapes: home folders, state-dir hashes, mail addresses, hosts,
  IPv4 addresses, requisition-style IDs, a named owner;
- the owner's private nouns, one regex per line, from the first of:
  TESSERACT_PRIVATE_TERMS (must name a file when set), ``.private-terms``
  at the root of this checkout, ``.private-terms`` in the main worktree.

Text is matched after decoding \\uXXXX escapes, NFKC normalisation and removal
of zero-width characters. UTF-16 files with a byte-order mark are decoded;
other files with NUL bytes are scanned as their printable ASCII runs.
Not covered: look-alike letters from other alphabets, a name split across
lines, text inside compressed data.

Standard library only, so a git hook can run it with any Python 3.11+.
"""

from __future__ import annotations

import argparse
import bisect
import functools
import os
import re
import subprocess
import sys
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TERMS_FILE = ".private-terms"
TERMS_ENV = "TESSERACT_PRIVATE_TERMS"

# Names example text may give the vault owner: the placeholders the tests
# install with.
EXAMPLE_OWNERS = frozenset({"Alex", "Alice"})

# User names that stand in for "your account" in example paths. Each must
# be the whole user name: "alex" is a placeholder, "alex-x" or "alex.x" is not.
_END = r"(?![A-Za-z0-9._-])"
_PLACEHOLDER_USER = rf"(?:(?:alex|alice|user|you|runner){_END}|<)"
_SEP = r"[\\/]+"

SHAPES = {
    "Windows user folder": re.compile(
        rf"\b[A-Za-z]:{_SEP}(?:Users|Documents and Settings){_SEP}"
        rf"(?!{_PLACEHOLDER_USER})[^\\/\s\"'`]+", re.I),
    "home folder": re.compile(
        rf"{_SEP}home{_SEP}(?!{_PLACEHOLDER_USER})[A-Za-z0-9._-]+", re.I),
    "macOS home folder": re.compile(
        rf"{_SEP}Users{_SEP}(?!{_PLACEHOLDER_USER})[A-Za-z0-9._-]+", re.I),
    "network share path": re.compile(
        r"(?<![\\\w])\\\\[A-Za-z][\w.-]*\.[\w.-]*\\[\w$.-]+"),
    "OneDrive path": re.compile(r"onedrive[\\/]", re.I),
    "state-dir hash": re.compile(r"\.tesseract-mcp[\\/]+[0-9a-f]{12}(?![0-9a-f])", re.I),
    "DuckDNS host": re.compile(
        r"(?<![\w-])(?!(?:your-subdomain|www)\.)[a-z0-9-]+\.duckdns\.org", re.I),
    "mail address": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "IPv4 address": re.compile(
        r"(?<![\w.])(?!127\.|0\.0\.0\.0(?![\w.]))(?:\d{1,3}\.){3}\d{1,3}(?![\w.])"),
    "requisition-style ID": re.compile(r"\bR\d{6}\b"),
    "named owner": re.compile(
        r"\b(?:belongs to|granted by|owned by) (?!the\b)([A-Z][A-Za-z]+)"),
}

# A literal (lower case) each shape's match contains: files without it skip
# that shape. None: always run.
SHAPE_HINTS = {
    "Windows user folder": ":",
    "home folder": "home",
    "macOS home folder": "users",
    "network share path": "\\\\",
    "OneDrive path": "onedrive",
    "state-dir hash": ".tesseract-mcp",
    "DuckDNS host": ".duckdns.org",
    "mail address": "@",
}

# Mail domains that never identify a person's inbox.
_EXEMPT_MAIL = re.compile(
    r"(?:@users\.noreply\.github\.com|^noreply@github\.com|^noreply@anthropic\.com)$", re.I)

# Requisition-style IDs that are known test data. Add an ID here, never a
# word that waives every ID on its line.
SYNTHETIC_IDS: frozenset[str] = frozenset()

# Lines allowed to name the author, by file. Only the name is allowed there;
# every other check still runs on them. List any new entry with its reason.
CREDIT_LINES = {
    # the copyright notice the MIT licence requires
    "LICENSE": ("Copyright (c) ",),
    # README "Provenance and reuse" and "License" credit the author
    "README.md": (
        "is written and maintained by ",
        "Based on Tesseract MCP by ",
        "Copyright (c) ",
    ),
}
# An sdist's PKG-INFO repeats the README.
CREDIT_LINES["PKG-INFO"] = CREDIT_LINES["README.md"]

# Folders a walk (no git) skips: tool state and local worktrees.
WALK_SKIP = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "build",
             "dist", "node_modules", ".tox", ".mypy_cache", ".ruff_cache", ".worktrees"}

_ZERO_WIDTH = re.compile("[\u00ad\u200b-\u200f\u2060\ufeff]")
_U_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_ASCII_RUN = re.compile(rb"[\x20-\x7e]{4,}")


class TermsError(Exception):
    """The private-term list is named but missing, or holds a bad pattern."""


def author(root: Path = ROOT) -> str:
    """The author's name from the LICENSE copyright line."""
    text = (root / "LICENSE").read_text(encoding="utf-8")
    m = re.search(r"^Copyright \(c\) \d{4}(?:-\d{4})? (.+?)(?: \(|$)", text, re.M)
    if not m:
        raise ValueError("LICENSE has no 'Copyright (c) <year> <name>' line")
    return m.group(1).strip()


def _unescape(m: re.Match) -> str:
    ch = chr(int(m.group(1), 16))
    return ch if ch.isprintable() else " "


def normalize(text: str) -> str:
    text = _U_ESCAPE.sub(_unescape, text)
    return _ZERO_WIDTH.sub("", unicodedata.normalize("NFKC", text))


def decode(data: bytes) -> tuple[str, bool]:
    """Text of a file, and whether it was binary (line numbers meaningless)."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace"), False
    if b"\0" not in data:
        return data.decode("utf-8", errors="replace"), False
    return "\n".join(r.decode("ascii") for r in _ASCII_RUN.findall(data)), True


def _main_worktree(root: Path) -> Path | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--path-format=absolute",
             "--git-common-dir"],
            capture_output=True, text=True, check=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(out).parent if out else None


def terms_path(root: Path = ROOT) -> Path | None:
    env = os.environ.get(TERMS_ENV)
    if env:
        if not Path(env).is_file():
            raise TermsError(f"{TERMS_ENV} is set but names no file")
        return Path(env)
    candidates = [root / TERMS_FILE]
    main = _main_worktree(root)
    if main is not None:
        candidates.append(main / TERMS_FILE)
    return next((p for p in candidates if p.is_file()), None)


def _fold(pattern: str) -> str:
    """Lower-case a pattern's literals, leaving each backslash escape as is."""
    return re.sub(r"\\.|[^\\]+", lambda m: m.group(0) if m.group(0)[0] == "\\"
                  else m.group(0).lower(), pattern, flags=re.S)


def load_terms(path: Path) -> list[tuple[int, re.Pattern]]:
    """(line number in the list, pattern) for each non-comment line. Terms
    match case-insensitively: each is lower-cased and run over lower-cased
    text, which is several times faster than re.I."""
    terms = []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        raw = raw.strip()
        if raw and not raw.startswith("#"):
            try:
                terms.append((n, re.compile(_fold(raw))))
            except re.error:
                raise TermsError(f"line {n} of the private-term list is not a valid regex") from None
    return terms


def _shape_skipped(kind: str, m: re.Match, allowed_owners: Iterable[str]) -> bool:
    if kind == "mail address":
        return bool(_EXEMPT_MAIL.search(m.group(0)))
    if kind == "requisition-style ID":
        return m.group(0) in SYNTHETIC_IDS
    if kind == "named owner":
        return m.group(1) in allowed_owners
    return False


def scan_text(rel: str, text: str, author_name: str, *, binary: bool = False,
              allowed_owners: Iterable[str] = EXAMPLE_OWNERS,
              terms: Sequence[tuple[int, re.Pattern]] = (),
              credit_lines: dict[str, Sequence[str]] | None = None,
              is_path: bool = False) -> list[str]:
    """Hits in one text, as ``rel:line: kind`` strings."""
    text = normalize(text)
    lower = text.lower()
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    # a few letters lower-case to two characters: map lower positions apart
    lstarts = (starts if len(lower) == len(text)
               else [0] + [m.end() for m in re.finditer("\n", lower)])
    markers = [mk.lower() for mk in (credit_lines or {}).get(rel, ())]

    def line_of(pos: int, s: list[int] = starts) -> int:
        return 0 if binary or is_path else bisect.bisect_right(s, pos)

    def credit(pos: int) -> bool:
        """Whether a position in `lower` is on a credit line."""
        if not markers or binary or is_path:
            return False
        i = bisect.bisect_right(lstarts, pos) - 1
        end = lower.find("\n", lstarts[i])
        line = lower[lstarts[i]:end if end >= 0 else len(lower)]
        return any(mk in line for mk in markers)

    found: list[tuple[int, str]] = []
    for kind, rx in SHAPES.items():
        hint = SHAPE_HINTS.get(kind)
        if hint is not None and hint not in lower:
            continue
        found += [(line_of(m.start()), kind) for m in rx.finditer(text)
                  if not _shape_skipped(kind, m, allowed_owners)]
    if author_name:
        name = normalize(author_name).lower()
        pos = lower.find(name)
        while pos >= 0:
            if not credit(pos):
                found.append((line_of(pos, lstarts), "author's name"))
            pos = lower.find(name, pos + 1)
    for n, rx in terms:
        found += [(line_of(m.start(), lstarts), f"private term (line {n} of the list)")
                  for m in rx.finditer(lower)]
    label = f"{rel} (file name)" if is_path else rel
    return [f"{label}:{line}: {kind}" for line, kind in sorted(set(found))]


def scan(sources: Iterable[tuple[str, bytes]], author_name: str, **kw) -> list[str]:
    """Hits in each (relative path, contents) pair, path names included."""
    hits: list[str] = []
    for rel, data in sources:
        hits += scan_text(rel, rel, author_name, is_path=True, **kw)
        text, binary = decode(data)
        hits += scan_text(rel, text, author_name, binary=binary, **kw)
    return hits


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    return subprocess.run(["git", "-C", str(root), *args], input=stdin,
                          capture_output=True, check=True, timeout=30).stdout


def _walk(root: Path, skip: Path | None) -> list[str]:
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in WALK_SKIP and not d.endswith(".egg-info")]
        for f in filenames:
            p = Path(dirpath) / f
            if skip is None or p.resolve() != skip:
                found.append(p.relative_to(root).as_posix())
    return found


def tracked_sources(root: Path = ROOT, skip: Path | None = None) -> list[tuple[str, bytes]]:
    """Tracked files, or every file under root when it is not a git checkout
    (an unpacked sdist or `git archive` export). `skip` is left out of a walk."""
    try:
        rels = [p for p in _git(root, "ls-files", "-z").decode("utf-8").split("\0") if p]
    except (OSError, subprocess.SubprocessError):
        rels = []
    if not rels:
        rels = _walk(root, skip.resolve() if skip else None)
    out = []
    for rel in rels:
        p = root / rel
        if p.is_file():
            out.append((rel, p.read_bytes()))
    return out


def staged_sources(root: Path = ROOT) -> list[tuple[str, bytes]]:
    """Paths added, copied, modified or renamed in the index, with their
    staged contents."""
    rels = [p for p in _git(root, "diff", "--cached", "--name-only", "-z",
                            "--diff-filter=ACMRT").decode("utf-8").split("\0") if p]
    if not rels:
        return []
    raw = _git(root, "cat-file", "--batch",
               stdin="".join(f":{r}\n" for r in rels).encode("utf-8"))
    out, pos = [], 0
    for rel in rels:
        nl = raw.index(b"\n", pos)
        header = raw[pos:nl].split()
        pos = nl + 1
        if len(header) < 3 or header[1] == b"missing":
            continue
        size = int(header[2])
        out.append((rel, raw[pos:pos + size]))
        pos += size + 1
    return out


def run(root: Path, staged: bool) -> list[str]:
    tpath = terms_path(root)
    terms = load_terms(tpath) if tpath else []
    sources = staged_sources(root) if staged else tracked_sources(root, skip=tpath)
    hits = [f"{rel}:0: private-term list would ship" for rel, _ in sources
            if Path(rel).name == TERMS_FILE]
    hits += scan(sources, author(root), terms=terms, credit_lines=CREDIT_LINES)
    return hits


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Find the author's name and machine identifiers in text that would ship.")
    ap.add_argument("--staged", action="store_true",
                    help="scan the staged paths and contents (pre-commit hook)")
    ap.add_argument("--root", type=Path, default=ROOT,
                    help="repository root (default: this script's checkout)")
    args = ap.parse_args(argv)
    try:
        hits = run(args.root.resolve(), args.staged)
    except (TermsError, ValueError, OSError, subprocess.SubprocessError) as e:
        print(f"check_identifiers: {e}", file=sys.stderr)
        return 2
    for h in hits:
        print(h)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
