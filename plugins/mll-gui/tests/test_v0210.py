# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.21.0 (review M5): /api/endpoint-stats (in process, cached by host_stamp, never an
unreadable answer cached, an older core said plainly), `listed_countries` passed on, Look up new allowed."""
from __future__ import annotations

import sqlite3

from mll_gui import introspect, server
from test_v0150 import served, user_endpoints, write_host  # noqa: F401  (served is a fixture)


def test_g2_stats_route_reads_counts_and_caches(served, monkeypatch):
    from modellens import plugin_api
    app, rec, c = served
    user_endpoints(region="China (Beijing)")
    write_host(country="CN")
    calls = []
    real = plugin_api.endpoint_stats_status
    monkeypatch.setattr(plugin_api, "endpoint_stats_status", lambda: calls.append(1) or real())
    st, d = c.jget("/api/endpoint-stats")
    assert st == 200 and d["available"] is True
    doc = d["doc"]
    assert doc["endpoints"]["exapi"]["countries"] == ["CN"] and doc["endpoints"]["exapi"]["listed_countries"] == ["CN"]
    assert doc["regions"]["same"] == 1 and doc["by_holder"][0]["value"] == "Example Org"
    st, _ = c.jget("/api/endpoint-stats")
    assert st == 200 and len(calls) == 1                 # the same stamp: cached
    write_host(country="US")                             # the store changed: read again
    st, d = c.jget("/api/endpoint-stats")
    assert len(calls) == 2 and d["doc"]["regions"]["differs"] == 1
    st, d = c.jget("/api/endpoint-stats?x=1")
    assert st == 400


def test_g2_unreadable_not_cached_and_older_core(served, monkeypatch):
    from modellens import plugin_api
    from modellens.hostinfo import store as hstore
    app, rec, c = served
    user_endpoints()
    write_host()
    real = hstore.read

    def locked():
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(hstore, "read", locked)
    st, d = c.jget("/api/endpoint-stats")
    assert st == 200 and d == {"available": False, "reason": server.UNREADABLE, "unreadable": True}   # 0.21.1 (backlog 189)
    monkeypatch.setattr(hstore, "read", real)
    st, d = c.jget("/api/endpoint-stats")
    assert d["available"] is True
    monkeypatch.delattr(plugin_api, "endpoint_stats_status")
    app.host_cache.clear()
    st, d = c.jget("/api/endpoint-stats")
    assert d == {"available": False, "reason": server.STATS_NEEDS}


def test_g2_listed_countries_passed_on(served, monkeypatch):
    app, rec, c = served
    monkeypatch.setattr(app.flows, "_endpoints", lambda: ([{"name": "a", "base_url": "https://a.example/v1",
                                                            "region": "China", "listed_countries": ["CN", 3, None]}], None))
    assert app.endpoints()["endpoints"][0]["listed_countries"] == ["CN"]


def test_g1_lookup_new_is_a_direct_run_with_the_new_flag():
    assert ("endpoints", "lookup") in introspect.DIRECT_RUN
    from modellens import plugin_api
    tree = plugin_api.command_tree()
    cmd = next(c for g in tree for c in g["commands"] if c["path"] == ["endpoints", "lookup"])
    assert "only_new" in {p["name"] for p in cmd["params"]}
