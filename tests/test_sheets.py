import pytest
import yaml

from tesseract_mcp import sheets
from tesseract_mcp.search import parse_frontmatter
from tesseract_mcp.sheets import SheetError
from tesseract_mcp.vault import Vault, VaultError

BOOKS_SCHEMA = """---
sheet: books
filename: "{author} - {title}"
key: [author, title]
identity: [isbn, link]
columns:
  author: {type: string, required: true, max_length: 120}
  title: {type: string, required: true, max_length: 160}
  isbn: {type: string, max_length: 80}
  status:
    type: enum
    required: true
    values: [Wishlist, Reading, Ordered, Paused, Finished, Abandoned, Lost, Lent]
  date_started: {type: date}
  hardcover: {type: bool}
  link: {type: url, max_length: 500}
  return_by: {type: date}
---

One note per edition. Never delete rows.
"""


@pytest.fixture
def sheet_vault(vault_dir):
    folder = vault_dir / "Reading" / "Books"
    folder.mkdir(parents=True)
    (folder / "_schema.md").write_text(BOOKS_SCHEMA, encoding="utf-8")
    return Vault(vault_dir)


def test_load_schema_parses_columns(sheet_vault):
    s = sheets.load_schema(sheet_vault, "Reading/Books")
    assert s.name == "books"
    assert s.key == ["author", "title"]
    assert s.identity == ["isbn", "link"]
    assert s.columns["status"].type == "enum"
    assert "Lost" in s.columns["status"].values
    assert s.columns["author"].required is True
    assert s.columns["author"].max_length == 120


def test_discover_and_get_schema(sheet_vault):
    assert sheets.discover_sheets(sheet_vault) == {"books": "Reading/Books"}
    assert sheets.get_schema(sheet_vault, "books").folder == "Reading/Books"
    with pytest.raises(SheetError, match="books"):
        sheets.get_schema(sheet_vault, "nope")


def test_is_sheet_folder(sheet_vault):
    assert sheets.is_sheet_folder(sheet_vault, "Reading/Books") is True
    assert sheets.is_sheet_folder(sheet_vault, "Projects") is False


def test_malformed_schema_refuses(sheet_vault, vault_dir):
    (vault_dir / "Reading" / "Books" / "_schema.md").write_text(
        "---\nsheet: books\nfilename: \"{x}\"\nkey: [x]\ncolumns:\n  x: {type: alien}\n---\n",
        encoding="utf-8",
    )
    with pytest.raises(SheetError, match="alien"):
        sheets.load_schema(sheet_vault, "Reading/Books")


def test_scalar_key_raises(sheet_vault, vault_dir):
    (vault_dir / "Reading" / "Books" / "_schema.md").write_text(
        "---\nsheet: books\nfilename: \"{author}\"\nkey: author\ncolumns:\n"
        "  author: {type: string, required: true}\n---\n",
        encoding="utf-8",
    )
    with pytest.raises(SheetError, match="key"):
        sheets.load_schema(sheet_vault, "Reading/Books")


def test_norm_str_and_link():
    assert sheets.norm_str("  Ada   Lane ") == sheets.norm_str("ada lane")
    a = sheets.normalize_link("HTTPS://Books.Example.com/p/123/?utm_source=li&x=1#frag")
    b = sheets.normalize_link("https://books.example.com/p/123?x=1")
    assert a == b


VALID = {"author": "Ada Lane", "title": "Field Notes", "status": "Wishlist"}


def test_validate_accepts_valid(sheet_vault):
    s = sheets.get_schema(sheet_vault, "books")
    assert sheets.validate_fields(s, VALID, require_required=True) == VALID


@pytest.mark.parametrize("fields,fragment", [
    ({**VALID, "lender": "Bob"}, "lender"),          # undeclared
    ({**VALID, "status": "reading"}, "reading"),            # bad enum (case-sensitive)
    ({**VALID, "date_started": "07/11/2026"}, "YYYY-MM-DD"),
    ({**VALID, "hardcover": "yes"}, "bool"),
    ({**VALID, "author": "x" * 121}, "max_length"),
    ({"author": "Ada Lane", "status": "Wishlist"}, "title"),      # missing required
])
def test_validate_rejects(sheet_vault, fields, fragment):
    s = sheets.get_schema(sheet_vault, "books")
    with pytest.raises(SheetError, match=fragment):
        sheets.validate_fields(s, fields, require_required=True)


