# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.11.0 (lite): listing rows in the Watchlist tab, server side. AT6: the `watchlist` analysis
entry is stamped with the catalogue and `plugin_api.watchlist_stamp`, so a write to the free store (store API) or an
overlay edit makes it stale and a `refresh: false` start re-runs it (fake mll), while nothing else does;
`watchlist_stamp` creates nothing; the version floor; watchlist.js keeps the static bans. The page side (kind
`listing`, renderer, "Probe this") is in tests/js/special.test.js."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

import gfix
from mll_gui import analysis
from test_static import FORBIDDEN
from test_v0100 import WL_DOC

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"
FAKE = str(Path(__file__).with_name("fake_mll.py"))
OWNER_ID = "huihui-ai/Huihui-Qwen3.8-27B-abliterated"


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


def home() -> Path:
    return Path(os.environ["MODELLENS_HOME"])


def write_free(model: str, at: str) -> None:
    from modellens.free import sources as fsrc
    from modellens.free import store as fst
    home().mkdir(parents=True, exist_ok=True)
    con = fst.connect_rw()
    try:
        fst.update_source(con, fsrc.by_name("hf-router"), fsrc.Read(offers=[
            fsrc._offer("hf-router", "hf-router", model, "Stub", "flag", {"input": 0, "output": 0})]), at, 0)
    finally:
        con.close()


def run_once(c, refresh=False):
    st, d = c.jpost("/api/analysis", {"kind": "watchlist", "refresh": refresh})
    assert st == 200, d
    if not d["cached"]:
        assert c.jget("/api/analysis/watchlist?wait=25")[1]["state"] == "done"
    return d["cached"]


def test_at6_stamp_changes_with_the_free_store_and_the_overlay_only(slot):
    from modellens import plugin_api
    c, wb = slot["c"], slot["app"].wb
    s0 = analysis.stamps_for("watchlist", wb)
    assert s0 == (("catalogue", wb.catalogue()["version"]), ("free", plugin_api.watchlist_stamp()))
    assert run_once(c) is False and run_once(c) is True and len(launches(slot)) == 1
    assert analysis.stamps_for("watchlist", wb) == s0                    # reading changes nothing
    # a store-API write: stale, and a refresh-false start re-runs
    write_free(OWNER_ID, "2026-11-27T00:00:00+00:00")
    assert analysis.stamps_for("watchlist", wb) != s0
    assert c.jget("/api/analysis/watchlist?wait=0")[1]["state"] == "stale"
    assert run_once(c) is False and len(launches(slot)) == 2
    assert run_once(c) is True and len(launches(slot)) == 2
    # a second update of the store: stale again
    write_free(OWNER_ID, "2026-11-28T00:00:00+00:00")
    assert c.jget("/api/analysis/watchlist?wait=0")[1]["state"] == "stale"
    assert run_once(c) is False and len(launches(slot)) == 3
    # an overlay edit: stale; removing it: stale
    (home() / "watchlist.yaml").write_text("version: 1\n")
    assert c.jget("/api/analysis/watchlist?wait=0")[1]["state"] == "stale"
    assert run_once(c) is False and len(launches(slot)) == 4
    (home() / "watchlist.yaml").unlink()
    assert c.jget("/api/analysis/watchlist?wait=0")[1]["state"] == "stale"
    assert run_once(c) is False and run_once(c) is True and len(launches(slot)) == 5
    # free-list keeps 0.4.0's rule: no stamp
    assert analysis.stamps_for("free-list", wb) == ()
    assert all(a == ["watchlist", "--json"] for a in launches(slot))


def test_at6_a_core_without_watchlist_stamp_stamps_the_catalogue_only(slot, monkeypatch):
    from modellens import plugin_api
    monkeypatch.delattr(plugin_api, "watchlist_stamp")
    wb = slot["app"].wb
    assert analysis.stamps_for("watchlist", wb) == (("catalogue", wb.catalogue()["version"]),)


def test_at6_watchlist_stamp_creates_nothing(tmp_path):
    from modellens import plugin_api
    h = home()
    assert not h.exists()
    s = plugin_api.watchlist_stamp()
    assert [n for n, _ in s] == ["free.sqlite", "free.sqlite-wal", "watchlist.yaml"] and all(v is None for _, v in s)
    assert not h.exists()
    h.mkdir()
    plugin_api.watchlist_stamp()
    assert list(h.iterdir()) == []


def test_at6_version_floor_is_core_0_38_0():
    assert re.search(r'"modellens>=0\.66\.0"', (ROOT / "pyproject.toml").read_text())   # 0.35.0: core 0.54.0 (special_categories, profile_inputs)


def test_g1_watchlist_js_bans_and_listing_kind():
    js = (STATIC / "watchlist.js").read_text()
    for word in FORBIDDEN:
        assert word not in js, word
    for word in ("setTimeout", "setInterval", "requestAnimationFrame"):
        assert word not in js, word
    assert "href=" not in js.replace(" ", "") and re.search(r"\beval\b", js) is None
    assert 'const KINDS = ["file", "endpoint", "listing"];' in js
    assert 'M.stepButton.rows({ id: "wl"' in js and "M.stepButton.rowCell(h, watchSpec(" in js   # 2026-12-22: Check and Probe in the row
    assert "a profile, the free store or the overlay changed since" in js
    assert "0.11.0" in js.split('"use strict"')[0]
    low = js.lower()
    for w in ("hidden", "rogue", "malicious", "fraud", "rogue_indicators"):
        assert w not in low, w
