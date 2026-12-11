# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.60.0: `mll endpoints add` saves endpoints you probed to $MODELLENS_HOME/endpoints.yaml (appended,
atomic, validated; never the shipped file, never a key), so `mll probe NAME` survives losing modellens.db."""
from __future__ import annotations

import json
import os

import pytest
from click.testing import CliRunner

from modellens import cli, endpoints
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

LOCAL = "http://127.0.0.1:8765/v1"
REMOTE = "https://llm.example-corp.test/v1"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)


def run(tmp_path, args):
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args])


def save(tmp_path, loc, style="openai", auth_none=False):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        ev = [Evidence(field="deployment.server", value="x", confidence=0.5, source="measure:x")]
        if auth_none:
            ev.append(Evidence(field="deployment.auth_header_used", value="none", confidence=0.9, source="probe:auth"))
        p = build_profile(Target(kind="endpoint", location=loc, model_hint="m", api_style=style), ev)
        lz.store.save(p)
        return p.id
    finally:
        lz.close()


def user_file(tmp_path):
    return tmp_path / "home" / "endpoints.yaml"


def test_add_one_creates_the_file_and_probe_name_resolves(tmp_path):
    r = run(tmp_path, ["endpoints", "add", "my-vllm", LOCAL, "--auth", "none"])
    assert r.exit_code == 0, r.output
    f = user_file(tmp_path)
    assert oct(f.stat().st_mode & 0o777) == "0o600"
    (e,) = [x for x in endpoints.load()[0] if x.origin == "user"]
    assert (e.name, e.base_url, e.api_style, e.auth, e.local) == ("my-vllm", LOCAL, "openai", "none", True)


def test_append_keeps_comments_and_entries_byte_for_byte(tmp_path):
    f = user_file(tmp_path)
    f.parent.mkdir(parents=True)
    old = ("# my notes: keep me\nversion: 1\nendpoints:\n  - name: first\n    base_url: 'https://a.example.test/v1'\n"
           "    api_style: openai\n    auth: bearer  # inline comment\n")
    f.write_text(old, encoding="utf-8")
    r = run(tmp_path, ["endpoints", "add", "second", REMOTE])
    assert r.exit_code == 0, r.output
    text = f.read_text(encoding="utf-8")
    assert text.startswith(old) and [e.name for e in endpoints.read_file(f)] == ["first", "second"]
    assert not [n for n in os.listdir(f.parent) if n.endswith(".tmp")]


def test_refusals_write_nothing(tmp_path):
    for args, word in ((["openai", REMOTE], "already known"),                       # a shipped name
                       (["x-y", "https://api.openai.com/v1"], "already names this URL"),
                       (["ok-name", "http://remote.example.test/v1"], "https"),
                       (["abcd", REMOTE], "hex"),
                       (["Bad", REMOTE], "name must be")):
        r = run(tmp_path, ["endpoints", "add", *args])
        assert r.exit_code == 1 and word in r.output, (args, r.output)
    r = run(tmp_path, ["endpoints", "add", "creds", "https://u:p@h.example.test/v1"])
    assert r.exit_code == 2 and "u:p" not in r.output
    r = run(tmp_path, ["endpoints", "add", "q", "https://h.example.test/v1?key=sk-abc"])
    assert r.exit_code == 2 and "sk-abc" not in r.output
    assert not user_file(tmp_path).exists()
    run(tmp_path, ["endpoints", "add", "one", REMOTE])
    r = run(tmp_path, ["endpoints", "add", "one", "https://other.example.test/v1"])
    assert r.exit_code == 1 and "already known" in r.output


def test_a_file_whose_list_is_not_last_is_refused(tmp_path):
    f = user_file(tmp_path)
    f.parent.mkdir(parents=True)
    f.write_text("endpoints: []\nversion: 1\n", encoding="utf-8")
    r = run(tmp_path, ["endpoints", "add", "two", REMOTE])
    assert r.exit_code == 1 and "by hand" in r.output
    assert f.read_text(encoding="utf-8") == "endpoints: []\nversion: 1\n"


def test_from_catalogue_fills_style_and_auth_and_drops_saved_rows(tmp_path):
    save(tmp_path, LOCAL, auth_none=True)
    save(tmp_path, "https://claude.example-corp.test", style="anthropic")
    save(tmp_path, "https://api.openai.com/v1")                              # named by a shipped entry: not offered
    r = run(tmp_path, ["endpoints", "add", "--from-catalogue", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    got = {e["base_url"]: e for e in json.loads(r.stdout)["added"]}
    assert set(got) == {LOCAL, "https://claude.example-corp.test"}
    assert got[LOCAL]["auth"] == "none" and got[LOCAL]["local"] and got[LOCAL]["name"] == "local-8765"
    assert got["https://claude.example-corp.test"]["api_style"] == "anthropic"
    assert got["https://claude.example-corp.test"]["auth"] == "x-api-key"
    assert not user_file(tmp_path).exists()
    r = run(tmp_path, ["endpoints", "add", "--from-catalogue"])
    assert r.exit_code == 0 and "saved to" in r.output, r.output
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        assert endpoints.unnamed_in(lz.store) == []
    finally:
        lz.close()
    r = run(tmp_path, ["endpoints", "add", "--from-catalogue"])
    assert r.exit_code == 0 and "nothing to add" in r.output


def test_suggest_name():
    assert endpoints.suggest_name("https://api.kilo.ai/v1", set()) == "kilo"
    assert endpoints.suggest_name("https://api.kilo.ai/v1", {"kilo"}) == "kilo-2"
    assert endpoints.suggest_name("http://localhost:11434", set()) == "local-11434"
    assert endpoints.suggest_name("https://cafe.example.test", set()) == "cafe-example"


def test_recheck2_m1_style_and_auth_from_the_stored_profile_whatever_its_model(tmp_path):
    save(tmp_path, "https://ol.example-corp.test", style="ollama", auth_none=True)     # stored with model_hint "m"
    r = run(tmp_path, ["endpoints", "add", "my-ol", "https://ol.example-corp.test", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    (e,) = json.loads(r.stdout)["added"]
    assert (e["api_style"], e["auth"]) == ("ollama", "none")


def test_recheck2_m1_yaml_words_stay_names(tmp_path):
    for n in ("no", "on", "null", "yes"):
        r = run(tmp_path, ["endpoints", "add", n, f"https://{n}x.example.test/v1"])
        assert r.exit_code == 0, (n, r.output)
    assert [e.name for e in endpoints.read_file(user_file(tmp_path))] == ["no", "on", "null", "yes"]


def test_recheck2_m2_m4_never_the_shipped_file_or_through_a_link(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "endpoints.yaml").symlink_to(tmp_path / "elsewhere.yaml")
    r = run(tmp_path, ["endpoints", "add", "one", REMOTE])
    assert r.exit_code == 1 and "symbolic link" in r.output and not (tmp_path / "elsewhere.yaml").exists()
    monkeypatch.setenv("MODELLENS_HOME", str(endpoints.FILE.parent))
    before = endpoints.FILE.read_bytes()
    with pytest.raises(ValueError, match="shipped endpoints file"):
        endpoints.add([{"name": "zz-one", "base_url": REMOTE, "api_style": "openai", "auth": "bearer"}])
    assert endpoints.FILE.read_bytes() == before