def test_validate_patch_mode_skips_required(sheet_vault):
    s = sheets.get_schema(sheet_vault, "books")
    out = sheets.validate_fields(s, {"status": "Reading"}, require_required=False)
    assert out == {"status": "Reading"}


def test_standard_metadata_always_allowed(sheet_vault):
    s = sheets.get_schema(sheet_vault, "books")
    sheets.validate_fields(s, {**VALID, "tags": ["book"]}, require_required=True)


def _row(vault_dir, name, meta_yaml, body="Body.\n"):
    p = vault_dir / "Reading" / "Books" / f"{name}.md"
    p.write_text(f"---\n{meta_yaml}---\n\n{body}", encoding="utf-8")
    return p


def test_iter_rows_direct_children_only(sheet_vault, vault_dir):
    _row(vault_dir, "Ada Lane - Atlas", "author: Ada Lane\ntitle: Atlas\nstatus: Wishlist\n")
    sub = vault_dir / "Reading" / "Books" / "Archive"
    sub.mkdir()
    (sub / "Old.md").write_text("---\nauthor: Old\n---\n", encoding="utf-8")
    rows = sheets.iter_rows(sheet_vault, sheets.get_schema(sheet_vault, "books"))
    assert [r[0] for r in rows] == ["Reading/Books/Ada Lane - Atlas.md"]


def test_render_filename_sanitizes(sheet_vault):
    s = sheets.get_schema(sheet_vault, "books")
    out = sheets.render_filename(s, {"author": "A/B: Corp?", "title": "ML|Eng"})
    assert out == "A-B- Corp- - ML-Eng"
    long = sheets.render_filename(s, {"author": "C" * 200, "title": "R"})
    assert len(long) <= 120


def test_match_by_isbn(sheet_vault, vault_dir):
    _row(vault_dir, "Ada Lane - Atlas R1",
         "author: Ada Lane\ntitle: Atlas\nisbn: R1\nstatus: Wishlist\n")
    _row(vault_dir, "Ada Lane - Atlas R2",
         "author: Ada Lane\ntitle: Atlas\nisbn: R2\nstatus: Wishlist\n")
    s = sheets.get_schema(sheet_vault, "books")
    rel, backfill = sheets.match_row(
        sheet_vault, s, {"author": "ada lane", "title": "Atlas", "isbn": "R2"})
    assert rel == "Reading/Books/Ada Lane - Atlas R2.md"
    assert backfill == {}


def test_match_backfills_single_candidate(sheet_vault, vault_dir):
    _row(vault_dir, "Acme - Dune", "author: Acme\ntitle: Dune\nstatus: Wishlist\n")
    s = sheets.get_schema(sheet_vault, "books")
    rel, backfill = sheets.match_row(
        sheet_vault, s, {"author": "Acme", "title": "Dune", "isbn": "R9"})
    assert rel == "Reading/Books/Acme - Dune.md"
    assert backfill == {"isbn": "R9"}


def test_match_new_edition_creates(sheet_vault, vault_dir):
    _row(vault_dir, "Acme - Dune R1",
         "author: Acme\ntitle: Dune\nisbn: R1\nstatus: Wishlist\n")
    s = sheets.get_schema(sheet_vault, "books")
    rel, _ = sheets.match_row(
        sheet_vault, s, {"author": "Acme", "title": "Dune", "isbn": "R2"})
    assert rel is None  # different edition -> new row


def test_match_ambiguous_errors_with_candidates(sheet_vault, vault_dir):
    _row(vault_dir, "Acme - Dune R1",
         "author: Acme\ntitle: Dune\nisbn: R1\nstatus: Wishlist\n")
    _row(vault_dir, "Acme - Dune R2",
         "author: Acme\ntitle: Dune\nisbn: R2\nstatus: Wishlist\n")
    s = sheets.get_schema(sheet_vault, "books")
    with pytest.raises(SheetError, match="R1"):
        sheets.match_row(sheet_vault, s, {"author": "Acme", "title": "Dune"})


