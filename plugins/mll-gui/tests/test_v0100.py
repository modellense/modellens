# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.10.0 (lite): the "Special" view (Free and Watchlist tabs), server and static side. AT6:
`special.js` and `watchlist.js` allow-listed, served with the headers, loaded after `free.js` and before `workspace.js`;
`#/special` in the nav and no `href="#/free"`; analysis kind `watchlist` runs exactly `watchlist --json` (fake mll), takes
no model ID, is cached until a profile changes and re-run on `refresh`; the version floor; the static bans. The page's
side (routes, filters, renderers, palette) is in tests/js/special.test.js."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

import gfix
from mll_gui import analysis, server
from test_static import FORBIDDEN

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"
FAKE = str(Path(__file__).with_name("fake_mll.py"))
ID = "3f9a1c22b7e0"
WL_DOC = {"watchlist_version": 1,
          "rules": {"watchlist_version": 1, "categories": [{"id": "abliterated", "title": "abliterated or uncensored",
                                                            "signals": ["name", "tag", "behaviour"], "tokens": ["abliterated"],
                                                            "confidence": {"name": 0.7, "tag": 0.8}}],
                    "reports": [], "overlay": {"path": "/h/watchlist.yaml", "state": "not present", "tokens": 0,
                                               "reports": 0, "reason": None}},
          "rows": [{"id": ID, "name": "x-abliterated", "kind": "file", "categories": ["abliterated"], "confidence": 0.7,
                    "date": "2026-11-21", "items": [{"category": "abliterated", "signal": "name",
                                                     "text": "token 'abliterated' in identity.name 'x-abliterated'",
                                                     "source": "model_card:title", "confidence": 0.7, "date": "2026-11-21"}]}],
          "profiles": 1, "unlisted": 0, "warnings": []}
KEYS_JS_SHA256 = "1721cf8fe9c7ef3af3358483dac7c6383a23f28f9b4a99cbf583f63ab7411171"   # keys.js with its licence header (Map-view p/h/?; Esc on a focused "?" help tip blurs it; every key inert while the server is down); the open Options dialog makes every key inert


@pytest.fixture
def slot(lens, tmp_path):
    ctl, log = tmp_path / "ctl.json", tmp_path / "log.jsonl"
    log.write_text("")
    ctl.write_text(json.dumps({"mode": "raw", "text": json.dumps(WL_DOC)}))
    rec = gfix.Recorder()
    rec.env.update({"FAKE_CTL": str(ctl), "FAKE_LOG": str(log)})
    app, srv, client = gfix.serve(lens, rec)
    app.analysis.prefix = [sys.executable, FAKE]
    app.analysis.env = dict(rec.env)
    yield {"app": app, "c": client, "log": log, "lens": lens}
    app.analysis.stop_all()
    gfix.stop(srv)


def launches(s):
    return [json.loads(x) for x in s["log"].read_text().splitlines() if x]


def _save(lens, name):
    from modellens import refine
    from modellens.schemas import Evidence, Target
    p = refine.build_profile(Target(kind="file", location=f"/m/{name}"),
                             [Evidence(field="identity.name", value=name, confidence=0.9, source="model_card:title")])
    lens.store.save(p)
    return p.id


# ---------------------------------------------------------------- AT6: the scripts

def test_at6_scripts_allow_listed_in_order_and_served_with_the_headers(gui):
    s = server.SCRIPTS
    assert s.index("free.js") < s.index("discover.js") < s.index("watchlist.js") < s.index("workspace.js")
    assert "/discover.js" in server.FILES and "/watchlist.js" in server.FILES
    ref = gui.get("/free.js")
    for name in ("discover.js", "watchlist.js"):
        st, hs, data = gui.get(f"/{name}")
        assert st == 200 and data == (STATIC / name).read_bytes()
        assert hs["content-type"] == "text/javascript; charset=utf-8"
        for k, v in server.HEADERS.items():
            assert hs[k.lower()] == v, (name, k)
        assert {k: hs[k] for k in hs if k not in ("content-length", "date")} == \
            {k: ref[1][k] for k in ref[1] if k not in ("content-length", "date")}
    html = (STATIC / "index.html").read_text()
    assert '<script src="/discover.js" defer></script>' in html and '<script src="/watchlist.js" defer></script>' in html
    assert html.index("/free.js") < html.index("/discover.js") < html.index("/watchlist.js") < html.index("/workspace.js")
    # 0.24.0: Discover replaces Special (and Endpoints) in the nav
    assert '<a href="#/discover" id="nav-discover">Discover</a>' in html and 'href="#/free"' not in html and 'id="nav-special"' not in html
    assert 'id="nav-free"' not in html
    order = (ROOT / "tests" / "js" / "load.js").read_text()
    assert order.index('"free.js"') < order.index('"discover.js"') < order.index('"watchlist.js"')


