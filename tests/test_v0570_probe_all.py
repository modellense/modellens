# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.57.0: Probe all parts. Pure reads; no request is sent."""
from __future__ import annotations

import pytest

from modellens import keys, plugin_api, probeall
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

E = Evidence
KEY = "sk-v0570-0123456789abcdefghij"          # no vendor shape: belongs to measured hosts (Q1)
ANT = "sk-ant-api03-" + "a" * 40               # anthropic shape


def keyed_ev(model):
    return [E(field="identity.name", value=model, confidence=0.9, source="endpoint:response.model"),
            E(field="deployment.models_endpoint", value=True, confidence=0.9, source="endpoint:GET /models")]


def keyless_ev(model):
    return [E(field="deployment.available_models", value=[model], confidence=0.9, source="keyless:GET /models"),
            E(field="deployment.recon", value="keyless", confidence=0.9, source="keyless:recon")]


def auth_none_ev(model):
    return keyed_ev(model) + [E(field="deployment.auth_header_used", value="none", confidence=0.9,
                                source="endpoint:auth_header")]


def imported_ev(model):
    return [E(field="deployment.available_models", value=[model], confidence=0.4, source="aimap:scan")]


def save(lens, ev, location, model, style="openai"):
    return lens.store.save(build_profile(Target(kind="endpoint", location=location, model_hint=model,
                                                api_style=style), ev))


