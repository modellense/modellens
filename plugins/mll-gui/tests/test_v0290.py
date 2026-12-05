# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.29.0 (plan): the Monitor view, server and static side.
AT3: `#nav-monitor` in the nav after Discover, always shown, no `nav-proxy` anywhere; monitor.js allow-listed and served.
AT6/AT10: analysis kind `triage` runs exactly `triage --json` (fake mll), takes no model ID and no option, is stamped with
the catalogue version only, stale after a profile change, re-run by a POST, served in pages, one at a time (429).
AT10b: `/api/plan` takes `{path: ["drift"], values: {all_profiles: true}}`. m6: the introspect texts name Monitor → Proxy.
The page's side is in tests/js/v0290.test.js."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

import gfix
from mll_gui import analysis, introspect, server

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"
FAKE = str(Path(__file__).with_name("fake_mll.py"))
A, B = "aaaaaaaaaaa1", "bbbbbbbbbbb2"


def triage_doc(n=1):
    return {"rules": [{"tier": 1, "kind": "exposure", "rule": "a canary of yours was reported as used"}],
            "rows": [{"id": A, "name": f"m{i}", "tier": 2, "confidence": 0.7, "date": "2026-12-01",
                      "why": ["listing_contradiction: x"], "kinds": ["listing_contradiction"], "rank": i + 1} for i in range(n)],
            "unlisted": 1, "profiles": n + 1}


def _save(lens, pid, name):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    p = build_profile(Target(kind="endpoint", location="http://127.0.0.1:9/v1", model_hint=name, api_style="openai"),
                      [Evidence(field="identity.name", value=name, confidence=0.9, source="user")])
    p.id = pid
    return lens.store.save(p)


@pytest.fixture
def slot(lens, tmp_path):
    _save(lens, A, "alpha")
    ctl, log = tmp_path / "ctl.json", tmp_path / "log.jsonl"
    log.write_text("")
    ctl.write_text(json.dumps({"mode": "raw", "text": json.dumps(triage_doc(60))}))
    rec = gfix.Recorder()
    rec.env.update({"FAKE_CTL": str(ctl), "FAKE_LOG": str(log)})
    app, srv, client = gfix.serve(lens, rec)
    app.analysis.prefix = [sys.executable, FAKE]
    app.analysis.env = dict(rec.env)
    yield {"app": app, "c": client, "log": log, "ctl": ctl, "lens": lens, "tmp": tmp_path}
    app.analysis.stop_all()
    gfix.stop(srv)


def launches(s):
    return [json.loads(x) for x in s["log"].read_text().splitlines() if x]


def html():
    return (STATIC / "index.html").read_text()


# ---------------------------------------------------------------- AT3 nav and scripts
def test_at3_nav_monitor_replaces_proxy():
    nav = re.search(r'<nav aria-label="views" class="views">(.*?)</nav>', html(), re.S).group(1)
    assert re.findall(r'\bid="(nav-[a-z]+)"', nav) == ["nav-models", "nav-discover", "nav-monitor"]
    assert '<a href="#/monitor" id="nav-monitor">Monitor</a>' in nav
    assert "nav-proxy" not in html() and 'href="#/proxy"' not in html()
    ws = (STATIC / "workspace.js").read_text()
    assert "nav-proxy" not in ws and 'setNav("monitor")' in ws


def test_at3_monitor_js_allow_listed_in_order_and_served(gui):
    s = server.SCRIPTS
    assert s.index("proxy.js") < s.index("monitor.js") and s.index("watchlist.js") < s.index("monitor.js") < s.index("workspace.js")
    st, hs, data = gui.get("/monitor.js")
    assert st == 200 and data == (STATIC / "monitor.js").read_bytes()
    assert hs["content-type"] == "text/javascript; charset=utf-8"
    for k, v in server.HEADERS.items():
        assert hs[k.lower()] == v, k
    h = html()
    assert '<script src="/monitor.js" defer></script>' in h
    assert h.index("/proxy.js") < h.index("/monitor.js") < h.index("/workspace.js")
    order = (ROOT / "tests" / "js" / "load.js").read_text()
    assert order.index('"proxy.js"') < order.index('"monitor.js"') and order.index('"watchlist.js"') < order.index('"monitor.js"')


def test_at3_static_bans_for_monitor_js():
    from test_static import FORBIDDEN
    js = (STATIC / "monitor.js").read_text()
    for word in (*FORBIDDEN, "setTimeout", "setInterval", "requestAnimationFrame"):
        assert word not in js, word
    assert re.search(r"\beval\b", js) is None
    assert "// mll-gui 0.29.0" in js[:400]       # the community edition adds an SPDX header first
    assert "same_key" not in js and "parallel" not in js