def test_match_link_normalized(sheet_vault, vault_dir):
    _row(vault_dir, "Beta - Maps",
         "author: Beta\ntitle: Maps\nstatus: Wishlist\n"
         "link: https://books.beta.com/x?utm_source=a\n")
    s = sheets.get_schema(sheet_vault, "books")
    rel, _ = sheets.match_row(sheet_vault, s, {
        "author": "Beta", "title": "Maps",
        "link": "HTTPS://BOOKS.BETA.COM/x/"})
    assert rel == "Reading/Books/Beta - Maps.md"


def test_upsert_creates_with_log(sheet_vault):
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "Nova", "title": "Maps", "status": "Wishlist"},
                        agent="cowork")
    assert out["result"] == "created"
    text = sheet_vault.read(out["path"])
    assert "author: Nova" in text and "## Log" in text
    assert "status: (new) → Wishlist (agent: cowork)" in text
    assert "agent: cowork" in text and "created:" in text


def test_upsert_patch_preserves_untouched_bytes(sheet_vault, vault_dir):
    p = _row(vault_dir, "Nova - Maps",
             "author: Nova\ntitle: Maps\nstatus: Wishlist\n"
             "shelf: Hallway   # by the door\n",
             body="Story para.\n\n## Log\n- 2026-07-10 status: (new) → Wishlist (agent: claude)\n")
    before = p.read_text(encoding="utf-8")
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "Nova", "title": "Maps", "status": "Reading",
                         "date_started": "2026-07-11"})
    assert out["result"] == "updated"
    assert out["changed"]["status"] == {"from": "Wishlist", "to": "Reading"}
    after = p.read_text(encoding="utf-8")
    assert "shelf: Hallway   # by the door" in after   # untouched line intact
    assert "date_started: 2026-07-11" in after             # new field appended
    assert "Story para.\n" in after                        # body intact
    assert after.count("## Log") == 1
    assert "status: Wishlist → Reading" in after


def test_upsert_noop_does_not_touch_file(sheet_vault, vault_dir):
    p = _row(vault_dir, "Nova - Maps",
             "author: Nova\ntitle: Maps\nstatus: Wishlist\n")
    mtime = p.stat().st_mtime_ns
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "Nova", "title": "Maps", "status": "Wishlist"})
    assert out["result"] == "updated" and out["changed"] == {}
    assert p.stat().st_mtime_ns == mtime


def test_upsert_refuses_undeclared_and_unknown_sheet(sheet_vault):
    with pytest.raises(SheetError, match="lender"):
        sheets.upsert(sheet_vault, "books",
                      {"author": "N", "title": "R", "status": "Wishlist",
                       "lender": "Bob"})
    with pytest.raises(SheetError, match="Unknown sheet"):
        sheets.upsert(sheet_vault, "subscriptions", {"author": "N"})


def test_raw_write_still_confirm_gated(sheet_vault):
    from tesseract_mcp.vault import VaultError
    with pytest.raises(VaultError, match="outside Claude/"):
        sheet_vault.write("Reading/Books/Sneak.md", "hi")


def test_filename_collision_gets_suffix(sheet_vault, vault_dir):
    _row(vault_dir, "Nova - Maps",
         "author: Nova\ntitle: Maps\nisbn: R1\nstatus: Wishlist\n")
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "Nova", "title": "Maps", "isbn": "R2",
                         "status": "Wishlist"})
    assert out["result"] == "created"
    assert out["path"].endswith("Nova - Maps 2.md")


@pytest.fixture
def populated(sheet_vault, vault_dir):
    _row(vault_dir, "A - R1", "author: A\ntitle: R1\nstatus: Wishlist\n")
    _row(vault_dir, "B - R2",
         "author: B\ntitle: R2\nstatus: Reading\nreturn_by: 2026-07-01\n")
    _row(vault_dir, "C - R3",
         "author: C\ntitle: R3\nstatus: Abandoned\nreturn_by: 2026-07-05\n")
    return sheet_vault


