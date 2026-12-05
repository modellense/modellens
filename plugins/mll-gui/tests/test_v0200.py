# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.20.0 (plan): the Proxy view. A1-A9 and the adversarial
inputs. Stubs from scripts/proxy_stub.py, loopback only; a throwaway home and DB per test (conftest). Every wait is a
Condition, an Event or a thread join with a bound (no polling, no sleeps)."""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import gfix
from mll_gui import argv as argv_mod
from mll_gui import introspect, jobs, proxyaccess, proxyflows, server

ROOT = Path(__file__).resolve().parents[3]
KEY = gfix.KEY
SHAPE = "sk-shapedsecretabcdefghij0123"           # a key shape `scrub` masks on its own
CHAIN = "c" * 64
ALIAS = "key-a1b2c3d4e5f6"


def _stubmod():
    import importlib.util
    if "proxy_stub" not in sys.modules:
        spec = importlib.util.spec_from_file_location("proxy_stub", ROOT / "scripts" / "proxy_stub.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["proxy_stub"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["proxy_stub"]


def seed(extra_rows=()):
    """A proxy store with two ended sessions (s-a: 2 requests, a tool call twice; s-b: 1) and its chain/hash/alias."""
    from mll_proxy import store
    st = store.Store()
    try:
        st.session("s-a", "https://api.example.test/v1", "openai", "public")
        st.key_alias("s-a", ALIAS)
        base = {"session": "s-a", "ms": 12.5, "first_byte_ms": 3.0, "method": "POST", "status": 200, "outcome": "ok",
                "path": "/chat/completions", "stream": 0, "include_usage": 0, "model": "m1", "reply_model": "m1-2025",
                "reply_provider": None, "input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 50,
                "cache_write_tokens": 0, "usage_reported": 1, "chain": CHAIN, "tool_calls": 1, "notes": "sse"}
        st.request(base, [{"name": "run", "args": '{"cmd":"x"}'}])
        st.request({**base, "reply_model": "m1-2026"}, [{"name": "run", "args": '{"cmd":"x"}'}])
        for r in extra_rows:
            st.request({**base, **r}, r.get("_calls", []))
        st.end("s-a")
        st.session("s-b", "http://127.0.0.1:9/v1", "anthropic", "loopback")
        st.request({**base, "session": "s-b", "chain": None, "tool_calls": 0}, [])
        st.end("s-b")
        hashes = [h for (h,) in st.con.execute("SELECT args_hash FROM proxy_tool_call")]
    finally:
        st.close()
    return hashes


def served(lens, prec=None, rec=None, tree=None):
    rec = rec or gfix.Recorder()
    prec = prec or gfix.Recorder()
    app, srv, c = gfix.serve(lens, rec, tree=tree, proxy_runner=prec)
    return app, srv, c, rec, prec


@pytest.fixture
def px(lens):
    app, srv, c, rec, prec = served(lens)
    try:
        yield app, c, rec, prec
    finally:
        gfix.stop(srv)


def base_line(port=4321, session="s1", v1=True):
    return f"mll proxy: http://127.0.0.1:{port}{'/v1' if v1 else ''} -> http://127.0.0.1:9/v1 (session {session}; Ctrl-C stops it)"


def start_held(c, prec, session="s1", lines=()):
    prec.hold = True
    prec.job_lines = [("out", base_line(session=session)), *lines]
    st, d = c.jpost("/api/proxy/start", {"upstream": "stubby", "session": session})
    assert st == 200, d
    st, d = c.jpost("/api/proxy/confirm", {"token": d["token"]})
    assert st == 200, d
    return d


# ---------------------------------------------------------------- A1: the capability gate
def test_a1_without_mll_proxy_status_says_so_and_routes_404(lens, monkeypatch):
    monkeypatch.delitem(lens.ext, "proxy")
    app, srv, c, rec, prec = served(lens)
    try:
        st, d = c.jget("/api/proxy/status")
        assert st == 200 and d["available"] is False and "not loaded" in d["reason"]
        for path in ("/api/proxy/sessions", "/api/proxy/report?session=s-a", "/api/proxy/requests?session=s-a"):
            st, d = c.jget(path)
            assert st == 404 and "not loaded" in d["error"] and d["available"] is False, path
        st, d = c.jpost("/api/proxy/start", {"upstream": "stubby"})
        assert st == 404 and "not loaded" in d["error"]
        assert prec.started == [] and rec.captures == []
    finally:
        gfix.stop(srv)


def test_a1_mll_proxy_without_read_api_names_0_1_4(lens, monkeypatch):
    monkeypatch.setitem(lens.ext, "proxy", {"ready": True})          # mll-proxy 0.1.3's state: a plain dict
    app, srv, c, rec, prec = served(lens)
    try:
        st, d = c.jget("/api/proxy/status")
        assert d["available"] is False and "0.1.4" in d["reason"]
        st, d = c.jget("/api/proxy/sessions")
        assert st == 404 and "0.1.4" in d["error"]
    finally:
        gfix.stop(srv)


def test_a1_broken_accessor_degrades(lens, monkeypatch):
    class Bad(dict):
        def read_api(self):
            raise RuntimeError("boom")
    monkeypatch.setitem(lens.ext, "proxy", Bad())
    assert proxyaccess.accessor(lens) == (None, proxyaccess.FAILED)


def test_a1_with_mll_proxy_loaded(px):
    app, c, rec, prec = px
    st, d = c.jget("/api/proxy/status")
    assert st == 200 and d["available"] is True and d["reason"] is None and d["run"] is None
    assert "single-user" in d["warning"] and "/v1" in d["base_url_rule"]


def test_session_pattern_is_mll_proxys_own():
    import mll_proxy
    from mll_proxy import read_api
    assert proxyaccess.SESSION_PATTERN == mll_proxy.SESSION_RE.pattern == read_api.SESSION_PATTERN
    assert proxyaccess.session_re(None).pattern == proxyaccess.SESSION_PATTERN
    assert proxyaccess.session_re(read_api).pattern == read_api.SESSION_PATTERN


# ---------------------------------------------------------------- A2: reads equal the CLI's
def cli_json(*args):
    env = dict(os.environ)
    r = subprocess.run([*argv_mod.PREFIX, "--db", os.path.join(os.environ["MODELLENS_HOME"], "..", "cli.db"), *args],
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a2_sessions_report_requests_match_the_cli_and_read_api(px):
    app, c, rec, prec = px
    seed()
    st, d = c.jget("/api/proxy/sessions")
    assert st == 200
    want = cli_json("proxy", "sessions", "--json")["sessions"]
    assert [{k: v for k, v in r.items() if k != "key_alias"} | {"running_here": False} for r in want] == d["sessions"]
    for sid in ("s-a", "s-b"):
        st, d = c.jget(f"/api/proxy/report?session={sid}")
        assert st == 200 and d["live"] is False
        want = cli_json("proxy", "report", sid, "--json")
        want.pop("key_alias")
        assert d["report"] == want
    from mll_proxy import read_api
    st, d = c.jget("/api/proxy/requests?session=s-a&after=0")
    raw = read_api.requests("s-a")
    assert d["last"] == raw["last"] and d["live"] is False and len(d["rows"]) == 2
    for got, r in zip(d["rows"], raw["rows"]):
        assert got == {**r, **{k: bool(r[k]) for k in ("stream", "include_usage", "usage_reported")}}
    st, d = c.jget(f"/api/proxy/requests?session=s-a&after={raw['rows'][0]['id']}")
    assert [r["id"] for r in d["rows"]] == [raw["rows"][1]["id"]]
    st, d = c.jget("/api/proxy/report?session=nosuch")
    assert st == 404


def test_a2_no_store_reads_empty_and_creates_nothing(px):
    app, c, rec, prec = px
    from mll_proxy import store
    assert c.jget("/api/proxy/sessions") == (200, {"sessions": []})
    assert c.jget("/api/proxy/requests?session=s-a")[1] == {"rows": [], "last": 0, "live": False}
    assert not store.folder(create=False).exists()


# ---------------------------------------------------------------- A3: no hash or key alias leaves
def test_a3_no_chain_args_hash_or_key_alias_in_any_reply(px):
    app, c, rec, prec = px
    hashes = seed()
    assert hashes and all(len(h) == 64 for h in hashes)
    bodies = [c.get(p)[2] for p in ("/api/proxy/status", "/api/proxy/sessions", "/api/proxy/report?session=s-a",
                                    "/api/proxy/report?session=s-b", "/api/proxy/requests?session=s-a",
                                    "/api/proxy/requests?session=s-b")]
    for b in bodies:
        assert CHAIN.encode() not in b and ALIAS.encode() not in b and b"key_alias" not in b and b'"chain"' not in b
        assert not any(h.encode() in b for h in hashes) and b"args_hash" not in b


# ---------------------------------------------------------------- A4: scrub, escape, cut (values and keys)
def test_a4_secret_values_and_keys_masked_control_characters_escaped(px):
    app, c, rec, prec = px
    seed(extra_rows=[{"path": "/v1/" + KEY, "model": SHAPE, "reply_model": "evil\x1b[31m‮", "notes": "x" * 500,
                      "_calls": [{"name": SHAPE, "args": "{}"}, {"name": "ok\x07", "args": "{}"}]},
                     {"reply_model": SHAPE}])
    st, d = c.jget("/api/proxy/requests?session=s-a")
    row = d["rows"][2]
    assert row["path"] == "(masked)" and row["model"] == "(masked)"
    assert "\x1b" not in row["reply_model"] and ("\\x1b" in row["reply_model"] or "\\u001b" in row["reply_model"])
    assert len(row["notes"]) == 200
    assert [t["name"] for t in row["tools"]][0] == "(masked)" and "\x07" not in row["tools"][1]["name"]
    st, d = c.jget("/api/proxy/report?session=s-a")
    rep = d["report"]
    assert "(masked)" in rep["reply_models"] and SHAPE not in json.dumps(rep)
    assert rep["tool_calls"]["names"]["(masked)"] == 1 and sum(rep["tool_calls"]["names"].values()) == 4
    assert not any("\x1b" in k or "\x07" in k for k in [*rep["reply_models"], *rep["tool_calls"]["names"]])
    _, _, raw = c.get("/api/proxy/requests?session=s-a")
    assert KEY.encode() not in raw and SHAPE.encode() not in raw


def test_a4_clean_masks_dict_keys_and_merges_counts(px):
    app, c, rec, prec = px
    assert app.proxy._counts({SHAPE: 2, "sk-anothershapedvalue0123456": 3, "a\nb": 1}, 80) == {"(masked)": 5,
                                                                                               "a\\nb": 1}
    assert app.proxy._c("x" * 300, 120) == "x" * 120 and app.proxy._c(None, 5) is None


# ---------------------------------------------------------------- A5: preview → token → confirm; refusals
def test_a5_preview_starts_nothing_and_confirm_needs_the_token(px):
    app, c, rec, prec = px
    st, d = c.jpost("/api/proxy/start", {"upstream": "https://api.example.test/v1", "style": "openai", "port": 0,
                                         "session": "gui-a"})
    assert st == 200 and d["token"] and prec.started == []
    assert "--events" in d["cmdline"] and "--stop-on-stdin-eof" in d["cmdline"] and "--session=gui-a" in d["cmdline"]
    assert d["upstream"] == "https://api.example.test/v1" and "single-user" in d["warning"]
    assert c.jpost("/api/proxy/confirm", {"token": "nope"})[0] == 409
    assert c.jpost("/api/proxy/confirm", {"token": d["token"], "upstream": "x"})[0] == 400
    assert prec.started == []
    assert c.get("/api/proxy/start")[0] == 405 and c.get("/api/proxy/confirm")[0] == 405


@pytest.mark.parametrize("body,needle", [
    ({"upstream": "https://user:pw@api.example.test/v1", "style": "openai"}, "user info"),
    ({"upstream": "https://api.example.test/v1?x=1", "style": "openai"}, "user info"),
    ({"upstream": "https://api.example.test/v1#f", "style": "openai"}, "user info"),
    ({"upstream": "http://api.example.test/v1", "style": "openai"}, "loopback"),
    ({"upstream": "ftp://api.example.test/v1", "style": "openai"}, "http(s)"),
    ({"upstream": "https://api.example.test/v1"}, "style"),
    ({"upstream": "nosuchendpoint"}, "not a known endpoint"),
    ({"upstream": KEY}, "secret"),
    ({"upstream": "https://api.example.test/" + KEY, "style": "openai"}, "secret"),
    ({"upstream": SHAPE}, "secret"),
    ({"upstream": "https://api.example.test /v1", "style": "openai"}, "space"),
    ({"upstream": "stubby\n--port=1"}, "space"),
    ({"upstream": "user@stubby"}, "known endpoint name"),
    ({"upstream": "x" * 5000}, "longer"),
    ({"upstream": ""}, "needed"),
    ({"upstream": 5}, "needed"),
    ({"upstream": "stubby", "style": "gemini"}, "style"),
    ({"upstream": "stubby", "port": 65536}, "port"),
    ({"upstream": "stubby", "port": -1}, "port"),
    ({"upstream": "stubby", "port": "80a"}, "port"),
    ({"upstream": "stubby", "port": True}, "port"),
    ({"upstream": "stubby", "session": "../x"}, "session"),
    ({"upstream": "stubby", "session": "Upper"}, "session"),
    ({"upstream": "stubby", "session": "a" * 41}, "session"),
    ({"upstream": "stubby", "extra": 1}, "unexpected"),
])
def test_a5_bad_start_values_refused_without_echo(px, body, needle):
    app, c, rec, prec = px
    st, _, raw = c.post("/api/proxy/start", body)
    d = json.loads(raw)
    assert st == 400 and needle in d["error"], d
    up = body.get("upstream")
    if isinstance(up, str) and len(up) > 6:
        assert up.encode() not in raw and KEY.encode() not in raw
    assert prec.started == []


def test_a5_the_guis_own_port_is_refused_as_port_and_upstream(px):
    app, c, rec, prec = px
    st, d = c.jpost("/api/proxy/start", {"upstream": "stubby", "port": app.port})
    assert st == 400 and "GUI's own port" in d["error"]
    for host in ("127.0.0.1", "localhost"):
        st, d = c.jpost("/api/proxy/start", {"upstream": f"http://{host}:{app.port}/v1", "style": "openai"})
        assert st == 400 and "GUI's own address" in d["error"]


def test_a5_mll_proxys_own_exit_2_is_shown_as_failed(px):
    app, c, rec, prec = px
    prec.job_code = 2
    prec.job_lines = [("err", "Usage: mll proxy run [OPTIONS]"), ("err", "Error: the upstream must be an http(s) URL")]
    st, d = c.jpost("/api/proxy/start", {"upstream": "stubby"})
    st, d = c.jpost("/api/proxy/confirm", {"token": d["token"]})
    assert st == 200 and d["run"]["state"] == "failed" and d["run"]["base_url"] is None
    assert "Error: the upstream must be an http(s) URL" in d["run"]["error"] and d["run"]["exit"] == 2


def test_a5_confirm_runs_the_previewed_argv_and_learns_the_base_url(px):
    app, c, rec, prec = px
    d = start_held(c, prec, session="s1", lines=[("out", "mll proxy: http://127.0.0.1:9999/v1 -> x (session zz; Ctrl-C stops it)")])
    assert prec.started == [["proxy", "run", "--upstream=stubby", "--port=0", "--session=s1", "--events",
                             "--stop-on-stdin-eof"]]
    run = d["run"]
    assert run["state"] == "running" and run["base_url"] == "http://127.0.0.1:4321/v1" and run["session"] == "s1"
    assert run["served"] == ["s1"] and run["style"] == "openai"                 # the first matching line only (m4)
    st, s = c.jget("/api/proxy/status")
    assert s["run"]["job"] == d["job"]
    prec.release(130)


# ---------------------------------------------------------------- A7: one proxy, its own slot
def test_a7_one_gui_proxy_at_a_time_and_the_run_slot_stays_free(px):
    app, c, rec, prec = px
    start_held(c, prec)
    st, d = c.jpost("/api/proxy/start", {"upstream": "stubby"})
    assert st == 200 and d["running"] is True
    st, d2 = c.jpost("/api/proxy/confirm", {"token": d["token"]})
    assert st == 409 and "one at a time" in d2["error"]
    assert not app.runner.busy()
    st, r = c.jpost("/api/run", {"path": ["doctor"], "values": {}})
    assert st == 200, r
    st, s = c.jget("/api/status")
    assert s["proxy"]["state"] == "running" and s["proxy"]["path"] == ["proxy", "run"]
    st, j = c.jget(f"/api/jobs/{s['proxy']['id']}?since=0")        # review M4: the console finds the proxy's job
    assert st == 200 and any("mll proxy: http://127.0.0.1:4321/v1" in ln["t"] for ln in j["lines"])
    st, j = c.jpost(f"/api/jobs/{s['proxy']['id']}/stop", {})
    assert st == 200 and j["stopping"] is True
    assert prec.get(s["proxy"]["id"]).wait_until(lambda job: job.done, 10)


def test_a7_stop_route(px):
    app, c, rec, prec = px
    assert c.jpost("/api/proxy/stop", {}) == (200, {"stopping": False})
    d = start_held(c, prec)
    st, s = c.jpost("/api/proxy/stop", {})
    assert st == 200 and s["stopping"] is True
    assert prec.get(d["job"]).wait_until(lambda j: j.done, 10)
    assert c.jpost("/api/proxy/stop", {"x": 1})[0] == 400


# ---------------------------------------------------------------- live wait (Recorder: event lines fed by the test)
def test_live_wait_only_for_sessions_the_gui_run_serves(px):
    app, c, rec, prec = px
    seed()
    t0 = time.monotonic()
    st, d = c.jget("/api/proxy/requests?session=s-a&after=999&wait=25")   # not served here: immediate
    assert st == 200 and d == {"rows": [], "last": 999, "live": False} and time.monotonic() - t0 < 10
    start_held(c, prec, session="s-b")
    job = prec.held[0]
    out = {}

    def poll():
        out["r"] = c.jget("/api/proxy/requests?session=hdr-x&after=0&wait=25")
    th = threading.Thread(target=poll)
    th.start()                                       # hdr-x is not served yet: immediate, not live
    th.join(20)
    assert out["r"][1]["live"] is False
    job.feed("out", "mll proxy: event 1 session hdr-x")      # review M2: a header-named session the run served
    st, s = c.jget("/api/proxy/status")
    assert s["run"]["served"] == ["hdr-x", "s-b"] and s["run"]["events"] == 1
    st, d = c.jget("/api/proxy/requests?session=s-b&after=0&wait=0")
    assert d["live"] is True and len(d["rows"]) == 1
    last = d["last"]

    def poll2():
        out["r2"] = c.jget(f"/api/proxy/requests?session=s-b&after={last}&wait=25")
    th = threading.Thread(target=poll2)
    th.start()
    job.feed("err", "progress: a stderr line wakes the wait but brings no row")
    from mll_proxy import store
    st_ = store.Store()
    try:
        st_.request({"session": "s-b", "outcome": "ok", "status": 200, "path": "/messages"}, [])
    finally:
        st_.close()
    job.feed("out", "mll proxy: event 2 session s-b")
    th.join(25)
    assert not th.is_alive()
    st, d = out["r2"]
    assert st == 200 and d["live"] is True and len(d["rows"]) == 1 and d["rows"][0]["path"] == "/messages"
    prec.release(130)
    st, d = c.jget(f"/api/proxy/requests?session=s-b&after={d['last']}&wait=25")   # the run ended: immediate
    assert d["live"] is False


@pytest.mark.parametrize("query", ["session=../x", "session=UP", "session=" + "a" * 41, "session=s-a&after=-1",
                                   "session=s-a&after=" + "9" * 19, "session=s-a&after=x", "session=s-a&wait=26",
                                   "session=s-a&wait=text", "session=s-a&wait=1e3", "session=s-a&wait=-1",
                                   "session=s-a&session=s-b", "session=s-a&limit=5", ""])
def test_adversarial_request_queries_400(px, query):
    app, c, rec, prec = px
    st, d = c.jget("/api/proxy/requests?" + query)
    assert st == 400, (query, d)


def test_adversarial_report_and_unknown_routes(px):
    app, c, rec, prec = px
    assert c.jget("/api/proxy/report?session=../x")[0] == 400
    assert c.jget("/api/proxy/report")[0] == 400
    assert c.jget("/api/proxy/status?x=1")[0] == 400
    assert c.jget("/api/proxy/nope")[0] == 404
    st, _, _ = c.get("/api/proxy/sessions", {"Origin": "http://evil.test"})
    assert st == 403
    st, _, _ = c.get("/api/proxy/sessions", {"Sec-Fetch-Site": "cross-site"})
    assert st == 403
    st, _, _ = c.post("/api/proxy/start", {"upstream": "stubby"}, {"Origin": "http://evil.test"})
    assert st == 403


# ---------------------------------------------------------------- A8: remove
def dry_rule(rec, ended=True, unknown=()):
    """`proxy remove --dry-run --json [--force] -- names…`: every named session listed (as mll-proxy would)."""
    def answer(args):
        names = args[args.index("--") + 1:]
        if any(n in unknown for n in names):
            return {"dry_run": True, "removed": [], "refused": [], "unknown": [n for n in names if n in unknown],
                    "stopped": "unknown"}
        return {"dry_run": True, "removed": [{"id": n, "requests": 1, "tool_calls": 0, "started_at": "t",
                                              "ended_at": "t" if ended else None, "upstream": "u"} for n in names],
                "refused": [], "unknown": [], "stopped": None}
    state = {"answer": answer}
    orig = rec.capture

    def cap(args):
        if list(args[:4]) == ["proxy", "remove", "--dry-run", "--json"]:
            rec.captures.append(list(args))
            d = state["answer"](list(args))
            return jobs.Captured(0 if not d["unknown"] else 1, json.dumps(d), "")
        return orig(args)
    rec.capture = cap
    return state


def test_a8_dry_run_typed_count_confirm_runs_explicit_names(px):
    app, c, rec, prec = px
    seed()
    dry_rule(rec)
    st, d = c.jpost("/api/proxy/remove/dry-run", {"all": True})
    assert st == 200 and d["count"] == 2 and [r["id"] for r in d["sessions"]] == ["s-a", "s-b"] and d["token"]
    assert rec.captures[-1] == ["proxy", "remove", "--dry-run", "--json", "--", "s-a", "s-b"]     # never --all
    for typed in ("3", "two", "", None, 2):
        st, e = c.jpost("/api/proxy/remove/confirm", {"token": d["token"], "typed": typed})
        assert st == 400 and "(2)" in e["error"], typed
    from mll_proxy import store
    st_ = store.Store()
    try:
        st_.session("s-c", "u", "openai", "public")         # made between the dry run and the confirm: it survives
        st_.end("s-c")
    finally:
        st_.close()
    st, e = c.jpost("/api/proxy/remove/confirm", {"token": d["token"], "typed": "2"})
    assert st == 200, e
    assert rec.started[-1] == ["proxy", "remove", "--yes", "--json", "--", "s-a", "s-b"]
    assert c.jpost("/api/proxy/remove/confirm", {"token": d["token"], "typed": "2"})[0] == 409     # one use


def test_a8_a_changed_list_is_refused(px):
    app, c, rec, prec = px
    state = dry_rule(rec)
    st, d = c.jpost("/api/proxy/remove/dry-run", {"sessions": ["s-a", "s-b"]})
    assert d["count"] == 2
    old = state["answer"]
    state["answer"] = lambda args: {**old(args), "removed": old(args)["removed"][:1]}     # s-b went meanwhile
    st, e = c.jpost("/api/proxy/remove/confirm", {"token": d["token"], "typed": "2"})
    assert st == 409 and "changed" in e["error"] and not any(a[:2] == ["proxy", "remove"] for a in rec.started)


def test_a8_the_gui_owned_session_is_held_even_with_force(px):
    app, c, rec, prec = px
    dry_rule(rec, ended=False)
    start_held(c, prec, session="s1", lines=[("out", "mll proxy: event 1 session hdr-y")])
    st, d = c.jpost("/api/proxy/remove/dry-run", {"sessions": ["s1", "hdr-y", "s-x"], "force": True})
    assert st == 200 and [h["id"] for h in d["held"]] == ["s1", "hdr-y"] and d["count"] == 1
    assert rec.captures[-1] == ["proxy", "remove", "--dry-run", "--json", "--force", "--", "s-x"]
    st, d = c.jpost("/api/proxy/remove/dry-run", {"sessions": ["s1"], "force": True})
    assert d["count"] == 0 and d["token"] is None
    # a session the run starts serving after the dry run is refused at confirm
    st, d = c.jpost("/api/proxy/remove/dry-run", {"sessions": ["hdr-z"], "force": True})
    prec.held[0].feed("out", "mll proxy: event 2 session hdr-z")
    st, e = c.jpost("/api/proxy/remove/confirm", {"token": d["token"], "typed": "1"})
    assert st == 409 and "served" in e["error"]
    # --force is refused at confirm while the proxy here runs, whatever it serves
    st, d = c.jpost("/api/proxy/remove/dry-run", {"sessions": ["s-x"], "force": True})
    st, e = c.jpost("/api/proxy/remove/confirm", {"token": d["token"], "typed": "1"})
    assert st == 409 and "stop it first" in e["error"] and not any(a[:2] == ["proxy", "remove"] for a in rec.started)
    prec.release(130)


@pytest.mark.parametrize("body", [{}, {"all": True, "sessions": ["s-a"]}, {"sessions": ["../x"]},
                                  {"sessions": "s-a"}, {"sessions": ["s-a"], "force": "yes"}, {"all": "yes"},
                                  {"sessions": ["s-a"], "extra": 1}, {"sessions": ["a"] * 201}])
def test_a8_bad_dry_run_bodies(px, body):
    app, c, rec, prec = px
    assert c.jpost("/api/proxy/remove/dry-run", body)[0] == 400


def test_a8_unknown_session_gets_no_token(px):
    app, c, rec, prec = px
    dry_rule(rec, unknown=("s-q",))
    st, d = c.jpost("/api/proxy/remove/dry-run", {"sessions": ["s-q"]})
    assert st == 200 and d["count"] == 0 and d["token"] is None and d["unknown"] == ["s-q"]


def test_a8_advanced_shows_proxy_remove_and_run_as_excluded(px):
    app, c, rec, prec = px
    assert introspect.excluded_reason({"path": ["proxy", "remove"], "params": []}) == "owned by Monitor → Proxy (#/monitor/proxy)"   # 0.29.0 (review m6)
    assert introspect.excluded_reason({"path": ["proxy", "run"], "params": []}) == \
        "start it in Monitor → Proxy (#/monitor/proxy) or the terminal"
    st, t = c.jget("/api/tree")
    cmds = {tuple(x["path"]): x for g in t["groups"] for x in g["commands"]}
    assert cmds[("proxy", "remove")]["excluded"] and cmds[("proxy", "run")]["excluded"]
    assert not cmds[("proxy", "sessions")].get("excluded")
    for route in ("/api/run", "/api/plan", "/api/remove/dry-run"):
        assert c.jpost(route, {"path": ["proxy", "remove"], "values": {"all_": True}})[0] in (400, 403)


def test_a8_real_remove_all_through_the_cli(lens):
    """The dry run and the removal through real `mll proxy remove` subprocesses (run slot)."""
    seed()
    env = dict(os.environ)
    env["MODELLENS_DB"] = str(lens.store.path)
    rec = jobs.Runner(env=env, key=KEY)
    app, srv, c, _rec, prec = served(lens, rec=rec)
    try:
        st, d = c.jpost("/api/proxy/remove/dry-run", {"all": True})
        assert st == 200 and d["count"] == 2, d
        st, e = c.jpost("/api/proxy/remove/confirm", {"token": d["token"], "typed": "2"})
        assert st == 200, e
        job = rec.get(e["job"])
        assert job.wait_until(lambda j: j.done, 60) and job.returncode == 0, job.snapshot(0)
        assert c.jget("/api/proxy/sessions")[1]["sessions"] == []
    finally:
        gfix.stop(srv)


# ---------------------------------------------------------------- A6: a real proxy against the stub
def real_proxy_runner(lens):
    env = dict(os.environ)
    env["MODELLENS_DB"] = str(lens.store.path)
    return jobs.Runner(env=env, key=KEY, delays=proxyflows.DELAYS, stdin_pipe=True)


def chat(port, session=None):
    body = json.dumps({"model": "agent-m", "messages": [{"role": "user", "content": "x"}], "max_tokens": 8}).encode()
    hs = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", "Authorization": f"Bearer {KEY}",
          "Content-Length": str(len(body))}
    if session:
        hs["X-MLL-Session"] = session
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        conn.putrequest("POST", "/v1/chat/completions", skip_host=True, skip_accept_encoding=True)
        for k, v in hs.items():
            conn.putheader(k, v)
        conn.endheaders(body)
        r = conn.getresponse()
        r.read()
        return r.status
    finally:
        conn.close()


def test_a6_real_start_live_wake_console_stop(lens):
    stub = _stubmod().Stub("agent-openai")
    prec = real_proxy_runner(lens)
    app, srv, c, rec, _p = served(lens, prec=prec)
    try:
        st, d = c.jpost("/api/proxy/start", {"upstream": stub.url + "/v1", "style": "openai", "session": "gui-a"})
        assert st == 200, d
        st, d = c.jpost("/api/proxy/confirm", {"token": d["token"]})
        assert st == 200 and d["run"]["state"] == "running", d
        base = d["run"]["base_url"]
        port = int(base.split(":")[2].split("/")[0])
        assert base == f"http://127.0.0.1:{port}/v1" and d["run"]["session"] == "gui-a"
        job = prec.get(d["job"])
        assert job.stdin is not None                   # B1: the kept-open pipe
        out = {}

        def poll():
            t0 = time.monotonic()
            out["r"] = c.jget("/api/proxy/requests?session=gui-a&after=0&wait=25")
            out["t"] = time.monotonic() - t0
        th = threading.Thread(target=poll)
        th.start()
        assert chat(port) == 200
        th.join(30)
        st, r = out["r"]
        assert st == 200 and r["live"] is True and len(r["rows"]) == 1 and out["t"] < 20
        assert r["rows"][0]["path"] == "/v1/chat/completions" and r["rows"][0]["status"] == 200
        assert chat(port, session="hdr-b") == 200                  # a header-named session (review M2)
        assert job.wait_until(lambda j: any("session hdr-b" in ln["t"] for ln in j.lines), 20)
        st, s = c.jget("/api/proxy/status")
        assert s["run"]["served"] == ["gui-a", "hdr-b"]
        assert c.jget("/api/proxy/requests?session=hdr-b&wait=0")[1]["live"] is True
        st, j = c.jget(f"/api/jobs/{d['job']}?since=0")
        assert any(ln["t"] == "mll proxy: event 1 session gui-a" for ln in j["lines"])
        st, rows = c.jget("/api/proxy/sessions")
        assert {r["id"]: r["running_here"] for r in rows["sessions"]} == {"gui-a": True, "hdr-b": True}
        assert c.jpost("/api/proxy/stop", {})[1]["stopping"] is True
        assert job.wait_until(lambda j: j.done, 40)
        assert job.returncode == 130 and job.snapshot(0)["meaning"] == "stopped"
        st, rows = c.jget("/api/proxy/sessions")
        assert all(r["ended_at"] and not r["running_here"] for r in rows["sessions"])
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=5).close()
    finally:
        gfix.stop(srv)
        prec.stop_all()
        stub.close()


def test_b1_closing_the_kept_stdin_stops_the_proxy_and_ends_its_session(lens):
    """What the OS does to the pipe when the GUI process dies (SIGKILL included): EOF → the proxy's normal end."""
    stub = _stubmod().Stub("agent-openai")
    prec = real_proxy_runner(lens)
    app, srv, c, rec, _p = served(lens, prec=prec)
    try:
        st, d = c.jpost("/api/proxy/start", {"upstream": stub.url + "/v1", "style": "openai", "session": "gui-e"})
        st, d = c.jpost("/api/proxy/confirm", {"token": d["token"]})
        job = prec.get(d["job"])
        assert d["run"]["state"] == "running"
        job.stdin.close()
        assert job.wait_until(lambda j: j.done, 40) and job.returncode == 130 and job.signals == []
        assert [r["ended_at"] is not None for r in c.jget("/api/proxy/sessions")[1]["sessions"]] == [True]
    finally:
        gfix.stop(srv)
        prec.stop_all()
        stub.close()


