# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.20.4: an unreadable host-details store is never "not looked up" (backlog 172); the keyless panel says when
a kept auth was not learned by this check (backlog 175)."""
from __future__ import annotations

import sqlite3

import gfix
from mll_gui import flows, server
from test_keyless import URL, run_check
from test_keyless import served as kserved  # noqa: F401  (fixture)
from test_v0150 import EP_ID, LOC, seed, served, user_endpoints, write_host  # noqa: F401  (served is a fixture)


def test_172_unreadable_store_is_said_and_not_cached(served, lens, monkeypatch):
    from modellens.hostinfo import store as hstore
    app, rec, c = served
    user_endpoints()
    seed(lens)
    write_host()
    real = hstore.read

    def locked():
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(hstore, "read", locked)
    st, d = c.jget(f"/api/model/{EP_ID}/host")
    assert st == 200 and d["available"] is False and d["reason"] == server.UNREADABLE
    st, d = c.jget("/api/endpoint-host?name=exapi")
    assert st == 200 and d["reason"] == server.UNREADABLE
    st, d = c.jget("/api/endpoint-host?url=" + LOC)
    assert st == 200 and d["reason"] == server.UNREADABLE
    monkeypatch.setattr(hstore, "read", real)          # the same stamp: the unreadable answer was not cached
    st, d = c.jget(f"/api/model/{EP_ID}/host")
    assert st == 200 and d["available"] is True and d["doc"]["measured"]["countries"] == ["US"]


def test_172_core_accessor():
    from modellens import plugin_api
    assert plugin_api.host_details_status("https://nowhere.example/v1") == {"doc": None, "unreadable": False}


def test_175_kept_auth_is_marked_not_learned(kserved):
    app, rec, c, lens = kserved
    rec.job_lines = [("out", "  keyless (no key sent, 1 request): GET /models -> no answer; auth: not learned (no answer)")]
    doc, res = run_check(kserved, URL, style="openai")
    assert res["result"]["auth_learned"] is False and res["result"]["auth"] == "required (bearer)"
    rec.job_lines = [("out", "  keyless (no key sent, 1 request): GET /models -> HTTP 401; auth: required (bearer)")]
    doc, res = run_check(kserved, URL, style="openai")
    assert res["result"]["auth_learned"] is True
    from modellens import plugin_api   # 0.21.1 (backlog 187): the GUI's string is the core's
    assert flows.AUTH_NOT_LEARNED == plugin_api.KEYLESS_AUTH_NOT_LEARNED == "auth: not learned (no answer)"


def test_175_and_172_static_text():
    js = (gfix.STATIC if hasattr(gfix, "STATIC") else None)
    from pathlib import Path
    root = Path(server.__file__).parent / "static"
    adv = (root / "advanced.js").read_text()
    assert "kept from an earlier check; this one got no answer" in adv
    ep = (root / "endpoints.js").read_text()
    assert "cannot be read right now" in ep and "function unreadable(r)" in ep
