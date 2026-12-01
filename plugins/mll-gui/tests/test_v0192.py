# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.19.2 (plan, row G, lite; requires modellens 0.44.2): G1 the Free view's poll (static
check here, node test in tests/js/v0192.test.js), G2 part 3 `/api/endpoint-host?name=` answers 200 with a reason for a known
name, G3 `special_context` cached by stamp, G5 `/api/reads/lists` names the lists `scrub` shortened."""
from __future__ import annotations

import json
import re
from pathlib import Path

import gfix
from mll_gui import reads
from test_v0110 import write_free
from test_v0150 import served, user_endpoints, write_host  # noqa: F401 — served is a fixture

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"


# ---------------------------------------------------------------- AT1 (G1)
def test_at1_free_view_never_asks_wait_zero():
    js = (STATIC / "free.js").read_text()
    assert "wait=25" in js and "wait=0" not in js and 'wait=" +' not in js


# ---------------------------------------------------------------- AT3 (G2 part 3)
def test_at3_endpoint_host_reason_for_known_names(served):
    app, rec, c = served
    st, d = c.jget("/api/endpoint-host?name=openai")                 # shipped, remote, no store
    assert st == 200 and d == {"available": False, "name": "openai", "reason": "not looked up"}
    st, d = c.jget("/api/endpoint-host?name=ollama")                 # shipped, local
    assert st == 200 and d == {"available": False, "name": "ollama", "reason": "local server"}
    assert c.jget("/api/endpoint-host?name=nope-nope")[0] == 404
    user_endpoints()
    write_host()
    st, d = c.jget("/api/endpoint-host?name=exapi")
    assert st == 200 and d["available"] is True
    assert rec.captures == [] and rec.started == []


# ---------------------------------------------------------------- AT4 (G3)
def test_at4_special_context_cached_by_stamp(lens, monkeypatch):
    from modellens import plugin_api
    calls = []
    real = plugin_api.special_context

    def counted():
        calls.append(1)
        return real()
    monkeypatch.setattr(plugin_api, "special_context", counted)
    monkeypatch.setattr(reads, "_SPECIAL_CACHE", {})
    wb = reads.Workbench(reads.Reads(lens))
    wb.catalogue()
    wb.catalogue()
    assert len(calls) == 1
    write_free("org/model-a", "2026-12-01T00:00:00+00:00")
    wb.catalogue()
    assert len(calls) == 2
    wb.catalogue()
    assert len(calls) == 2


def test_at4_a_read_with_a_warning_or_an_error_is_not_cached(lens, monkeypatch):
    from modellens import plugin_api
    monkeypatch.setattr(reads, "_SPECIAL_CACHE", {})
    calls = []

    def warned():
        calls.append(1)
        return {"nokey": set(), "offers": {}, "digest": "", "warnings": ["free store unreadable (x)"]}
    monkeypatch.setattr(plugin_api, "special_context", warned)
    reads._special_context()
    reads._special_context()
    assert len(calls) == 2

    def broken():
        calls.append(1)
        raise RuntimeError("x")
    monkeypatch.setattr(plugin_api, "special_context", broken)
    assert reads._special_context()["offers"] == {}
    reads._special_context()
    assert len(calls) == 4


# ---------------------------------------------------------------- AT6 (G5)
def test_at6_lists_name_the_dropped_sources_never_the_value(lens, gui):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    p = build_profile(Target(kind="endpoint", location="https://api.example.com/v1", model_hint="m"),
                      [Evidence(field="identity.family", value="qwen", confidence=0.9, source="user")])
    p.id = "abcdef012345"
    lens.store.save(p)
    lens.store.link_user("acme", p.id)
    st, d = gui.jget("/api/reads/lists")
    assert st == 200 and d["dropped"] == []
    secret = "sk-proj-" + "A1b2C3d4" * 6
    lens.store.link_user(secret, p.id)
    st, d = gui.jget("/api/reads/lists")
    assert st == 200 and d["dropped"] == ["providers"] and d["providers"] == ["acme"]
    raw = json.dumps(d)
    assert "sk-proj-" not in raw and gfix.KEY not in raw
    for vals in d.values():
        assert isinstance(vals, list) and all(isinstance(v, str) for v in vals)


def test_version_floor():
    txt = (ROOT / "pyproject.toml").read_text()
    m = re.search(r'"modellens>=(\d+)\.(\d+)\.(\d+)"', txt)
    assert m and tuple(map(int, m.groups())) >= (0, 44, 2)      # __version__ is set by scripts/release.py