def test_at6_static_bans_hold_for_both_scripts():
    for name in ("discover.js", "watchlist.js"):   # 0.24.0: discover.js was special.js
        js = (STATIC / name).read_text()
        for word in FORBIDDEN:
            assert word not in js, (name, word)
        for word in ("setTimeout", "setInterval", "requestAnimationFrame"):
            assert word not in js, (name, word)
        assert "href=" not in js.replace(" ", ""), name
        assert re.search(r"\beval\b", js) is None, name
        assert ("\n// mll-gui 0.24.0" if name == "discover.js" else "\n// mll-gui 0.10.0") in js[:200], name   # 0.24.0: Discover
    wl = (STATIC / "watchlist.js").read_text()                        # the slot is long-polled, never spun
    assert "wait=25" in wl and "wait=0" not in wl and 'wait=" +' not in wl
    assert "\n// mll-gui 0.4.0" in (STATIC / "free.js").read_text()[:200]
    assert "0.10.0" in (STATIC / "free.js").read_text().split('"use strict"')[0]      # only its header comment changed
    assert hashlib.sha256((STATIC / "keys.js").read_bytes()).hexdigest() == KEYS_JS_SHA256


def test_at6_version_floor_is_core_0_37_0():
    assert re.search(r'"modellens>=0\.60\.0"', (ROOT / "pyproject.toml").read_text())   # 0.35.0: core 0.54.0 (special_categories, profile_inputs)


# ---------------------------------------------------------------- AT6: the analysis kind

def test_at6_watchlist_kind_runs_the_fixed_argv_without_a_model(slot):
    c = slot["c"]
    assert analysis.KINDS["watchlist"] is None and analysis.NO_MODEL["watchlist"] == ["watchlist", "--json"]
    st, d = c.jget("/api/analysis/watchlist?wait=0")
    assert st == 200 and d["state"] == "none" and launches(slot) == []
    st, d = c.jpost("/api/analysis", {"kind": "watchlist", "model_id": ID})
    assert st == 400 and "no model" in d["error"]
    st, d = c.jpost("/api/analysis", {"kind": "watchlist", "other_model_id": ID})
    assert st == 400
    st, d = c.jpost("/api/analysis", {"kind": "watchlist", "options": {"all": True}})
    assert st == 400
    st, d = c.jpost("/api/analysis", {"kind": "watchlist"})
    assert st == 200 and d["cached"] is False, d
    st, d = c.jget("/api/analysis/watchlist?wait=25")
    assert d["state"] == "done" and d["summary"]["rows"][0]["id"] == ID and d["summary"]["rules"]["categories"]
    assert launches(slot) == [["watchlist", "--json"]] and d["cmdline"] == "mll watchlist --json"
    st, d = c.jget("/api/analysis/watchlist?wait=0&list=rows&limit=10")
    assert d["page"]["total"] == 1 and d["page"]["items"][0]["id"] == ID


def test_at6_watchlist_is_cached_until_a_profile_changes_and_rerun_on_refresh(slot):
    c = slot["c"]
    c.jpost("/api/analysis", {"kind": "watchlist"})
    assert c.jget("/api/analysis/watchlist?wait=25")[1]["state"] == "done"
    st, d = c.jpost("/api/analysis", {"kind": "watchlist"})
    assert st == 200 and d["cached"] is True and len(launches(slot)) == 1
    assert c.jget("/api/analysis/watchlist?wait=0")[1]["state"] == "done"
    _save(slot["lens"], "new-model")                                   # a profile changed: the stamp differs
    assert c.jget("/api/analysis/watchlist?wait=0")[1]["state"] == "stale"
    st, d = c.jpost("/api/analysis", {"kind": "watchlist"})
    assert st == 200 and d["cached"] is False
    assert c.jget("/api/analysis/watchlist?wait=25")[1]["state"] == "done" and len(launches(slot)) == 2
    st, d = c.jpost("/api/analysis", {"kind": "watchlist", "refresh": True})
    assert st == 200 and d["cached"] is False
    assert c.jget("/api/analysis/watchlist?wait=25")[1]["state"] == "done" and len(launches(slot)) == 3
    assert all(a == ["watchlist", "--json"] for a in launches(slot))
    # free-list keeps 0.4.0's rule: no stamp, cached until an explicit refresh
    assert analysis.stamps_for("free-list", slot["app"].wb) == ()
    from modellens import plugin_api                                   # 0.11.0: + the free store
    assert analysis.stamps_for("watchlist", slot["app"].wb) == (("catalogue", slot["app"].wb.catalogue()["version"]),
                                                                ("free", plugin_api.watchlist_stamp()))