@pytest.fixture
def lens(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield lens
    lens.close()


def seed(lens):
    save(lens, keyed_ev("m1"), "https://a.example.com/v1", "m1")
    save(lens, keyed_ev("m2"), "https://a.example.com/v1", "m2")
    save(lens, keyed_ev("m3"), "https://b.example.com/v1", "m3")
    save(lens, keyed_ev("claude-x"), "https://api.anthropic.com/v1", "claude-x", "anthropic")
    save(lens, keyless_ev("k1"), "https://c.example.com/v1", "k1")
    save(lens, auth_none_ev("n1"), "https://d.example.com/v1", "n1")
    save(lens, imported_ev("i1"), "https://e.example.com/v1", "i1")


def lines_of(doc, kind):
    return [ln for p in doc["parts"] if p["kind"] == kind for ln in p["lines"]]


def test_at1_anonymous_only_without_switch_or_key(lens):
    seed(lens)
    for keyed, key in ((False, KEY), (True, ""), (False, "")):
        d = probeall.build(lens, keyed=keyed, key=key)
        assert all(p["kind"] == "anonymous" for p in d["parts"])
        assert d["skipped"]["imported"] == 1
        assert len(lines_of(d, "anonymous")) == 6
        assert d["keyed"] is False


ALL = ("https://a.example.com:443", "https://api.anthropic.com:443", "https://b.example.com:443")


def test_at1_keyed_parts_one_origin_each_and_never_keyless_or_auth_none(lens):
    seed(lens)
    for h in ALL + ("https://c.example.com:443", "https://d.example.com:443"):   # v0.60.0: a tick is a stored binding
        keys.bind(h)
    d = probeall.build(lens, keyed=True, key=KEY)
    keyed = [p for p in d["parts"] if p["kind"] == "keyed"]
    assert sorted(p["origin"] for p in keyed) == ["https://a.example.com:443", "https://api.anthropic.com:443",
                                                   "https://b.example.com:443"]
    for p in keyed:
        assert all(ln.split()[0].startswith(p["origin"].rsplit(":", 1)[0]) for ln in p["lines"])
    anon = lines_of(d, "anonymous")
    assert "https://c.example.com/v1 k1" in anon and "https://d.example.com/v1 n1" in anon
    assert not any("c.example.com" in ln or "d.example.com" in ln for ln in lines_of(d, "keyed"))
    assert [p["kind"] for p in d["parts"]][0] == "anonymous"          # anonymous parts first


def test_at1_vendor_key_goes_only_to_its_vendor(lens):
    seed(lens)
    d = probeall.build(lens, keyed=True, key=ANT, hosts=ALL)
    keyed = [p for p in d["parts"] if p["kind"] == "keyed"]
    assert [p["origin"] for p in keyed] == ["https://api.anthropic.com:443"] and keyed[0]["style"] == "anthropic"
    assert d["key_vendor"] == "anthropic" and d["key_elsewhere"] == 3
    assert "https://a.example.com/v1 m1" in lines_of(d, "anonymous")


def test_at1_duplicates_and_cuts(lens):
    for i in range(300):
        save(lens, keyless_ev(f"m{i}"), "https://big.example.com/v1", f"m{i}")
    save(lens, keyless_ev("m0"), "https://BIG.example.com:443/v1/", "m0")         # same location_key + model
    d = probeall.build(lens, keyed=False, key="")
    assert d["skipped"]["duplicate"] == 1
    assert [p["count"] for p in d["parts"]] == [256, 44]
    assert all(len(probeall.text(p).encode()) <= probeall.MAX_BYTES for p in d["parts"])


def test_at1_url_only_line_when_no_model_and_digest_changes(lens):
    save(lens, keyless_ev("x"), "https://u.example.com/v1", None)
    d1 = probeall.build(lens, keyed=False, key="")
    assert lines_of(d1, "anonymous") == ["https://u.example.com/v1"] and d1["parts"][0]["with_model"] == 0
    save(lens, keyless_ev("y"), "https://v.example.com/v1", "y")
    assert probeall.build(lens, keyed=False, key="")["digest"] != d1["digest"]


def test_at1_family_style_with_nothing_to_send_is_skipped(lens):
    save(lens, keyless_ev("g"), "https://gen.example.com/v1beta", "g", "gemini")
    d = probeall.build(lens, keyed=False, key="")
    assert d["skipped"]["nothing_keyless"] + sum(p["count"] for p in d["parts"]) == 1


def test_at1_plugin_api_reads_env_key_and_never_returns_it(lens, monkeypatch):
    seed(lens)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    d = plugin_api.probe_all(lens, keyed=True, hosts=ALL)
    assert d["key_set"] is True and KEY not in repr(d)
    s = probeall.summary(d)
    assert all("lines" not in p for p in s["parts"]) and s["digest"] == d["digest"]


def test_m1_key_only_to_ticked_hosts_measured_with_a_key(lens):
    seed(lens)
    save(lens, [E(field="deployment.available_models", value=["q"], confidence=0.6, source="listing:openrouter")],
         "https://f.example.com/v1", "q")                         # never measured with a key
    d = probeall.build(lens, keyed=True, key=KEY)
    assert not [p for p in d["parts"] if p["kind"] == "keyed"]     # nothing ticked: anonymous only
    assert [h["origin"] for h in d["key_hosts"]] == list(ALL)      # f, c (keyless) and d (auth none) are no candidates
    keys.bind("https://b.example.com:443")                         # v0.60.0: the tick is stored (`mll keys bind`)
    keys.bind("https://f.example.com:443")
    d2 = probeall.build(lens, keyed=True, key=KEY)
    assert [p["origin"] for p in d2["parts"] if p["kind"] == "keyed"] == ["https://b.example.com:443"]
    assert d2["hosts"] == ["https://b.example.com:443"] and d2["digest"] != d["digest"]


def test_review_m1_a_line_the_cli_refuses_is_skipped_never_breaks_a_part(lens):
    seed(lens)
    save(lens, keyless_ev("m 1"), "https://f.example.com/v1", "m 1")            # a model with a space: 3 fields
    save(lens, keyless_ev("m 2"), "https://g.example.com/v1", "m 2")  # a non-breaking space
    doc = probeall.build(lens, keyed=False)
    lines = [ln for p in doc["parts"] for ln in p["lines"]]
    assert not any("f.example.com" in ln or "g.example.com" in ln for ln in lines)
    assert doc["skipped"]["unclean"] == 2
    for p in doc["parts"]:
        assert plugin_api.targets_check(probeall.text(p))["ok"], p