def test_query_due_back(populated):
    rows = sheets.query(populated, "books", {
        "return_by": {"lte": "2026-07-11"},
        "status": {"nin": ["Abandoned", "Lost", "Lent"]},
    })
    assert [r["author"] for r in rows] == ["B"]


def test_query_ops_and_sort(populated):
    assert len(sheets.query(populated, "books", {"status": {"eq": "Wishlist"}})) == 1
    assert len(sheets.query(populated, "books",
                            {"return_by": {"missing": True}})) == 1
    rows = sheets.query(populated, "books", {},
                        sort={"by": "return_by", "dir": "desc"})
    assert rows[0]["author"] == "C" and rows[-1]["author"] == "A"


def test_query_rejects_bad_op_and_untyped_ordering(populated):
    with pytest.raises(SheetError, match="Unknown operator"):
        sheets.query(populated, "books", {"status": {"like": "x"}})
    with pytest.raises(SheetError, match="ordering"):
        sheets.query(populated, "books", {"author": {"lt": "M"}})


def test_query_excludes_schema_and_respects_limit(populated):
    rows = sheets.query(populated, "books", {}, limit=2)
    assert len(rows) == 2
    assert all(not r["path"].endswith("_schema.md") for r in rows)


def test_schema_info_lists_and_details(populated):
    listing = sheets.schema_info(populated)
    assert listing["books"]["rows"] == 3
    detail = sheets.schema_info(populated, "books")
    assert detail["columns"]["status"]["values"][0] == "Wishlist"
    assert "Never delete rows" in detail["instructions"]


def test_check_reports_drift_and_dupes(sheet_vault, vault_dir, capsys):
    _row(vault_dir, "Ok - Row", "author: Ok\ntitle: Row\nstatus: Wishlist\n")
    _row(vault_dir, "Bad - Row",
         "author: Bad\ntitle: Row\nstage: reading\nstatus: Wishlist\n")
    _row(vault_dir, "Dup - A", "author: Dup\ntitle: A\nstatus: Wishlist\n")
    _row(vault_dir, "Dup - A2", "author: Dup\ntitle: A\nstatus: Wishlist\n")
    rc = sheets.check(sheet_vault)
    out = capsys.readouterr().out
    assert rc == 1
    assert "stage" in out and "Dup" in out and '"clean": false' in out


def test_check_clean_vault_exits_zero(sheet_vault, vault_dir, capsys):
    _row(vault_dir, "Ok - Row", "author: Ok\ntitle: Row\nstatus: Wishlist\n")
    assert sheets.check(sheet_vault) == 0


# ---------------------------------------------------------------------------
# Review fix wave: Critical 1 — _patch_lines must not orphan continuation
# lines of a block-style value (e.g. tags) it is replacing.
# ---------------------------------------------------------------------------

def test_patch_lines_consumes_continuation_of_replaced_key():
    fm_lines = [
        "author: Nova",
        "title: Maps",
        "status: Wishlist",
        "tags:",
        "  - old",
        "  - stale",
    ]
    out = sheets._patch_lines(fm_lines, {"tags": ["new", "shiny"]})
    text = "\n".join(out)
    assert "- old" not in text
    assert "- stale" not in text
    parsed = yaml.safe_load(text)
    assert parsed["tags"] == ["new", "shiny"]
    assert parsed["status"] == "Wishlist"


def test_upsert_patch_round_trips_block_style_tags(sheet_vault, vault_dir):
    p = _row(vault_dir, "Nova - Maps",
             "author: Nova\ntitle: Maps\nstatus: Wishlist\n"
             "tags:\n  - old\n  - stale\n")
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "Nova", "title": "Maps", "status": "Reading",
                         "tags": ["new", "shiny"]})
    assert out["result"] == "updated"
    after = p.read_text(encoding="utf-8")
    parsed = parse_frontmatter(after)
    assert parsed["tags"] == ["new", "shiny"]
    assert parsed["status"] == "Reading"
    assert parsed["author"] == "Nova"  # untouched fields survived the patch


