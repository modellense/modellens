# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Host, Origin (no Referer fallback), exact media type, body cap, POST-only runs, headers on every
response, escaped error pages, nothing logged, 127.0.0.1 only. The subprocess layer is a recorder: nothing is run."""
import json
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "mll_gui"
RUN_ROUTES = ["/api/run", "/api/plan", "/api/confirm", "/api/keyless", "/api/remove/dry-run", "/api/remove/confirm"]
CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def _rec(gui_client):
    return gui_client


@pytest.fixture
def served(lens):
    import gfix
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def _list_body():
    return {"path": ["list"], "values": {}}


@pytest.mark.parametrize("host", ["evil.example:{p}", "127.0.0.1", "localhost", "127.0.0.1:1", "0.0.0.0:{p}",
                                  "[::1]:{p}", "127.0.0.1:{p}.evil.example", "LOCALHOST:{p}x", ""])
def test_host_must_be_exact(served, host):
    app, rec, c = served
    h = host.format(p=c.port)
    st, hs, body = c.raw("GET", "/", None, {"Host": h})
    assert st == 403
    st, _, _ = c.raw("POST", "/api/run", json.dumps(_list_body()).encode(),
                     {"Host": h, "Origin": f"http://{h}", "Content-Type": "application/json"})
    assert st == 403
    assert rec.started == [] and rec.captures == []


def test_both_loopback_names_accepted(served):
    app, rec, c = served
    for h in (f"127.0.0.1:{c.port}", f"localhost:{c.port}"):
        st, _, _ = c.raw("GET", "/", None, {"Host": h})
        assert st == 200
        st, _, _ = c.raw("POST", "/api/run", json.dumps(_list_body()).encode(),
                         {"Host": h, "Origin": f"http://{h}", "Content-Type": "application/json"})
        assert st == 200
    assert len(rec.started) == 2


@pytest.mark.parametrize("origin", [None, "null", "http://evil.example", "http://127.0.0.1:1", "https://127.0.0.1:{p}",
                                    "http://localhost:{p}"])   # the last: Host is 127.0.0.1, so Origin must match it
def test_post_needs_matching_origin(served, origin):
    app, rec, c = served
    o = origin.format(p=c.port) if origin else None
    st, _, _ = c.post("/api/run", _list_body(), {"Origin": o})
    assert st == 403
    assert rec.started == []


def test_referer_is_no_fallback(served):
    app, rec, c = served
    st, _, _ = c.post("/api/run", _list_body(), {"Origin": None, "Referer": f"http://127.0.0.1:{c.port}/"})
    assert st == 403
    assert rec.started == []


@pytest.mark.parametrize("ctype", [None, "text/plain", "application/x-www-form-urlencoded", "multipart/form-data",
                                   "application/json-patch+json", "application/jsonx", "text/json"])
def test_media_type_exact(served, ctype):
    app, rec, c = served
    st, _, _ = c.post("/api/run", _list_body(), {"Content-Type": ctype})
    assert st == 415
    assert rec.started == []


def test_media_type_with_parameters_ok(served):
    app, rec, c = served
    st, _, _ = c.post("/api/run", _list_body(), {"Content-Type": "Application/JSON; charset=utf-8"})
    assert st == 200


def test_body_cap(served):
    app, rec, c = served
    big = json.dumps({"path": ["list"], "values": {"family": "x" * (64 * 1024)}}).encode()
    st, _, _ = c.post("/api/run", big)
    assert st == 413
    st, _, _ = c.raw("POST", "/api/run", b"{}", {"Origin": f"http://{c.host}", "Content-Type": "application/json",
                                                 "Content-Length": str(10 ** 9)})
    assert st == 413
    assert rec.started == []


def test_bad_json_and_non_object(served):
    app, rec, c = served
    for body in (b"{", b"[]", b'"x"', b"\xff\xfe"):
        st, _, _ = c.post("/api/run", body)
        assert st == 400
    assert rec.started == []


@pytest.mark.parametrize("route", RUN_ROUTES)
def test_get_on_run_routes_is_405(served, route):
    app, rec, c = served
    st, hs, _ = c.get(route + "?path=list")
    assert st == 405
    assert "POST" in hs.get("allow", "")
    assert rec.started == [] and rec.captures == []


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "OPTIONS", "TRACE"])
def test_other_methods_405(served, method):
    app, rec, c = served
    st, _, _ = c.raw(method, "/api/run", b"{}", {"Origin": f"http://{c.host}", "Content-Type": "application/json"})
    assert st == 405
    assert rec.started == []


def _check_headers(hs, frame=""):
    assert hs["content-security-policy"] == CSP + frame
    assert hs["x-content-type-options"] == "nosniff"
    assert hs["referrer-policy"] == "no-referrer"
    assert hs["x-frame-options"] == "DENY"
    assert hs["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in hs


def test_headers_on_every_response(served):
    app, rec, c = served
    cases = [c.get("/"), c.get("/core.js"), c.get("/app.css"), c.get("/api/tree"), c.get("/nope"),
             c.get("/api/run"), c.raw("GET", "/", None, {"Host": "evil:1"}), c.post("/api/run", _list_body()),
             c.post("/api/run", _list_body(), {"Origin": "http://evil"}), c.post("/api/run", b"{")]
    for i, (st, hs, _) in enumerate(cases):           # 0.55.0: the page itself (case 0) may frame this server's /skin/ paths
        _check_headers(hs, "" if i else f"; frame-src http://{c.host}/skin/")
    st, hs, _ = c.get("/core.js")
    assert hs["content-type"].startswith("text/javascript")
    st, hs, _ = c.get("/app.css")
    assert hs["content-type"].startswith("text/css")


def test_error_pages_escaped(served):
    app, rec, c = served
    st, hs, body = c.get("/%3Cscript%3Ealert(1)%3C/script%3E")
    assert st == 404
    assert b"<script>alert" not in body
    st, hs, body = c.get("/<script>x</script>&amp;")
    assert st == 404 and b"<script>x" not in body


def test_no_static_traversal(served):
    app, rec, c = served
    for p in ("/../__init__.py", "/static/../server.py", "/%2e%2e/server.py", "/app.js/..", "/server.py"):
        st, _, body = c.get(p)
        assert st == 404, p
        assert b"import" not in body


def test_nothing_logged(served, capfd):
    app, rec, c = served
    c.get("/")
    c.get("/nope?secret=sk-should-not-appear-anywhere")
    c.post("/api/run", _list_body())
    out, err = capfd.readouterr()
    assert "GET" not in err and "sk-should" not in err and "POST" not in err


def test_bind_is_literal_loopback_and_no_reuse(lens):
    import gfix
    from mll_gui import server
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    try:
        assert srv.server_address[0] == "127.0.0.1"
        assert server.Server.allow_reuse_address is False
    finally:
        gfix.stop(srv)


def test_no_wildcard_address_anywhere():
    text = "\n".join(p.read_text() for p in SRC.rglob("*.py"))
    assert "0.0.0.0" not in text and "'::'" not in text and '"::"' not in text
    assert re.search(r"--host", text) is None
