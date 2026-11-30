"""The sync-server recipe in server/: credentials must be set, images pinned,
admin endpoints closed at the proxy."""

import re
from pathlib import Path

import pytest
import yaml

SERVER = Path(__file__).resolve().parent.parent / "server"

pytestmark = pytest.mark.skipif(not SERVER.is_dir(), reason="server/ is not in the source archive; run these tests from a git checkout")


def _compose():
    return yaml.safe_load((SERVER / "docker-compose.yml").read_text(encoding="utf-8"))


def _env(service):
    return dict(e.split("=", 1) for e in _compose()["services"][service]["environment"])


def test_compose_refuses_to_start_without_credentials():
    couch = _env("couchdb")
    for key in ("COUCHDB_USER", "COUCHDB_PASSWORD"):
        assert re.fullmatch(rf"\$\{{{key}:\?[^}}]+\}}", couch[key]), couch[key]
    assert _env("duckdns")["TOKEN"].startswith("${DUCKDNS_TOKEN:?")


def test_env_example_ships_no_usable_password_or_token():
    values = dict(
        line.split("=", 1)
        for line in (SERVER / ".env.example").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    )
    assert values["COUCHDB_PASSWORD"] == ""
    assert values["COUCHDB_USER"] == ""
    assert values["DUCKDNS_TOKEN"] == ""


def test_every_image_is_pinned_by_digest():
    for name, service in _compose()["services"].items():
        assert re.search(r"@sha256:[0-9a-f]{64}$", service["image"]), name


def test_couchdb_is_only_published_on_loopback():
    for port in _compose()["services"]["couchdb"].get("ports", []):
        assert port.startswith("127.0.0.1:"), port


def test_proxy_answers_403_for_server_admin_paths():
    caddy = (SERVER / "Caddyfile").read_text(encoding="utf-8")
    match = re.search(r"@admin path (.+)", caddy)
    assert match, "Caddyfile has no @admin matcher"
    matcher = match.group(1).split()
    for path in ("/_utils", "/_utils/*", "/_node", "/_node/*", "/_config/*", "/_all_dbs",
                 "/_all_dbs/*"):
        assert path in matcher
    assert "respond @admin 403" in caddy
