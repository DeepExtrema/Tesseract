"""CI workflows: actions pinned to commits, no token left in .git/config."""

import re
from pathlib import Path

import pytest
import yaml

WORKFLOW_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"
WORKFLOWS = sorted(WORKFLOW_DIR.glob("*.yml"))

pytestmark = pytest.mark.skipif(not WORKFLOW_DIR.is_dir(), reason=".github/ is not in the source archive; run these tests from a git checkout")


def _steps():
    for wf in WORKFLOWS:
        for job in yaml.safe_load(wf.read_text(encoding="utf-8"))["jobs"].values():
            for step in job["steps"]:
                yield wf.name, step


def test_every_action_is_pinned_to_a_full_commit_sha():
    uses = [(name, s["uses"]) for name, s in _steps() if "uses" in s]
    assert uses
    for name, ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), (name, ref)


def test_every_checkout_drops_the_token():
    checkouts = [(name, s) for name, s in _steps()
                 if s.get("uses", "").startswith("actions/checkout@")]
    assert len(checkouts) == len(WORKFLOWS)
    for name, step in checkouts:
        assert step.get("with", {}).get("persist-credentials") is False, name
