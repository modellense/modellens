# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.4.0: the "Free models" view. Analysis kind
`free-list` (no model ID, fixed argv `free list --all --json`, the same slot, timeout and cache limits); the view reads
only on an explicit Refresh (POST refresh) and after an Update job ends; `free update` and `free check` run only through
plan → confirm (/api/run refuses them); "Probe this" reaches the probe plan with the three values; free.js is in the
allow-list. The DOM-free parts are in tests/js/free.test.js and the escaping corpus."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

import gfix

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"
FAKE = str(Path(__file__).with_name("fake_mll.py"))
NV = "nvidia/nemotron-3.5-lightning:free"
DOC = {"offers": [{"source": "openrouter", "model": NV, "provider": "Nvidia", "basis": "free_id", "pin": "nvidia",
                   "endpoint": "openrouter", "target": "openrouter", "status": "current",
                   "last_checked": "2026-11-27T00:00:00+00:00"}],
       "attribution": ["Source: OpenRouter models, endpoints and providers listings (openrouter.ai)"],
       "note": "free per the listing on 2026-11-27; free tiers change and may log or train on prompts"}


@pytest.fixture
def slot(lens, tmp_path):
    ctl, log = tmp_path / "ctl.json", tmp_path / "log.jsonl"
    log.write_text("")
    ctl.write_text(json.dumps({"mode": "raw", "text": json.dumps(DOC)}))
    rec = gfix.Recorder()
    rec.env.update({"FAKE_CTL": str(ctl), "FAKE_LOG": str(log)})
    app, srv, client = gfix.serve(lens, rec)
    app.analysis.prefix = [sys.executable, FAKE]
    app.analysis.env = dict(rec.env)
    yield {"app": app, "c": client, "log": log, "rec": rec, "ctl": ctl}
    app.analysis.stop_all()
    gfix.stop(srv)


def launches(s):
    return [json.loads(x) for x in s["log"].read_text().splitlines() if x]


def test_a10_free_list_runs_the_fixed_argv_and_serves_the_rows(slot):
    c = slot["c"]
    st, d = c.jget("/api/analysis/free-list?wait=0")
    assert st == 200 and d["state"] == "none" and launches(slot) == []        # opening the view starts nothing
    st, d = c.jpost("/api/analysis", {"kind": "free-list", "refresh": True})
    assert st == 200
    st, d = c.jget("/api/analysis/free-list?wait=25")
    assert d["state"] == "done" and d["summary"]["offers"][0]["model"] == NV
    assert launches(slot) == [["free", "list", "--all", "--json"]]
    assert d["cmdline"] == "mll free list --all --json"
    st, d = c.jpost("/api/analysis", {"kind": "free-list"})                    # cached until an explicit refresh
    assert d["cached"] is True and len(launches(slot)) == 1
    c.jpost("/api/analysis", {"kind": "free-list", "refresh": True})
    assert c.jget("/api/analysis/free-list?wait=25")[1]["state"] == "done" and len(launches(slot)) == 2


@pytest.mark.parametrize("body", [{"kind": "free-list", "model_id": "aaaaaaaaaaa1"},
                                  {"kind": "free-list", "options": {"all": True}},
                                  {"kind": "free-list", "argv": ["--x"]}])
def test_a10_free_list_refusals(slot, body):
    st, _ = slot["c"].jpost("/api/analysis", body)
    assert st == 400 and launches(slot) == []


def test_a10_free_list_get_is_same_site_and_known_kinds_only(slot):
    c = slot["c"]
    assert c.get("/api/analysis/free-list", {"Origin": "http://evil.example"})[0] == 403
    assert c.jget("/api/analysis/inspect")[0] == 404             # model kinds stay under /api/model/<id>/analysis
    assert c.get("/api/analysis/free-list", {"Sec-Fetch-Site": "cross-site"})[0] == 403


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def test_m2_free_update_and_check_only_through_plan_confirm(served):
    app, rec, c = served
    for path, values in ((["free", "update"], {}), (["free", "check"], {"model": NV})):
        st, d = c.jpost("/api/run", {"path": path, "values": values})
        assert st == 409 and "runs through /api/plan" in d["error"], (path, d)     # every request command (0.1.0)
    assert rec.started == []
    from mll_gui import introspect
    from modellens.plugin_api import command_tree
    cmds = {tuple(x["path"]): x for g in command_tree() for x in g["commands"]}
    assert introspect.route_of(cmds[("free", "update")]) == "plan"
    assert introspect.route_of(cmds[("free", "check")]) == "plan"
    assert introspect.route_of(cmds[("free", "list")]) == "run"


def test_a10_probe_this_reaches_the_plan_with_the_three_values(served):
    app, rec, c = served
    rec.on_plan(gfix.plan_doc("probe"))
    body = {"path": ["probe"], "keyless_check": False,
            "values": {"base_url": "openrouter", "model": NV, "route_pref": ["pin:nvidia"]}}
    st, d = c.jpost("/api/plan", body)
    assert st == 409 and [w["id"] for w in d["warnings"]] == ["W3"]          # the 0.1.0 warning about the host
    st, d = c.jpost("/api/plan", {**body, "acks": ["W3"]})
    assert st == 200 and d["token"], d
    assert d["cmdline"] == f"mll probe --model={NV} --route-pref=pin:nvidia --bound-keys-only -- openrouter"
    assert rec.captures[-1][-2:] == ["--", "openrouter"] and "--plan-only" in rec.captures[-1]
    assert rec.started == []                                    # nothing runs until confirm with the token
    st, run = c.jpost("/api/confirm", {"token": d["token"]})
    assert st == 200 and rec.started and "--plan-only" not in rec.started[-1]
    assert c.jpost("/api/confirm", {"token": d["token"]})[0] != 200          # one-time


def test_a10_free_js_is_allow_listed_and_loaded():
    from mll_gui import server
    assert "free.js" in server.SCRIPTS and "/free.js" in server.FILES
    html = (STATIC / "index.html").read_text()
    assert '<script src="/free.js" defer></script>' in html and 'href="#/discover"' in html   # 0.10.0: #/free redirects; 0.24.0: to Discover
    assert html.index("/free.js") < html.index("/workspace.js")
    js = (STATIC / "free.js").read_text()
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "eval(" not in js


def test_version_floor_is_core_0_35_1():          # 0.4.2 (G7, core C4: free_providers); 0.8.0: `mll chat` (0.36.0); 0.10.0: watchlist; 0.11.0: listing rows (0.38.0)
    assert re.search(r'"modellens>=0\.60\.0"', (ROOT / "pyproject.toml").read_text())   # 0.35.0: core 0.54.0 (special_categories, profile_inputs)
