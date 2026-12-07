# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.15.0 (plan, lite; requires modellens 0.42.1): host details in the workbench,
server side. AT2 `/api/model/<id>/host`, AT3 its cache (keyed by `plugin_api.host_stamp`), AT4 `/api/reads/endpoints`
rows with `measured`/`local`, AT5 `/api/endpoint-host`, AT6 Look up through plan → confirm. The page side is in
tests/js/v0150.test.js."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
import yaml

import gfix
from test_static import FORBIDDEN

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"
EP_ID = "abcdef012345"
FILE_ID = "0123456789ab"
LOC = "https://api.example.com/v1"
CLEAN = "https://api.example.com/v1"          # reads.clean_location: what the page shows and Look up sends


def home() -> Path:
    return Path(os.environ["MODELLENS_HOME"])


def user_endpoints(region="US"):
    home().mkdir(parents=True, exist_ok=True)
    doc = {"version": 1, "endpoints": [{"name": "exapi", "base_url": LOC, "api_style": "openai", "auth": "bearer",
                                        "region": region}]}
    (home() / "endpoints.yaml").write_text(yaml.safe_dump(doc))


def write_host(country="US", host="api.example.com", at="2026-11-29T00:00:00+00:00"):
    from modellens.hostinfo import store as hstore
    home().mkdir(parents=True, exist_ok=True)
    hstore.write({"host_lookup": [{"host": host, "looked_at": at, "status": "ok", "domain": "example.com",
                                   "addresses": [{"address": "192.0.2.10", "class": "public"}]}],
                  "ip_rdap": [{"address": "192.0.2.10", "cidr": "192.0.2.0/24", "name": "EX-NET", "holder": "Example Org",
                               "country": country, "registry": "arin", "looked_at": at, "result": "ok"}],
                  "domain_rdap": [{"domain": "example.com", "registrar": "Example Registrar", "created": "2001-01-01",
                                   "expires": "2030-01-01", "nameservers": ["ns1.example.com"], "looked_at": at,
                                   "result": "ok"}]})


def seed(lens, pid=EP_ID, kind="endpoint", location=LOC):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    t = Target(kind=kind, location=location, model_hint="m" if kind == "endpoint" else None,
               api_style="openai" if kind == "endpoint" else None)
    p = build_profile(t, [Evidence(field="identity.family", value="llama", confidence=0.5, source="user")])
    p.id = pid
    return lens.store.save(p)


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


# ---------------------------------------------------------------- AT2
def test_at2_model_host_doc_not_looked_up_and_file(served, lens, monkeypatch):
    from modellens import plugin_api
    app, rec, c = served
    user_endpoints()
    seed(lens)
    seed(lens, FILE_ID, kind="file", location="/models/llama")
    st, d = c.jget(f"/api/model/{EP_ID}/host")
    assert st == 200 and d["available"] is False and d["reason"] == "not looked up" and d["location"] == CLEAN
    write_host()
    st, d = c.jget(f"/api/model/{EP_ID}/host")
    assert st == 200 and d["available"] is True
    assert d["doc"] == json.loads(json.dumps(plugin_api.host_details(LOC)))
    assert d["doc"]["endpoint"]["name"] == "exapi" and d["doc"]["measured"]["countries"] == ["US"]
    called = []
    monkeypatch.setattr(plugin_api, "host_details", lambda loc: called.append(loc))
    monkeypatch.setattr(plugin_api, "host_details_status", lambda loc: called.append(loc))
    st, d = c.jget(f"/api/model/{FILE_ID}/host")
    assert st == 200 and d == {"available": False, "reason": "file profile", "model_id": FILE_ID} and called == []
    assert c.jget("/api/model/ffffffffffff/host")[0] == 404
    assert c.jget("/api/model/XYZ/host")[0] == 400
    st, _, _ = c.get(f"/api/model/{EP_ID}/host", headers={"Origin": "http://evil.example"})
    assert st == 403
    assert rec.captures == [] and rec.started == []


def test_at2_query_in_location_and_broken_overlay_no_500(served, lens):
    app, rec, c = served
    seed(lens, location=LOC + "?x=1")
    write_host()
    st, d = c.jget(f"/api/model/{EP_ID}/host")
    assert st == 200 and d["available"] is True and d["doc"]["host"] == "api.example.com"
    assert d["location"] == CLEAN                  # the clean location (what Look up sends)
    (home() / "endpoints.yaml").write_text("version: 1\nendpoints: [ {name: 'BAD NAME'} ]\n")
    st, d = c.jget(f"/api/model/{EP_ID}/host")
    assert st == 200 and d["available"] is True and d["doc"]["endpoint"] is None


def test_at2_local_server_has_no_look_up(served, lens):
    app, rec, c = served
    seed(lens, location="http://127.0.0.1:11434/v1")
    st, d = c.jget(f"/api/model/{EP_ID}/host")
    assert st == 200 and d["available"] is False and d["reason"] == "local server"


# ---------------------------------------------------------------- AT3
def test_at3_store_write_and_overlay_edit_change_the_reply(served, lens, monkeypatch):
    from modellens import plugin_api
    app, rec, c = served
    user_endpoints("US")
    seed(lens)
    write_host("US")
    real, calls = plugin_api.host_details_status, []   # mll-gui 0.20.4: reads go through host_details_status
    monkeypatch.setattr(plugin_api, "host_details_status", lambda loc: calls.append(loc) or real(loc))
    d1 = c.jget(f"/api/model/{EP_ID}/host")[1]
    assert c.jget(f"/api/model/{EP_ID}/host")[1] == d1 and len(calls) == 1         # cached
    write_host("NL")                                                                 # a store write, no profile change
    d2 = c.jget(f"/api/model/{EP_ID}/host")[1]
    assert d2["doc"]["measured"]["countries"] == ["NL"] and len(calls) == 2
    user_endpoints("Singapore")                                                      # an overlay edit
    d3 = c.jget(f"/api/model/{EP_ID}/host")[1]
    assert d3["doc"]["endpoint"]["region"] == "Singapore" and d3["doc"]["measured"]["compared"] == "differs"
    assert c.jget(f"/api/endpoint-host?name=exapi")[1]["doc"]["endpoint"]["region"] == "Singapore"


