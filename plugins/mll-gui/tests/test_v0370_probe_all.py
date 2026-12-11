# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.37.0 (core, review M1; AT2): Probe all routes. The server builds every part's lines from
the core; the client names a part by number and digest. Recorder in place of the subprocess layer; nothing is sent."""
import pytest

import gfix
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target
from test_v070 import list_capture, list_doc

E = Evidence


def keyed_ev(m):
    return [E(field="identity.name", value=m, confidence=0.9, source="endpoint:response.model")]


def keyless_ev(m):
    return [E(field="deployment.available_models", value=[m], confidence=0.9, source="keyless:GET /models"),
            E(field="deployment.recon", value="keyless", confidence=0.9, source="keyless:recon")]


def save(lens, ev, loc, m, style="openai"):
    lens.store.save(build_profile(Target(kind="endpoint", location=loc, model_hint=m, api_style=style), ev))


@pytest.fixture
def served(lens, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", gfix.KEY)
    save(lens, keyed_ev("m1"), "https://a.example.com/v1", "m1")
    save(lens, keyed_ev("m2"), "https://b.example.com/v1", "m2")
    save(lens, keyless_ev("k1"), "https://c.example.com/v1", "k1")
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


A = "https://a.example.com:443"


def bind(*hosts):
    from modellens import plugin_api               # core 0.60.0: a tick is a stored binding (`mll keys bind`)
    for h in hosts:
        plugin_api.key_bind(h)


def summary(c, keyed=False, hosts=()):
    q = "keyed=" + ("1" if keyed else "0") + "".join("&host=" + h for h in hosts)
    return c.jget("/api/probe-all?" + q)


def test_summary_has_no_lines_and_lists_key_hosts(served):
    _, _, c = served
    st, d = summary(c, keyed=True)
    assert st == 200, d
    assert all("lines" not in p for p in d["parts"]) and [p["kind"] for p in d["parts"]] == ["anonymous"]
    assert [h["origin"] for h in d["key_hosts"]] == [A, "https://b.example.com:443"]
    bind(A)
    st, d2 = summary(c, keyed=True)
    assert [p["kind"] for p in d2["parts"]] == ["anonymous", "keyed"] and d2["parts"][1]["origin"] == A
    assert gfix.KEY not in repr(d2)


def test_anonymous_part_plans_with_no_key_and_the_servers_own_lines(served):
    _, rec, c = served
    rec.on_plan(list_doc(2), when=list_capture)
    _, d = summary(c)
    st, out = c.jpost("/api/probe-all/plan", {"keyed": False, "part": 1, "digest": d["digest"], "chat_check": True})
    assert st == 200, out
    args = rec.captures[-1]
    # core 0.60.0: --auth anonymous; the chat check is automatic (chat_check accepted, ignored)
    assert "--auth=anonymous" in args and "--style=openai" in args and "--chat-check" not in args
    assert "--same-key-all-hosts" not in " ".join(args)
    assert out["kind"] == "anonymous" and out["token"]


def test_keyed_part_names_one_host_and_never_skips_its_plan(served):
    _, rec, c = served
    rec.on_plan(list_doc(1), when=list_capture)
    bind(A)
    _, d = summary(c, keyed=True)
    body = {"keyed": True, "part": 2, "digest": d["digest"]}
    st, out = c.jpost("/api/probe-all/plan", {**body, "skip_plan": True})
    assert st == 400 and "always planned first" in out["error"]
    st, out = c.jpost("/api/probe-all/plan", body)
    assert st in (200, 409), out                       # 409 = the list's W3 tick for an unknown host
    args = rec.captures[-1]
    assert "--no-key" not in args and "--chat-check" not in args and "--auth=key" in args


def test_changed_catalogue_and_bad_bodies(served, lens):
    _, rec, c = served
    _, d = summary(c)
    save(lens, keyless_ev("k9"), "https://z.example.com/v1", "k9")
    st, out = c.jpost("/api/probe-all/plan", {"keyed": False, "part": 1, "digest": d["digest"]})
    assert st == 409 and "catalogue changed" in out["error"]
    for bad in ({"keyed": False, "part": 1, "digest": d["digest"], "targets_text": "x"},
                {"keyed": "yes", "part": 1, "digest": d["digest"]},
                {"keyed": False, "part": 1, "digest": "z"},
                {"keyed": True, "hosts": ["evil"], "part": 1, "digest": d["digest"]}):
        st, _ = c.jpost("/api/probe-all/plan", bad)
        assert st == 400, bad
    assert not [a for a in rec.captures if list_capture(a)]
    st, _ = c.jget("/api/probe-all?keyed=2")
    assert st == 400
