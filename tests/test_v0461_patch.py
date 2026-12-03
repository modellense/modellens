# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.46.1 (patch, backlog 167, 169, 172, 174, 184): offline."""
from __future__ import annotations

import sqlite3

import pytest

from modellens import listing_paths as lp, plugin_api
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

M = "m-0461"


@pytest.fixture
def lens(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield lz
    lz.close()


# ---------------------------------------------------------------- 174
def test_174_a_keyed_listing_drops_the_kept_keyless_listing(lens):
    t = Target(kind="endpoint", location="https://h0461.example/v1", model_hint=M, api_style="openai")
    lens.upsert(t, [Evidence(field="deployment.available_models", value=["old"], confidence=0.9,
                             source="keyless:GET /models")])
    p = lens._store_partial(t, [Evidence(field="deployment.available_models", value=["new"], confidence=0.9,
                                         source="endpoint:GET /models")], {"status": None, "sent": 1})
    srcs = {e.source for e in p.evidence if e.field == "deployment.available_models"}
    assert srcs == {"endpoint:GET /models"} and p.get("deployment.available_models") == ["new"]


def test_174_without_a_listing_the_keyless_listing_stays(lens):
    t = Target(kind="endpoint", location="https://h0461b.example/v1", model_hint=M, api_style="openai")
    lens.upsert(t, [Evidence(field="deployment.available_models", value=["old"], confidence=0.9,
                             source="keyless:GET /models")])
    rows = [{"path": "/info", "auth": "key", "status": 404, "class": "not found"}]
    p = lens._store_partial(t, [Evidence(field="deployment.listing_paths", value=rows, confidence=0.9,
                                         source="catalogue:paths:key")])
    assert "keyless:GET /models" in {e.source for e in p.evidence}


# ---------------------------------------------------------------- 184
def test_184_auth_wall_note():
    rows = [{"path": f"/p{i}", "auth": "none", "status": 401, "class": "auth required"} for i in range(3)]
    assert lp.uniform_text(rows).startswith("every path answered alike (HTTP 401): the host asks for a key")
    rows405 = [dict(r, status=405, **{"class": "method not allowed"}) for r in rows]
    assert "asks for a key" not in lp.uniform_text(rows405)


# ---------------------------------------------------------------- 167
def test_167_find_by_target_non_default_port_and_query(lens):
    t = Target(kind="endpoint", location="https://port.example:8443/v1", model_hint=M)
    want = lens.upsert(t, [])
    st = lens.store
    assert st.find_by_target("endpoint", "HTTPS://PORT.example:8443/v1/", M).id == want.id
    assert st.find_by_target("endpoint", "https://port.example/v1", M) is None          # another port
    assert st.find_by_target("endpoint", "https://port.example:443/v1", M) is None
    assert st.find_by_target("endpoint", "https://port.example:8443/v1?x=1", M) is None  # a query is part of the key


# ---------------------------------------------------------------- 172
def test_172_host_details_status_unreadable(lens, monkeypatch):
    from modellens.hostinfo import store as hstore
    hstore.write({"host_lookup": [{"host": "api.h0461.example", "looked_at": "2026-12-01T00:00:00+00:00",
                                   "status": "ok", "addresses": []}]})
    url = "https://api.h0461.example/v1"
    r = plugin_api.host_details_status(url)
    assert r["unreadable"] is False and r["doc"] is not None and plugin_api.host_details(url) == r["doc"]

    def locked():
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(hstore, "read", locked)
    assert plugin_api.host_details_status(url) == {"doc": None, "unreadable": True}
    assert plugin_api.host_details(url) is None                   # the old accessor's contract is unchanged
    assert plugin_api.host_details_status("not a location") == {"doc": None, "unreadable": False}