def test_m2_no_cache_while_a_lookup_job_runs(served, lens, monkeypatch):
    from modellens import plugin_api
    app, rec, c = served
    seed(lens)
    write_host()
    real, calls = plugin_api.host_details_status, []   # mll-gui 0.20.4: reads go through host_details_status
    monkeypatch.setattr(plugin_api, "host_details_status", lambda loc: calls.append(loc) or real(loc))
    rec.hold = True
    assert c.jpost("/api/run", {"path": ["endpoints", "lookup"], "values": {"targets": ["exapi"]}})[0] == 200
    c.jget(f"/api/model/{EP_ID}/host")
    c.jget(f"/api/model/{EP_ID}/host")
    assert len(calls) == 2                         # read while `endpoints lookup` runs: never cached
    rec.release(0)


# ---------------------------------------------------------------- AT4
def test_at4_endpoint_rows_carry_measured_and_local(served):
    app, rec, c = served
    rows = [dict(r) for r in gfix.ENDPOINTS]
    m = {"countries": ["US"], "looked_at": "2026-11-29T00:00:00+00:00", "compared": "same", "note": "n"}
    rows[0]["measured"] = m
    for r in rows[1:]:
        r["measured"] = None
    rec.on(lambda a: a[:2] == ["endpoints", "--json"], 0, rows)
    st, d = c.jget("/api/reads/endpoints")
    assert st == 200 and d["error"] is None
    old = {"name", "location", "base_url", "style", "auth", "region", "origin"}
    assert all(old <= set(r) for r in d["endpoints"])
    assert d["endpoints"][0]["measured"] == m and all(r["measured"] is None for r in d["endpoints"][1:])
    assert [r["local"] for r in d["endpoints"]] == [False, False, True, True]
    assert d["endpoints"][0]["name"] == "anthropic" and d["endpoints"][0]["location"] == "https://api.anthropic.com/v1"


# ---------------------------------------------------------------- AT5
def test_at5_endpoint_host_by_name_in_process(served, lens, monkeypatch):
    app, rec, c = served
    user_endpoints()
    write_host()
    lock = app.capturing["/api/reads/endpoints"]
    assert lock.acquire(blocking=False)            # the capture slot is busy: the host read never needs it
    try:
        st, d = c.jget("/api/endpoint-host?name=exapi")
    finally:
        lock.release()
    assert st == 200 and d["available"] is True and d["doc"]["host"] == "api.example.com"
    for bad in ("nope-nope", "https://api.example.com/v1", "api.example.com", "EXAPI", "x" * 65, ""):
        st, _ = c.jget("/api/endpoint-host?name=" + bad.replace(":", "%3A").replace("/", "%2F"))
        assert st in (400, 404), bad
    assert c.jget("/api/endpoint-host?name=nope-nope")[0] == 404
    assert c.jget("/api/endpoint-host?name=ollama") == (200, {"available": False, "name": "ollama",      # 0.19.2 (G2)
                                                              "reason": "local server"})
    assert c.jget("/api/endpoint-host?name=https%3A%2F%2Fapi.example.com%2Fv1")[0] == 404
    assert rec.captures == [] and rec.started == []
    st, _, _ = c.get("/api/endpoint-host?name=exapi", headers={"Sec-Fetch-Site": "cross-site"})
    assert st == 403


# ---------------------------------------------------------------- AT6
@pytest.mark.parametrize("values,argv", [({"targets": ["exapi"]}, ["--", "exapi"]),
                                         ({"targets": [LOC]}, ["--", LOC]),
                                         ({"all_": True}, ["--all"])])
def test_at6_look_up_runs_at_once(served, values, argv):
    """Owner 2026-11-29: `endpoints lookup` (keyless DNS + RDAP) runs at once through /api/run, never a plan."""
    app, rec, c = served
    st, run = c.jpost("/api/run", {"path": ["endpoints", "lookup"], "values": values})
    assert st == 200, run
    assert rec.started == [["endpoints", "lookup", *argv]] and rec.captures == []
    st, d = c.jpost("/api/plan", {"path": ["endpoints", "lookup"], "values": values})
    assert st == 409                               # runs through /api/run


def test_at6_plan_only_never_from_the_client(served):
    app, rec, c = served
    st, d = c.jpost("/api/run", {"path": ["endpoints", "lookup"], "values": {"all_": True, "plan_only": True}})
    assert st != 200 and rec.started == []


# ---------------------------------------------------------------- static rules and the floor
def test_new_script_listed_and_clean():
    from mll_gui import server
    assert "endpoints.js" in server.SCRIPTS and "/endpoints.js" in server.FILES
    html = (STATIC / "index.html").read_text()
    assert '<script src="/endpoints.js" defer></script>' in html
    assert html.index("/endpoints.js") < html.index("/workspace.js")
    src = (STATIC / "endpoints.js").read_text()
    for bad in FORBIDDEN:
        assert bad not in src, bad
    assert "requestAnimationFrame" not in src and "setTimeout" not in src and "setInterval" not in src


def test_requires_core_0421():
    text = (ROOT / "pyproject.toml").read_text()
    assert '"modellens>=0.54.0"' in text      # 0.35.0: core 0.54.0 (special_categories, profile_inputs)