# ---------------------------------------------------------------------------
# Review fix wave: Critical 2 — Claude/ subtree can never register a sheet;
# duplicate sheet names must raise, not silently last-write-wins.
# ---------------------------------------------------------------------------

def test_discover_sheets_ignores_claude_planted_schema(vault_dir):
    # "Books" (real, top-level) sorts alphabetically BEFORE "Claude/..."
    # ('B' < 'C'), so rglob visits the real folder first and the Claude-planted
    # duplicate is processed second — the exact ordering a naive last-write-wins
    # registry would let a Claude-planted schema shadow. Regressing to that
    # sort-order-dependent behavior is the bug this test pins.
    real = vault_dir / "Books"
    real.mkdir()
    (real / "_schema.md").write_text(BOOKS_SCHEMA, encoding="utf-8")
    claude_sheet = vault_dir / "Claude" / "Fake"
    claude_sheet.mkdir(parents=True)
    (claude_sheet / "_schema.md").write_text(
        "---\nsheet: books\nfilename: \"{x}\"\nkey: [x]\ncolumns:\n"
        "  x: {type: string}\n---\n",
        encoding="utf-8",
    )
    v = Vault(vault_dir)
    # The real sheet must win — a Claude-planted schema must never shadow it,
    # even when it would sort later and "win" a naive last-write-wins registry.
    assert sheets.discover_sheets(v) == {"books": "Books"}


def test_discover_sheets_raises_on_duplicate_names(sheet_vault, vault_dir):
    other = vault_dir / "Other Folder"
    other.mkdir()
    (other / "_schema.md").write_text(
        "---\nsheet: books\nfilename: \"{x}\"\nkey: [x]\ncolumns:\n"
        "  x: {type: string}\n---\n",
        encoding="utf-8",
    )
    with pytest.raises(SheetError, match="Duplicate sheet name"):
        sheets.discover_sheets(sheet_vault)


# ---------------------------------------------------------------------------
# Review fix wave: Critical 3 — dates must normalize to isoformat strings
# before any comparison (changed-calc and _matches), so unquoted YAML dates
# don't cause false "changed" churn or missed eq/query hits.
# ---------------------------------------------------------------------------

def test_upsert_noop_with_unquoted_date_field(sheet_vault, vault_dir):
    p = _row(vault_dir, "Nova - Maps",
             "author: Nova\ntitle: Maps\nstatus: Reading\n"
             "date_started: 2026-07-11\n")
    mtime = p.stat().st_mtime_ns
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "Nova", "title": "Maps", "status": "Reading",
                         "date_started": "2026-07-11"})
    assert out["result"] == "updated"
    assert out["changed"] == {}
    assert p.stat().st_mtime_ns == mtime


def test_query_eq_matches_unquoted_date(sheet_vault, vault_dir):
    _row(vault_dir, "Nova - Maps",
         "author: Nova\ntitle: Maps\nstatus: Reading\n"
         "date_started: 2026-07-11\n")
    rows = sheets.query(sheet_vault, "books",
                        {"date_started": {"eq": "2026-07-11"}})
    assert len(rows) == 1
    assert rows[0]["author"] == "Nova"


# ---------------------------------------------------------------------------
# Review fix wave: Important 4 — one malformed _schema.md must not brick
# every sheet tool; bad folders are skipped and surfaced in schema_info.
# ---------------------------------------------------------------------------

def test_bad_schema_in_one_folder_does_not_brick_others(sheet_vault, vault_dir):
    bad_folder = vault_dir / "Reading" / "Bad"
    bad_folder.mkdir()
    (bad_folder / "_schema.md").write_text(
        "---\nsheet: broken\nfilename: \"{x}\"\nkey: [x]\ncolumns:\n"
        "  x: {type: alien}\n---\n",
        encoding="utf-8",
    )
    assert sheets.discover_sheets(sheet_vault) == {"books": "Reading/Books"}
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "Nova", "title": "Maps", "status": "Wishlist"})
    assert out["result"] == "created"
    listing = sheets.schema_info(sheet_vault)
    assert "books" in listing
    assert "invalid" in listing
    assert listing["invalid"][0]["folder"] == "Reading/Bad"


