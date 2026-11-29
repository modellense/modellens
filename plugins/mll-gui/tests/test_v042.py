# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.4.2 (plan v0.35.1 G7; the introspect/list part of acceptance 5): refine's
guardrail-level list is 1 and 2; free `--source` is the core's strict list and `--provider` the stored free providers
(through plugin_api.free_providers, core 0.35.1)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

import gfix

FAKE = str(Path(__file__).with_name("fake_mll.py"))


# ---------------------------------------------------------------- G7: lists
@pytest.fixture(scope="module")
def forms():
    from mll_gui import introspect
    return introspect.forms(gfix.real_tree())


def fld(forms, path, name):
    for g in forms:
        for c in g["commands"]:
            if c["path"] == list(path):
                return next(f for f in c["fields"] if f["name"] == name)
    pytest.skip(f"{' '.join(path)} is not loaded here")


@pytest.mark.parametrize("path,name,source,strict", [
    (("probe",), "guardrail_level", "guardrail_levels", True),
    (("free", "list"), "source", "free_sources", True),
    (("free", "show"), "source", "free_sources", True),
    (("free", "check"), "source", "free_sources", True),
    (("free", "update"), "source", "free_sources", True),        # 0.6.0 (F1)
    (("free", "list"), "provider", "free_providers", False),
    (("free", "check"), "provider", "free_providers", False),
    (("drift",), "provider", "providers", True),
])
def test_g7_field_sources(forms, path, name, source, strict):
    f = fld(forms, path, name)
    assert f["source"] == source and f["strict"] is strict and f["widget"] == "list"


def test_g7_lists_refine_levels_free_sources_and_providers(lens, gui, tmp_path, monkeypatch):
    from modellens import plugin_api
    from modellens.free import store as fstore
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    con = fstore.connect_rw()
    for prov in ("Chutes", "novita", "sk-proj-" + "A1b2C3d4" * 6, "x " + gfix.KEY):
        con.execute("INSERT INTO free_offer(source, model, provider) VALUES ('openrouter', ?, ?)", (prov + "/m", prov))
    con.close()
    st, d = gui.jget("/api/reads/lists")
    assert st == 200
    # 0.12.0 (plan v0.40.0 m3): refine only corrects, so its guardrail-level list is gone
    assert "guardrail_levels_refine" not in d and d["guardrail_levels"] == ["0", "1", "2"]
    assert d["free_sources"] == plugin_api.known_values()["free_sources"] and "openrouter" in d["free_sources"]
    assert d["free_providers"] == ["Chutes", "novita"]                    # scrub-changed and key-holding dropped
    raw = json.dumps(d)
    assert "sk-proj-" not in raw and gfix.KEY not in raw


def test_g7_free_providers_without_a_free_store(gui, tmp_path, monkeypatch):
    home = tmp_path / "nohome"
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    st, d = gui.jget("/api/reads/lists")
    assert st == 200 and d["free_providers"] == [] and not home.exists()


# ---------------------------------------------------------------- G1/G6 wiring in the page (DOM-bound: a static check)
def test_g1_g6_workspace_uses_the_dom_free_helpers():
    js = (Path(__file__).resolve().parents[1] / "mll_gui" / "static" / "workspace.js").read_text()
    body = js[js.index("async function openModel"):js.index("async function route")]
    first_await = body.index("await api(")
    assert body.index("const current = openGuard();") < first_await
    assert body.index("if (!current()) return;") > first_await
    assert "M.treeToggle(st, row.key" in js and "M.treeSetAll(st, open" in js and "M.treeSearch(st, searching)" in js
    assert "saveClosed" not in js                                         # only through treeToggle/treeSetAll
