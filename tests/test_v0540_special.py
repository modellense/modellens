# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.54.0 (core part): one rule set of a saved model's special categories (`modellens.special`,
`plugin_api.special_categories`) and the per-endpoint saved counts (`plugin_api.endpoint_saved_counts`). Pure; no
network, no store."""
from __future__ import annotations

from modellens import plugin_api, special
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target

URL = "https://gw.example/v1"
CTX = {"nokey": set(), "offers": {}}


def prof(ev, location=URL, model="a/b", kind="endpoint", style="openai"):
    return build_profile(Target(kind=kind, location=location, model_hint=model, api_style=style), ev)


def E(field, value, source, conf=0.9):
    return Evidence(field=field, value=value, confidence=conf, source=source)


def ids(p, ctx=CTX):
    return [c["id"] for c in special.categories(p, ctx)]


def test_order_and_reasons():
    p = prof([E("deployment.keyless_chat", {"outcome": "answered", "status": 200, "at": "2026-12-08T00:00:00Z",
                                            "served": None, "cost_zero": True}, "keyless:chat"),
              E("deployment.media_support", {"image-in": {"status": "supported"}}, "probe:media"),
              E("deployment.auth", "public listing", "keyless:auth")])
    got = special.categories(p, CTX)
    assert [c["id"] for c in got] == ["nokey_media", "nokey_chat", "nokey_listing", "free"]
    assert all(set(c) == {"id", "label", "reason", "source"} for c in got)
    assert got[1]["source"] == "keyless:chat" and "2026-12-08" in got[1]["reason"]


def test_refused_check_is_not_nokey_chat():
    p = prof([E("deployment.keyless_chat", {"outcome": "refused", "status": 401, "at": "2026-12-08T00:00:00Z"},
                "keyless:chat")])
    assert ids(p) == []


def test_documented_keyless_endpoint_and_offers():
    from modellens.detectors.endpoint import request_base
    p = prof([])
    base = request_base(URL, "openai")
    assert ids(p, {"nokey": {base}, "offers": {}}) == ["nokey_chat"]
    assert ids(p, {"nokey": set(), "offers": {(base, "a/b"): None}}) == ["free"]


def test_byok_cost_is_not_free():
    p = prof([E("deployment.reported_cost", {"replies": 1, "zero": True, "byok": True, "at": "x"}, "measure:cost")])
    assert ids(p) == []


def test_never_raises():
    class Junk:
        target = None
    assert special.categories(Junk(), CTX) == []
    assert plugin_api.special_categories(Junk()) == []
    assert plugin_api.endpoint_saved_counts([Junk(), None]) == {}


def test_plugin_api_reads_context(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    p = prof([E("deployment.auth", "public listing", "keyless:auth")])
    assert [c["id"] for c in plugin_api.special_categories(p)] == ["nokey_listing"]
    assert not (tmp_path / "home" / "free.sqlite").exists()


def test_saved_counts_by_location_key():
    ps = [prof([], "https://GW.example:443/v1/"), prof([], "https://gw.example/v1", model="c"),
          prof([], "http://127.0.0.1:8000/v1"), prof([], "/models/x", kind="file")]
    got = plugin_api.endpoint_saved_counts(ps)
    assert got == {plugin_api.location_key("https://gw.example/v1"): 2,
                   plugin_api.location_key("http://127.0.0.1:8000/v1"): 1}