# ---------------------------------------------------------------------------
# Review fix wave: Important 6 — created is server-stamped on create only;
# a caller-supplied created/agent field must not leak through on update.
# ---------------------------------------------------------------------------

def test_upsert_update_ignores_caller_supplied_created(sheet_vault, vault_dir):
    p = _row(vault_dir, "Nova - Maps",
             "author: Nova\ntitle: Maps\nstatus: Wishlist\n"
             "created: '2020-01-01 00:00'\n")
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "Nova", "title": "Maps", "status": "Reading",
                         "created": "2099-01-01 00:00"})
    assert "created" not in out["changed"]
    after = p.read_text(encoding="utf-8")
    assert "2020-01-01" in after
    assert "2099-01-01" not in after


def test_upsert_update_caller_supplied_agent_field_does_not_leak_to_changed(
    sheet_vault, vault_dir
):
    _row(vault_dir, "Nova - Maps",
         "author: Nova\ntitle: Maps\nstatus: Wishlist\nagent: claude\n")
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "Nova", "title": "Maps", "status": "Reading",
                         "agent": "sneaky"},
                        agent="cowork")
    assert "agent" not in out["changed"]
    after = sheet_vault.read(out["path"])
    assert "agent: cowork" in after
    assert "sneaky" not in after


# ---------------------------------------------------------------------------
# Review fix wave: Important 7 — url columns must reject arbitrary prose.
# ---------------------------------------------------------------------------

def test_url_rejects_prose(sheet_vault):
    s = sheets.get_schema(sheet_vault, "books")
    with pytest.raises(SheetError, match="URL"):
        sheets.validate_fields(
            s, {**VALID, "link": "Borrow it from the library, ask for Jane"},
            require_required=True,
        )


# ---------------------------------------------------------------------------
# Review fix wave: Important 9 — body may only be supplied on create; an
# update path must reject it rather than silently dropping it.
# ---------------------------------------------------------------------------

def test_upsert_update_rejects_body(sheet_vault, vault_dir):
    _row(vault_dir, "Nova - Maps", "author: Nova\ntitle: Maps\nstatus: Wishlist\n")
    with pytest.raises(SheetError, match="body"):
        sheets.upsert(sheet_vault, "books",
                      {"author": "Nova", "title": "Maps", "status": "Reading"},
                      body="New story paragraph.")


# ---------------------------------------------------------------------------
# Review fix wave: Important 10 — '## Log' heading match must be
# line-anchored (not substring, so "## Logistics" is never mistaken for
# it), and the line must land at the end of the actual Log section, not
# unconditionally at the end of the body.
# ---------------------------------------------------------------------------

def test_upsert_log_line_lands_under_log_section_before_later_sections(
    sheet_vault, vault_dir
):
    p = _row(vault_dir, "Nova - Maps",
             "author: Nova\ntitle: Maps\nstatus: Wishlist\n",
             body="Story.\n\n## Log\n"
                  "- 2026-07-10 status: (new) → Wishlist (agent: claude)\n\n"
                  "## Notes\nSome notes here.\n")
    sheets.upsert(sheet_vault, "books",
                 {"author": "Nova", "title": "Maps", "status": "Reading"})
    after = p.read_text(encoding="utf-8")
    log_idx = after.index("## Log")
    notes_idx = after.index("## Notes")
    new_line_idx = after.index("Wishlist → Reading")
    assert log_idx < new_line_idx < notes_idx


def test_upsert_log_heading_not_confused_with_logistics(sheet_vault, vault_dir):
    p = _row(vault_dir, "Nova - Maps",
             "author: Nova\ntitle: Maps\nstatus: Wishlist\n",
             body="Intro.\n\n## Logistics\nAddress and travel details.\n")
    sheets.upsert(sheet_vault, "books",
                 {"author": "Nova", "title": "Maps", "status": "Reading"})
    after = p.read_text(encoding="utf-8")
    assert after.count("## Log") == 2          # "## Logistics" + new "## Log"
    assert "## Logistics\nAddress and travel details." in after
    logistics_idx = after.index("## Logistics")
    new_log_idx = after.rindex("## Log")
    assert new_log_idx > logistics_idx
    assert "Wishlist → Reading" in after


