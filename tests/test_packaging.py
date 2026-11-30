"""Package metadata: dependency floors and what the source archive ships."""

import tomllib
from pathlib import Path

from packaging.requirements import Requirement

PYPROJECT = tomllib.loads(
    (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8")
)


def _requirement(name):
    reqs = [Requirement(r) for r in PYPROJECT["project"]["dependencies"]]
    return next(r for r in reqs if r.name == name)


def test_dependency_floors_exclude_versions_with_known_advisories():
    mcp = _requirement("mcp").specifier
    assert "1.29.9" not in mcp and "1.30.0" in mcp and "2.0.0" not in mcp
    st = _requirement("sentence-transformers").specifier
    assert "5.5.9" not in st and "5.6.0" in st


def test_sdist_ships_an_explicit_list_without_private_trees():
    include = PYPROJECT["tool"]["hatch"]["build"]["targets"]["sdist"]["only-include"]
    for needed in ("src", "tests", "vault", "vault-template", "skills", "scripts",
                   "docs/AGENT_INSTALL.md", "docs/ARCHITECTURE.md",
                   "docs/PLUGIN_LOCK.md", "LICENSE", "README.md"):
        assert needed in include
    for private in ("docs", "evals", "server", "AGENTS.md"):
        assert private not in include
