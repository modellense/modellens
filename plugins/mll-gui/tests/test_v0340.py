# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.34.0 (plan): `GET /api/ping` answers in
process with the GUI's version and an instance token made once per server process, behind the same checks as every
`/api/` GET; serverwatch.js is served and loaded right after core.js."""
import re
from pathlib import Path

import pytest

import gfix
from mll_gui import __version__, server

STATIC = Path(server.__file__).parent / "static"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def test_ping_answers_version_and_a_stable_instance(served):
    app, rec, c = served
    st, a = c.jget("/api/ping")
    st2, b = c.jget("/api/ping")
    assert st == st2 == 200
    assert a == {"ok": True, "version": __version__, "instance": a["instance"]}
    assert a["instance"] == b["instance"] == app.instance
    assert re.fullmatch(r"[A-Za-z0-9_-]{12}", a["instance"])
    assert rec.captures == [] and rec.started == []


def test_another_server_process_has_another_instance(lens):
    a = server.App(lens, runner=gfix.Recorder())
    b = server.App(lens, runner=gfix.Recorder())
    assert a.instance != b.instance


@pytest.mark.parametrize("headers", [{"Origin": "http://evil.example"}, {"Origin": "null"},
                                     {"Sec-Fetch-Site": "cross-site"}, {"Host": "evil.example:1"}])
def test_ping_is_refused_like_every_api_get(served, headers):
    app, rec, c = served
    st, hs, _ = c.get("/api/ping", headers=headers)
    assert st in (400, 403, 421), st


def test_ping_sends_the_page_headers_and_no_store(served):
    app, rec, c = served
    st, hs, _ = c.get("/api/ping")
    assert st == 200
    assert "no-store" in hs.get("cache-control", "")
    assert "content-security-policy" in hs


def test_serverwatch_is_served_and_loaded_after_core():
    assert server.SCRIPTS[:2] == ("core.js", "serverwatch.js")
    assert server.FILES["/serverwatch.js"] == ("serverwatch.js", "text/javascript; charset=utf-8")
    html = (STATIC / "index.html").read_text()
    i, j, k = (html.index(f'src="/{n}"') for n in ("core.js", "serverwatch.js", "router.js"))
    assert i < j < k
    load = (Path(__file__).parent / "js" / "load.js").read_text()
    assert '"core.js", "serverwatch.js", "router.js"' in load