# ---------------------------------------------------------------------------
# Review fix wave: Important 11 — spec-promised quarantine tests that were
# missing: (a) agent _schema.md write outside Claude/ blocked, (b) filename
# rendering cannot escape the sheet folder, (c) Claude-planted schema
# ignored (covered above by test_discover_sheets_ignores_claude_planted_schema,
# repeated here against the raw write path per the finding).
# ---------------------------------------------------------------------------

def test_schema_md_write_outside_claude_blocked(sheet_vault):
    with pytest.raises(VaultError, match="outside Claude/"):
        sheet_vault.write("Projects/_schema.md", "sheet: evil\n")


def test_upsert_filename_cannot_escape_sheet_folder(sheet_vault, vault_dir):
    out = sheets.upsert(sheet_vault, "books",
                        {"author": "../../evil", "title": "x", "status": "Wishlist"})
    assert out["result"] == "created"
    assert out["path"].startswith("Reading/Books/")
    remainder = out["path"][len("Reading/Books/"):]
    # Sanitized to a flat filename — no directory separator survives, so the
    # path can't escape the sheet folder no matter what the caller supplies.
    assert "/" not in remainder and "\\" not in remainder
    assert not (vault_dir / "evil").exists()


def test_sheet_name_path_escape_attempt_is_unknown_sheet(sheet_vault):
    # The sheet name maps to a folder server-side via the registry — it is
    # never used as a raw path — so a traversal attempt just fails to match
    # any registered sheet rather than escaping anywhere.
    with pytest.raises(SheetError, match="Unknown sheet"):
        sheets.upsert(sheet_vault, "../../Claude/Evil", {"author": "x"})


def test_claude_planted_schema_ignored_by_get_schema(vault_dir):
    # Same sort-order trap as test_discover_sheets_ignores_claude_planted_schema:
    # "Books" sorts before "Claude/Sneaky", so the Claude-planted
    # duplicate is processed second and would shadow the real folder under a
    # naive last-write-wins registry.
    real = vault_dir / "Books"
    real.mkdir()
    (real / "_schema.md").write_text(BOOKS_SCHEMA, encoding="utf-8")
    claude_sheet = vault_dir / "Claude" / "Sneaky"
    claude_sheet.mkdir(parents=True)
    (claude_sheet / "_schema.md").write_text(
        "---\nsheet: books\nfilename: \"{x}\"\nkey: [x]\ncolumns:\n"
        "  x: {type: string}\n---\n",
        encoding="utf-8",
    )
    v = Vault(vault_dir)
    # get_schema must still resolve the real, human-blessed sheet.
    assert sheets.get_schema(v, "books").folder == "Books"


def test_check_accepts_unquoted_yaml_dates(sheet_vault, vault_dir):
    # yaml parses unquoted dates to datetime.date; validation must accept
    # them - real Obsidian rows are written unquoted (2026-07-11 migration).
    _row(vault_dir, "Dated - Row",
         "author: Dated\ntitle: Row\nstatus: Reading\ndate_started: 2026-04-20\n")
    assert sheets.check(sheet_vault) == 0


def test_validate_treats_null_optional_as_absent(sheet_vault, vault_dir):
    # 'return_by:' with no value parses to None - absent, not invalid.
    _row(vault_dir, "Nully - Row",
         "author: Nully\ntitle: Row\nstatus: Wishlist\nreturn_by:\n")
    assert sheets.check(sheet_vault) == 0


def test_validate_null_required_still_missing(sheet_vault):
    s = sheets.get_schema(sheet_vault, "books")
    with pytest.raises(sheets.SheetError, match="author"):
        sheets.validate_fields(s, {"author": None, "title": "R",
                                   "status": "Wishlist"}, require_required=True)
