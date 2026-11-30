"""Reporters get a private channel and are told what to redact."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(
    not (ROOT / ".github").is_dir(), reason="SECURITY.md and .github/ are not in the source archive; run these tests from a git checkout")


def test_security_policy_offers_private_reporting():
    policy = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "Report a vulnerability" in policy


def test_bug_template_asks_to_redact_paths_and_note_titles():
    template = yaml.safe_load(
        (ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml").read_text(encoding="utf-8")
    )
    what = next(f for f in template["body"] if f.get("id") == "what")
    hint = what["attributes"]["description"]
    assert "paths" in hint and "note titles" in hint
