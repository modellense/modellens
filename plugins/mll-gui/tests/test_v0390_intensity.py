# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.39.0 (plan): the probe intensity on every route that
plans a probe. A probe plan's reply names its intensity (the value sent, else the CLI default 0); Probe all takes an
optional `intensity` and puts it on every part. Recorder in place of the subprocess layer; nothing is sent."""
import pytest

import gfix
from test_v070 import list_capture, list_doc, plan_list
from test_v0370_probe_all import keyless_ev, save, summary

LOOP = "http://127.0.0.1:1/v1"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def probe(c, **values):
    return c.jpost("/api/plan", {"path": ["probe"], "values": {"base_url": LOOP, "no_key": True, **values}})


def test_probe_plan_reply_names_the_intensity_sent(served):
    _, rec, c = served
    rec.on_plan(gfix.keyless_doc())
    st, d = probe(c, intensity="2")
    assert st == 200, d
    assert "--intensity=2" in rec.captures[-1]
    assert d["intensity"] == 2


def test_probe_plan_without_intensity_is_the_cli_default(served):
    _, rec, c = served
    rec.on_plan(gfix.keyless_doc())
    st, d = probe(c)
    assert st == 200, d
    assert not any(a.startswith("--intensity") for a in rec.captures[-1])
    assert d["intensity"] == 0


def test_other_commands_carry_no_intensity(served):
    _, rec, c = served
    rec.on_plan(gfix.plan_doc("drift", sent=False))
    st, d = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": "aaaa11112222"}})
    assert "intensity" not in d, d


def test_list_plan_reply_names_the_intensity(served):
    _, rec, c = served
    rec.on_plan(list_doc(3), when=list_capture)
    st, d = plan_list(c, values={"no_key": True, "intensity": "3"})
    assert st == 200, d
    assert "--intensity=3" in rec.captures[-1] and d["intensity"] == 3


@pytest.fixture
def stored(lens):
    save(lens, keyless_ev("k1"), "https://c.example.com/v1", "k1")
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def test_probe_all_puts_the_intensity_on_its_part(stored):
    _, rec, c = stored
    rec.on_plan(list_doc(1), when=list_capture)
    _, d = summary(c)
    st, out = c.jpost("/api/probe-all/plan", {"keyed": False, "part": 1, "digest": d["digest"], "intensity": 2})
    assert st == 200, out
    assert "--intensity=2" in rec.captures[-1] and out["intensity"] == 2
    st, out = c.jpost("/api/probe-all/plan", {"keyed": False, "part": 1, "digest": d["digest"], "intensity": 0})
    assert st == 200, out
    assert not any(a.startswith("--intensity") for a in rec.captures[-1]) and out["intensity"] == 0


@pytest.mark.parametrize("bad", ["2", "x", 10, -1, True, 2.5, None])
def test_probe_all_refuses_a_bad_intensity(stored, bad):
    _, rec, c = stored
    _, d = summary(c)
    n = len(rec.captures)
    st, out = c.jpost("/api/probe-all/plan", {"keyed": False, "part": 1, "digest": d["digest"], "intensity": bad})
    assert st == 400 and "intensity" in out["error"], out
    assert len(rec.captures) == n


def test_keyless_check_never_carries_the_intensity(served):
    """review m6: the keyless check stays at level 0 whatever the form says."""
    _, rec, c = served
    rec.on_plan(gfix.keyless_doc(), when=lambda a: "--no-key" in a)
    st, doc = c.jpost("/api/keyless", {"values": {"base_url": "https://api.example.com/v1", "model": "m", "intensity": "2"}})
    assert all(not a.startswith("--intensity") for cap in rec.captures for a in cap)
    assert all(not a.startswith("--intensity") for s in rec.started for a in s)


def test_keyed_probe_all_part_still_refuses_skip_plan_with_an_intensity(lens, monkeypatch):
    from test_v0370_probe_all import keyed_ev
    monkeypatch.setenv("MODELLENS_API_KEY", gfix.KEY)
    save(lens, keyed_ev("m1"), "https://a.example.com/v1", "m1")
    rec = gfix.Recorder()
    app, srv, c = gfix.serve(lens, rec)
    try:
        a = "https://a.example.com:443"
        _, d = summary(c, keyed=True, hosts=[a])
        n = len(rec.captures)
        st, out = c.jpost("/api/probe-all/plan", {"keyed": True, "hosts": [a], "part": len(d["parts"]), "digest": d["digest"],
                                                  "intensity": 3, "skip_plan": True})
        assert st == 400 and "always planned first" in out["error"] and len(rec.captures) == n
    finally:
        gfix.stop(srv)


def test_level_texts_match_what_the_core_sends():
    """review M1: the bands in intensity.js rest on service_probes.yaml's rarities and api_routes.MIN_INTENSITY; a change
    there must revise the texts (and this pin)."""
    import pathlib
    import yaml
    from modellens import api_routes
    import modellens
    doc = yaml.safe_load((pathlib.Path(modellens.__file__).parent / "service_probes.yaml").read_text())
    rar = {}
    for p in doc["probes"]:
        rar.setdefault(p.get("rarity", 0), set()).add(p["id"])
    assert sorted(rar) == [0, 1, 2, 3, 8]
    assert rar[1] == {"models_nokey"} and rar[2] == {"model_detail", "not_found"}
    assert {"empty_chat", "zdr_list", "providers_list", "model_endpoints"} == rar[3]
    assert rar[8] == {"unknown_model"}
    assert api_routes.MIN_INTENSITY == 2
    assert {r["path"] for r in doc["api_routes"] if r.get("method") == "WEBSOCKET"} == {"/realtime", "/live"}
    js = (pathlib.Path(__file__).parents[1] / "mll_gui" / "static" / "intensity.js").read_text()
    for words in ("keyless GET /models", "model-detail and not-found GETs", "/realtime and /live", "empty chat POST",
                  "add nothing more today", "model that does not exist"):
        assert words in js, words