# ---------------------------------------------------------------- AT6 the analysis kind
def test_at6_triage_kind_template_and_stamp(slot):
    assert analysis.KINDS["triage"] is None and analysis.NO_MODEL["triage"] == ["triage", "--json"]
    assert "triage" in analysis.CATALOGUE_STAMPED
    wb = slot["app"].wb
    assert analysis.stamps_for("triage", wb) == (("catalogue", wb.catalogue()["version"]),)
    assert analysis.build_argv("triage", None, None, {}) == ["triage", "--json"]


def test_at6_triage_refuses_model_and_options(slot):
    c = slot["c"]
    assert c.jpost("/api/analysis", {"kind": "triage", "model_id": A})[0] == 400
    assert c.jpost("/api/analysis", {"kind": "triage", "options": {"all": True}})[0] == 400
    assert c.jpost("/api/analysis", {"kind": "triage", "options": {"provider": "x"}})[0] == 400
    assert launches(slot) == []


def test_at10_triage_runs_the_fixed_argv_paged_and_stale_after_a_profile_change(slot):
    c = slot["c"]
    st, d = c.jget("/api/analysis/triage?wait=0")
    assert st == 200 and d["state"] == "none"
    st, d = c.jpost("/api/analysis", {"kind": "triage"})
    assert st == 200 and d["cached"] is False, d
    st, d = c.jget("/api/analysis/triage?wait=25")
    assert d["state"] == "done" and d["cmdline"] == "mll triage --json"
    assert d["summary"]["rows"] == {"list": "rows", "total": 60} and d["summary"]["profiles"] == 61
    assert launches(slot) == [["triage", "--json"]]
    st, d = c.jget("/api/analysis/triage?wait=0&list=rows&limit=1000&offset=0")
    assert d["page"]["total"] == 60 and len(d["page"]["items"]) == 60
    st, d = c.jpost("/api/analysis", {"kind": "triage"})
    assert st == 200 and d["cached"] is True and len(launches(slot)) == 1
    _save(slot["lens"], B, "beta")                       # a drift store saves a profile: the catalogue stamp differs
    assert c.jget("/api/analysis/triage?wait=0")[1]["state"] == "stale"
    st, d = c.jpost("/api/analysis", {"kind": "triage"})      # review m5: onDone = load(false) re-runs it
    assert st == 200 and d["cached"] is False
    assert c.jget("/api/analysis/triage?wait=25")[1]["state"] == "done"
    assert launches(slot) == [["triage", "--json"], ["triage", "--json"]]


def test_at10_second_start_while_running_is_429(slot):
    fifo = slot["tmp"] / "fifo"
    os.mkfifo(fifo)
    slot["ctl"].write_text(json.dumps({"mode": "block", "fifo": str(fifo)}))
    c = slot["c"]
    st, d = c.jpost("/api/analysis", {"kind": "triage"})
    assert st == 200 and d["state"] == "running"
    st, d = c.jpost("/api/analysis", {"kind": "triage", "refresh": True})
    assert st == 429 and d["busy"] == "triage"
    st, d = c.jpost("/api/analysis", {"kind": "watchlist"})
    assert st == 429
    with open(fifo, "w") as f:
        f.write("go")
    assert c.jget("/api/analysis/triage?wait=25")[1]["state"] in ("done", "error")


# ---------------------------------------------------------------- AT10b the sweep's plan (review B1)
def test_at10b_drift_all_profiles_plans(lens):
    rec = gfix.Recorder()
    app, srv, c = gfix.serve(lens, rec)
    try:
        rec.on_plan(gfix.plan_doc("drift", sent=False))
        st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"all_profiles": True}})
        assert st == 200 and doc["token"], doc
        assert rec.captures[-1][:1] == ["drift"] and "--all" in rec.captures[-1] and "--plan-only" in rec.captures[-1]
        st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"all": True}})
        assert st == 400                                    # the wrong name the plan first had
        rec.on_plan(gfix.plan_doc("drift", sent=False))
        st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"provider": "openrouter"}})
        assert st == 200 and "--provider=openrouter" in rec.captures[-1], rec.captures[-1]
    finally:
        gfix.stop(srv)


# ---------------------------------------------------------------- m6 introspect texts
def test_m6_introspect_texts_point_to_monitor_proxy():
    assert introspect.excluded_reason({"path": ["proxy", "remove"], "params": []}) == "owned by Monitor → Proxy (#/monitor/proxy)"
    assert introspect.excluded_reason({"path": ["proxy", "run"], "params": []}) == \
        "start it in Monitor → Proxy (#/monitor/proxy) or the terminal"
    assert "#/proxy" not in (ROOT / "mll_gui" / "introspect.py").read_text()