def test_a6_gui_shutdown_stops_the_proxy(lens, tmp_path):
    stub = _stubmod().Stub("agent-openai")
    stopper = server.Stopper()
    first = threading.Event()
    said: list = []

    def out(line):
        said.append(line)
        first.set()
    th = threading.Thread(target=server.run, args=(lens, 0, False), kwargs={"out": out, "stopper": stopper})
    th.start()
    try:
        assert first.wait(20)
        port = int(said[0].split("127.0.0.1:")[1].split("/")[0])
        c = gfix.Client(port)
        st, d = c.jpost("/api/proxy/start", {"upstream": stub.url + "/v1", "style": "openai", "session": "gui-s"})
        st, d = c.jpost("/api/proxy/confirm", {"token": d["token"]})
        assert d["run"]["state"] == "running", d
        pport = int(d["run"]["base_url"].split(":")[2].split("/")[0])
        assert chat(pport) == 200
    finally:
        stopper.request()
        th.join(60)
        stub.close()
    assert not th.is_alive()
    from mll_proxy import read_api
    assert [s["ended_at"] is not None for s in read_api.sessions()["sessions"]] == [True]
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", pport), timeout=5).close()


# ---------------------------------------------------------------- A9: static
def test_a9_proxy_js_is_allow_listed_and_loaded_in_order():
    assert "proxy.js" in server.SCRIPTS
    html = (Path(server.STATIC) / "index.html").read_text()
    assert '<script src="/proxy.js" defer></script>' in html
    assert html.index("/prompts.js") < html.index("/proxy.js") < html.index("/palette.js")
    assert '<a href="#/monitor" id="nav-monitor">Monitor</a>' in html     # 0.29.0: Monitor replaces the Proxy nav item
    js = (Path(server.STATIC) / "proxy.js").read_text()
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setTimeout", "setInterval", "requestAnimationFrame",
                   "eval(", "document.write"):
        assert banned not in js, banned
    for route in ("/api/proxy/status", "/api/proxy/sessions", "/api/proxy/report", "/api/proxy/requests",
                  *server.PROXY_ROUTES):
        assert route in js, route


def test_a9_readme_and_changelog():
    here = Path(__file__).resolve().parents[1]
    readme = (here / "README.md").read_text()
    log = (here / "CHANGELOG.md").read_text()
    assert "## Proxy view (0.20.0" in readme and "mll-proxy 0.1.4" in readme
    sect = log.split("## [0.20.0] - 2026-12-01", 1)[1].split("\n## [", 1)[0]
    assert "Requires mll-proxy 0.1.4 for the Proxy view" in sect
    assert sum(1 for ln in sect.splitlines() if ln.startswith("- ")) <= 8
