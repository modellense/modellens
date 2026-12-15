# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.61.0: a full chat URL is the endpoint its base names. `endpoint.base_key` is the one
key Saved endpoints, `mll endpoints add` and saved counts compare by; Probe all keeps a host's lines together and names its
hosts and the duplicates it skips. Pure reads and local writes; nothing is sent."""
from __future__ import annotations

import pytest

from modellens import endpoints, plugin_api, probeall, special
from modellens.detectors import endpoint as ep
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

BASE = "https://llm.example-corp.test/v1"
SPELLINGS = (BASE, BASE + "/", "https://llm.example-corp.test:443/v1/chat/completions", BASE + "/chat/completions/")


@pytest.fixture
def lens(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield lz
    lz.close()


def save(lens, location, model=None, style="openai"):
    p = build_profile(Target(kind="endpoint", location=location, model_hint=model, api_style=style),
                      [Evidence(field="deployment.recon", value="keyless", confidence=0.9, source="keyless:recon")])
    lens.store.save(p)
    return p.id


@pytest.mark.parametrize("url", SPELLINGS)
def test_at1_base_key_equates_the_spellings(url):
    assert ep.base_key(url, "openai") == ep.location_key(BASE) == plugin_api.endpoint_base_key(url)


def test_at1_base_key_is_style_free_and_keeps_other_paths():
    # review M1: one key whatever the caller knows of the style (an Anthropic-style proxy, a gemini profile)
    for style in (None, "openai", "anthropic", "gemini", "ollama"):
        assert ep.base_key("https://proxy.example.test/v1/messages", style) == "https://proxy.example.test/v1"
        assert ep.base_key(BASE + "/chat/completions", style) == ep.location_key(BASE)
    g = "https://g.example.test/v1beta/models/m:generateContent"
    assert ep.base_key(g, "gemini") == ep.base_key(g) == ep.location_key(g)
    assert ep.base_key(BASE + "/responses") == ep.location_key(BASE + "/responses")
    assert ep.base_key("not a url") is None and plugin_api.endpoint_base_key(object()) is None


def test_at1_add_refuses_a_chat_url_whose_base_is_named(lens):
    endpoints.add([{"name": "corp", "base_url": BASE, "api_style": "openai", "auth": "bearer"}])
    with pytest.raises(ValueError, match="already names this URL"):
        endpoints.add([{"name": "corp-2", "base_url": SPELLINGS[2], "api_style": "openai", "auth": "bearer"}])
    assert [e.name for e in endpoints.load()[0] if e.origin == "user"] == ["corp"]


def test_at1_unnamed_suggests_the_base_once(lens):
    save(lens, SPELLINGS[2], "m1")
    save(lens, BASE, "m2")
    rows = [r for r in endpoints.unnamed_in(lens.store) if "example-corp" in r["base_url"]]
    assert len(rows) == 1
    assert rows[0]["base_url"] in (BASE, "https://llm.example-corp.test:443/v1")      # never the chat URL
    assert rows[0]["location_key"] == ep.location_key(BASE) and rows[0]["problem"] is None
    counts = special.saved_counts([lens.store.get(r["id"]) for r in lens.store.list()])
    assert counts[ep.location_key(BASE)] == 2


def test_at2_probe_all_names_duplicates_and_hosts(lens):
    kept = save(lens, BASE)
    dup = save(lens, SPELLINGS[2])
    save(lens, "https://other.example-corp.test/v1", "m")            # the control host
    doc = probeall.build(lens, keyed=False, key="")
    assert doc["skipped"]["duplicate"] == 1
    assert len(doc["duplicates"]) == 1
    d = doc["duplicates"][0]
    assert {d["id"], d["kept"]} == {kept, dup} and d["model"] is None
    hosts = {h["host"]: h["lines"] for p in doc["parts"] for h in p["hosts"]}
    assert hosts == {"llm.example-corp.test": 1, "other.example-corp.test": 1}
    assert "duplicates" in probeall.summary(doc) and "lines" not in probeall.summary(doc)["parts"][0]


def test_at2_a_hosts_lines_stay_in_one_part(lens, monkeypatch):
    # review M2: a host whose group starts near the end of a part moves to the next part whole; only a host bigger
    # than a part is cut
    monkeypatch.setattr(probeall, "MAX_LINES", 5)
    for i in range(4):
        save(lens, "https://b.example-corp.test/v1", f"b{i}")
        save(lens, "https://a.example-corp.test/v1", f"a{i}")
    for i in range(7):
        save(lens, "https://c.example-corp.test/v1", f"c{i}")
    doc = probeall.build(lens, keyed=False, key="")
    where = {}
    for p in doc["parts"]:
        for h in p["hosts"]:
            where.setdefault(h["host"], []).append(p["n"])
    assert where["a.example-corp.test"] == [1] and where["b.example-corp.test"] == [2]
    assert where["c.example-corp.test"] == [3, 4]                       # 7 lines > 5: cut, and only this one
    lines = sorted(ln for p in doc["parts"] for ln in p["lines"])
    assert len(lines) == 15 and len(set(lines)) == 15


def test_at2_part_hosts_bracket_ipv6_and_drop_default_ports():
    # an IPv6 host reads as one in the Hosts column
    rows = probeall._part_hosts(["http://[::1]:8080/v1 m", "https://[2001:db8::1]/v1", "https://a.example.test:8443/v1",
                                 "https://a.example.test/v1 m", "https://a.example.test/v1"])
    assert rows == [{"host": "a.example.test", "lines": 2}, {"host": "[2001:db8::1]", "lines": 1},
                    {"host": "[::1]:8080", "lines": 1}, {"host": "a.example.test:8443", "lines": 1}]
