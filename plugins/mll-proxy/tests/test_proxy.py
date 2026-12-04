# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-proxy 0.1.0 acceptance tests A1-A10 (core). Loopback stubs only
(scripts/proxy_stub.py); fictional prices only; every wait is an event or condition with a bound (no polling)."""
from __future__ import annotations

import ast
import hashlib
import http.client
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

import mll_proxy
from mll_proxy import parse, report, server, store
from modellens import hooks, plugin_api, plugins
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parents[3]


def _load_stub():
    import importlib.util
    if "proxy_stub" not in sys.modules:
        spec = importlib.util.spec_from_file_location("proxy_stub", ROOT / "scripts" / "proxy_stub.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["proxy_stub"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["proxy_stub"]


stubmod = _load_stub()
KEY = "sk-proxy-SENTINEL-abcdef0123456789"
PROMPT = "SECRET-PROMPT-TEXT please scan"
ARGS_CANON = json.dumps(stubmod.TOOL_ARGS, sort_keys=True, separators=(",", ":"))


# ---------------------------------------------------------------- helpers

@pytest.fixture
def make():
    started = []

    def make(mode="agent-openai", style="openai", gate=None, base_path="/v1", session="t1", redirect_to=None):
        plugins.active()            # discovery on this thread first, as the CLI does before the listener starts
        kw = {"redirect_to": redirect_to} if redirect_to else {}
        stub = stubmod.Stub(mode, gate=gate, **kw)
        st = store.Store()
        up = server.upstream_for(stub.url + base_path, style)
        px = server.Proxy(up, st, session).start()
        started.append((stub, px, st))
        return stub, px, st
    yield make
    for stub, px, st in started:
        px.stop()
        stub.close()
        st.close()


def send(port, method, path, body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    c.putheader("Host", host or f"127.0.0.1:{port}")
    for k, v in (headers or {}).items():
        c.putheader(k, v)
    if body is not None:
        c.putheader("Content-Length", str(len(body)))
    c.endheaders(body)
    r = c.getresponse()
    data = r.read()
    hdrs = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, hdrs, data


def raw(port, data: bytes) -> bytes:
    s = socket.create_connection(("127.0.0.1", port), timeout=20)
    s.sendall(data)
    out = b""
    while True:                       # reads until the proxy closes (close-delimited); bounded by the timeout
        b = s.recv(65536)
        if not b:
            break
        out += b
    s.close()
    return out


def rows(sid="t1"):
    con = store.open_ro()
    try:
        return store.requests(con, sid)
    finally:
        con.close()


def chat_body(style, messages, stream=False, tools=True, include_usage=True, model="agent-m"):
    b = {"model": model, "messages": messages, "max_tokens": 64}
    if style == "anthropic":
        b["system"] = "SECRET-SYSTEM-TEXT you are an agent"
    if tools:
        b["tools"] = [{"name": "run"}] if style == "anthropic" else [{"type": "function", "function": {"name": "run"}}]
    if stream:
        b["stream"] = True
        if include_usage and style == "openai":
            b["stream_options"] = {"include_usage": True}
    return json.dumps(b).encode()


def headers_for(style):
    h = {"Content-Type": "application/json"}
    if style == "anthropic":
        h.update({"x-api-key": KEY, "anthropic-version": "2023-06-01"})
    else:
        h["Authorization"] = f"Bearer {KEY}"
    return h


def agent(px, style, stream=False, session=None, query=""):
    """A scripted agent: loops on tool calls until the stub answers text. Returns the number of requests."""
    path = ("/v1/chat/completions" if style == "openai" else "/v1/messages") + query
    if style == "openai":
        messages = [{"role": "system", "content": "SECRET-SYSTEM-TEXT you are an agent"},
                    {"role": "user", "content": PROMPT}]
    else:
        messages = [{"role": "user", "content": PROMPT}]
    h = headers_for(style)
    if session:
        h["X-MLL-Session"] = session
    n = 0
    while True:
        status, hd, data = send(px.port, "POST", path, chat_body(style, messages, stream), h)
        assert status == 200, data
        n += 1
        got = parse.parse_reply(style, hd.get("content-type"), data)
        if not got["tool_calls"]:
            return n
        if style == "openai":
            messages += [{"role": "assistant", "tool_calls": [{"id": f"c{n}", "type": "function", "function": {
                "name": "run", "arguments": got["tool_calls"][0]["args"]}}]},
                {"role": "tool", "tool_call_id": f"c{n}", "content": "SECRET-RESULT-TEXT open ports"}]
        else:
            messages += [{"role": "assistant", "content": [{"type": "tool_use", "id": f"t{n}", "name": "run",
                                                            "input": json.loads(got["tool_calls"][0]["args"])}]},
                         {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{n}",
                                                       "content": "SECRET-RESULT-TEXT open ports"}]}]


# ---------------------------------------------------------------- packaging

def test_packaging_imports_only_plugin_api():
    assert mll_proxy.plugin.api == 2 and re.fullmatch(r"\d+\.\d+\.\d+", mll_proxy.__version__)   # release.py sets it
    assert "proxy" in [p.name for p in plugins.active()]
    bad = []
    for f in Path(mll_proxy.__file__).parent.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("modellens"):
                if n.module != "modellens.plugin_api":
                    bad.append(f"{f.name}: {n.module}")
            if isinstance(n, ast.Import):
                bad += [f"{f.name}: {a.name}" for a in n.names if a.name.split(".")[0] not in sys.stdlib_module_names
                        and a.name != "click"]
    assert not bad, bad


def test_host_class_rule_equals_core():
    assert server.PROVIDER_HOSTS == hooks.PROVIDER_HOSTS
    for h in ("api.openai.com", "api.anthropic.com", "127.0.0.1", "localhost", "10.1.2.3", "192.168.0.9",
              "169.254.1.1", "8.8.8.8", "example.org", "::1", "a.localhost"):
        hp = f"[{h}]" if ":" in h else h
        assert server.host_class(h) == hooks.host_class(f"https://{hp}/v1"), h


# ---------------------------------------------------------------- A1 listener

def test_A1_refusals_never_forwarded(make):
    stub, px, st = make()
    p = px.port
    assert px.server.server_address[0] == "127.0.0.1"
    body = chat_body("openai", [{"role": "user", "content": "x"}], tools=False)
    cases = [
        (send(p, "POST", "/v1/chat/completions", body, host="evil.example:1")[0], 400),
        (send(p, "OPTIONS", "/v1/chat/completions")[0], 405),
        (send(p, "PUT", "/v1/chat/completions", body)[0], 405),
        (send(p, "POST", "/v1/chat/completions", body, {"Origin": "http://evil.example"})[0], 403),
        (send(p, "POST", "/v1/chat/completions", body, {"Sec-Fetch-Site": "cross-site"})[0], 403),
        (send(p, "GET", "/v1/../models")[0], 400),
        (send(p, "GET", "/v1/%2e%2e/models")[0], 400),
        (send(p, "GET", "/v1/%2Fmodels")[0], 400),
        (send(p, "GET", "/v1//models")[0], 400),
        (send(p, "GET", "/models")[0], 404),
    ]
    for got, want in cases:
        assert got == want
    assert raw(p, f"CONNECT example.com:443 HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n\r\n".encode()).split()[1] == b"405"
    assert raw(p, f"GET {stub.url}/v1/models HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n\r\n".encode()).split()[1] == b"400"
    assert raw(p, f"GET /v1/a\\b HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n\r\n".encode()).split()[1] == b"400"
    assert raw(p, f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n\r\n".encode()).split()[1] == b"411"
    big = f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\nContent-Length: {32 * 1024 * 1024 + 1}\r\n\r\n"
    assert raw(p, big.encode()).split()[1] == b"413"
    assert px.wait_done(15)
    assert stub.requests == []                                  # nothing was ever forwarded
    reasons = sorted(r["reason"] for r in rows())
    assert set(reasons) == {"bad_host", "method", "browser", "bad_path", "not_under_base", "absolute_form",
                            "length_required", "too_large"}
    assert all(r["outcome"] == "refused" and r["path"] is None for r in rows())
    # a control: the same request with a good Host goes through (localhost:<port> too)
    assert send(p, "POST", "/v1/chat/completions", body, host=f"localhost:{p}")[0] == 200
    assert len(stub.requests) == 1


def test_A1_connection_cap(make):
    stub, px, st = make()
    held = [socket.create_connection(("127.0.0.1", px.port), timeout=10) for _ in range(server.MAX_CONNECTIONS)]
    try:
        assert raw(px.port, b"GET /v1/models HTTP/1.1\r\n\r\n").split()[1] == b"503"
        assert px.wait_done(1)
        assert [r["outcome"] for r in rows()] == ["busy"]
    finally:
        for s in held:
            s.close()
    assert stub.requests == []


# ---------------------------------------------------------------- A2 passthrough, M1 paths, M6 framing

def test_A2_passthrough_bytes_headers_query(make):
    stub, px, st = make()
    body = chat_body("openai", [{"role": "user", "content": PROMPT}], tools=False)
    direct = send(stub.port, "POST", "/v1/chat/completions", body, headers_for("openai"))
    h = headers_for("openai") | {"Connection": "close, X-Hop", "X-Hop": "hop-secret", "Keep-Alive": "5",
                                 "TE": "trailers", "Proxy-Authorization": "Basic eA==", "X-MLL-Session": "t2",
                                 "Expect": "100-continue", "X-Custom": "kept"}
    via = send(px.port, "POST", "/v1/chat/completions?api_key=QMARKER-77&x=qmarker2", body, h)
    assert (via[0], via[2]) == (direct[0], direct[2])
    method, path, got, sent = stub.requests[-1]
    lower = {k.lower(): v for k, v in got.items()}
    assert path == "/v1/chat/completions?api_key=QMARKER-77&x=qmarker2" and sent == body
    assert lower["authorization"] == f"Bearer {KEY}" and lower["x-custom"] == "kept"
    assert lower["host"] == f"127.0.0.1:{stub.port}"
    for gone in ("x-hop", "keep-alive", "te", "proxy-authorization", "x-mll-session", "expect", "connection"):
        assert gone not in lower, gone
    assert via[1]["connection"] == "close" and "transfer-encoding" not in via[1]
    assert via[1]["x-upstream-hop"] == "stub" and via[1]["content-length"] == str(len(direct[2]))
    assert px.wait_done(1)
    (r,) = rows("t2")
    assert r["path"] == "/v1/chat/completions" and r["outcome"] == "ok"
    data = b"".join(f.read_bytes() for f in st.dir.iterdir() if f.name.startswith("proxy.sqlite"))
    assert b"QMARKER" not in data and b"qmarker2" not in data


def test_A2_chunked_reply_is_reframed(make):
    stub, px, st = make()
    direct = send(stub.port, "POST", "/v1/chunked", b"{}")
    via = send(px.port, "POST", "/v1/chunked", b"{}")
    assert via[0] == 200 and via[2] == direct[2] and json.loads(via[2])["model"] == "chunked-model"
    assert "transfer-encoding" not in via[1] and "content-length" not in via[1] and via[1]["connection"] == "close"


def test_A2_gzip_reply_passes_encoded_and_parses(make):
    stub, px, st = make()
    via = send(px.port, "POST", "/v1/gzip", b"{}", {"Accept-Encoding": "gzip"})
    assert via[1]["content-encoding"] == "gzip" and via[2][:2] == b"\x1f\x8b"
    assert px.wait_done(1)
    assert rows()[0]["reply_model"] == "gz-model"


@pytest.mark.parametrize("base,style,client,want", [
    ("https://api.openai.com/v1", "openai", "/v1/chat/completions", "/v1/chat/completions"),
    ("https://openrouter.ai/api/v1/", "openai", "/v1/chat/completions", "/api/v1/chat/completions"),
    ("https://api.anthropic.com/v1", "anthropic", "/v1/messages", "/v1/messages"),
    ("https://api.deepseek.com/anthropic", "anthropic", "/v1/messages", "/anthropic/v1/messages"),
    ("https://api.anthropic.com", "anthropic", "/v1/messages/count_tokens", "/v1/messages/count_tokens"),
])
def test_M1_paths_per_style(base, style, client, want):
    up = server.upstream_for(base, style)
    assert up.target(client) == want
    assert up.target("/models") is None
    assert up.local_base(5) == ("http://127.0.0.1:5/v1" if style == "openai" else "http://127.0.0.1:5")


def test_M1_names_of_each_style(make, tmp_path):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    base, entry = lens.resolve_endpoint_name("anthropic")
    assert server.upstream_for(base, entry.api_style).target("/v1/messages") == "/v1/messages"
    base, entry = lens.resolve_endpoint_name("openai")
    assert server.upstream_for(base, entry.api_style).target("/v1/chat/completions") == "/v1/chat/completions"
    oa, an = stubmod.Stub("agent-openai"), stubmod.Stub("agent-anthropic")
    try:
        home = Path(os.environ["MODELLENS_HOME"])
        home.mkdir(parents=True, exist_ok=True)
        (home / "endpoints.yaml").write_text(yaml.safe_dump({"version": 1, "endpoints": [
            {"name": "stub-oa", "base_url": f"{oa.url}/api/v1", "api_style": "openai", "auth": "bearer", "local": True},
            {"name": "stub-an", "base_url": f"{an.url}/v1", "api_style": "anthropic", "auth": "x-api-key",
             "local": True}]}))
        for name, stub, path, want in (("stub-oa", oa, "/v1/chat/completions", "/api/v1/chat/completions"),
                                       ("stub-an", an, "/v1/messages", "/v1/messages")):
            base, entry = lens.resolve_endpoint_name(name)
            px = server.Proxy(server.upstream_for(base, entry.api_style), store.Store(), "names").start()
            try:
                style = entry.api_style
                assert send(px.port, "POST", path, chat_body(style, [{"role": "user", "content": "x"}]),
                            headers_for(style))[0] == 200
                assert stub.requests[-1][1] == want
            finally:
                px.stop()
                px.store.close()
    finally:
        oa.close()
        an.close()


# ---------------------------------------------------------------- A3 streaming

def _first_event(resp) -> bytes:
    out = b""
    while not out.endswith(b"\n\n"):
        line = resp.readline()
        if not line:
            break
        out += line
    return out


@pytest.mark.parametrize("style,mode,path", [("openai", "agent-openai", "/v1/chat/completions"),
                                             ("anthropic", "agent-anthropic", "/v1/messages")])
def test_A3_first_event_before_the_last_is_sent(make, style, mode, path):
    gate = threading.Event()
    stub, px, st = make(mode, style, gate=gate)
    conns = []
    for _ in range(2):                                          # M3: two streams at once
        c = http.client.HTTPConnection("127.0.0.1", px.port, timeout=20)
        c.request("POST", path, chat_body(style, [{"role": "user", "content": "x"}], stream=True),
                  headers_for(style) | {"Host": f"127.0.0.1:{px.port}"})
        conns.append(c)
    resps = [c.getresponse() for c in conns]
    firsts = [_first_event(r) for r in resps]
    assert not gate.is_set()                                    # the stub still holds the rest of both streams
    assert all(f.startswith(b"data: ") or f.startswith(b"event: ") for f in firsts)
    gate.set()
    rest = [r.read() for r in resps]
    for c in conns:
        c.close()
    assert all((b"[DONE]" in x) or (b"message_stop" in x) for x in rest)
    assert px.wait_done(2)
    assert all(r["stream"] == 1 and r["outcome"] == "ok" for r in rows())


# ---------------------------------------------------------------- A4 no change

def test_A4_exact_bytes_and_usage_not_reported(make):
    stub, px, st = make()
    body = ('{"model":"m-1","stream":true,"messages":[{"role":"user","content":"café ☕ 1.0e5"}],'
            '"temperature":1.50, "x": [1.0, 2e-3]}').encode()
    direct = send(stub.port, "POST", "/v1/chat/completions", body, headers_for("openai"))
    via = send(px.port, "POST", "/v1/chat/completions", body, headers_for("openai"))
    assert stub.requests[-1][3] == body and stub.requests[-2][3] == body
    assert via[2] == direct[2] and via[0] == direct[0] == 200
    assert px.wait_done(1)
    (r,) = rows()
    assert r["usage_reported"] == 0 and r["include_usage"] == 0 and r["stream"] == 1
    con = store.open_ro()
    doc = report.build(con, "t1", None)
    con.close()
    assert doc["usage_not_reported"] == {"count": 1, "streamed_without_include_usage": 1}
    assert "include_usage" in "\n".join(report.text(doc))


# ---------------------------------------------------------------- A5 parsing

H = stubmod.Handler


@pytest.mark.parametrize("style,sse", [("openai", False), ("openai", True), ("anthropic", False),
                                       ("anthropic", True)])
def test_A5_usage_tools_model_both_styles(style, sse):
    msgs = [{"role": "user", "content": "x"}]
    if style == "openai":
        body = (b"".join(H._openai_events(None, "m-x", msgs, 1, True, True)) if sse
                else json.dumps(H._openai_plain(None, "m-x", msgs, 1, True)).encode())
        want_usage = {"input_tokens": 110, "output_tokens": 20, "cache_read_tokens": 50, "cache_write_tokens": None}
    else:
        body = (b"".join(H._anthropic_events(None, "m-x", msgs, 0, True)) if sse
                else json.dumps(H._anthropic_plain(None, "m-x", msgs, 0, True)).encode())
        want_usage = {"input_tokens": 110, "output_tokens": 20, "cache_read_tokens": 0, "cache_write_tokens": 30}
    got = parse.parse_reply(style, "text/event-stream" if sse else "application/json", body, [KEY])
    assert got["usage"] == want_usage and got["usage_reported"]
    assert got["tool_calls"] == [{"name": "run", "args": ARGS_CANON}]
    assert got["model"] == "m-x" and got["notes"] == []
    assert got["provider"] == ("StubProvider" if style == "openai" else None)


def test_A5_parser_failure_leaves_the_forward_identical(make, monkeypatch):
    stub, px, st = make()
    body = chat_body("openai", [{"role": "user", "content": "x"}])
    direct = send(stub.port, "POST", "/v1/chat/completions", body, headers_for("openai"))

    def boom(*a, **k):
        raise RuntimeError("parser broke")
    monkeypatch.setattr(parse, "parse_reply", boom)
    via = send(px.port, "POST", "/v1/chat/completions", body, headers_for("openai"))
    assert via[2] == direct[2]
    assert px.wait_done(1)
    assert "parse_error" in rows()[0]["notes"]


def test_A5_hostile_input_is_bounded():
    """a time-boxed robustness run (about 1.5 s) over hostile replies; never raises, each case bounded."""
    cases = [b"[" * 100000, b"{" * 50000, b"\xff\xfe\x00garbage", b"1e999999", b'{"choices": 7}',
             json.dumps({"choices": [{"message": {"tool_calls": [{"function": {"name": "\x1b[31m" * 100,
                                                                                 "arguments": "{" * 1000}}]}}]}).encode(),
             b"".join(b'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":%d,"function":{"name":"x",'
                      b'"arguments":"a"}}]}}]}\n\n' % i for i in range(300)),
             b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"' + b"a" * (1 << 20)
             + b'"}}]}}]}\n\n' + b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"b"}}]}}]}\n\n',
             b"event: x\ndata: " + b"[" * 10000 + b"\n\n", b"data: [DONE]\n\n" * 1000,
             b'event: content_block_delta\ndata: {"type":"content_block_delta","index":[1],"delta":{}}\n\n',
             b'data: {"type":"message_start","message":{"usage":{"input_tokens":-5,"output_tokens":true}}}\n\n']
    end = time.perf_counter() + 1.5
    seen, i = set(), 0
    while time.perf_counter() < end:                         # a time box over cases, not a wait
        c = cases[i % len(cases)]
        i += 1
        for style in ("openai", "anthropic"):
            for ct in ("application/json", "text/event-stream"):
                t = time.perf_counter()
                got = parse.parse_reply(style, ct, c, [KEY])
                assert time.perf_counter() - t < 2.0
                assert len(got["tool_calls"]) <= parse.MAX_CALLS
                seen.update(got["notes"])
        parse.parse_request("openai", c)
    assert {"too_many_calls", "fragments_too_large", "not_json"} <= seen


def test_A5_decode_bounds():
    import gzip
    assert parse.decode(gzip.compress(b"x" * 100), "gzip") == (b"x" * 100, None)
    assert parse.decode(gzip.compress(b"x" * (parse.MAX_REPLY + 10)), "gzip") == (None, "too_large")
    assert parse.decode(b"abc", "br") == (None, "encoding")
    assert parse.decode(b"not gzip", "gzip") == (None, "encoding")


# ---------------------------------------------------------------- A6 no text kept

def test_A6_store_bytes_hold_no_text(make):
    stub, px, st = make()
    n = agent(px, "openai", query="?key=QMARKER-99")
    n += agent(px, "openai", stream=True)
    stub2, px2, _ = make("agent-anthropic", "anthropic", session="t3")
    m = agent(px2, "anthropic", stream=True)
    assert px.wait_done(n) and px2.wait_done(m)
    files = [f for f in st.dir.iterdir() if f.name.startswith("proxy.sqlite")]
    data = b"".join(f.read_bytes() for f in files)
    for secret in (KEY, PROMPT, "SECRET-SYSTEM-TEXT", "SECRET-RESULT-TEXT", stubmod.FINAL_TEXT, "scan 10.0.0.5",
                   "QMARKER-99", hashlib.sha256(ARGS_CANON.encode()).hexdigest(),
                   hashlib.sha256(("run\x00" + ARGS_CANON).encode()).hexdigest()):
        assert secret.encode() not in data, secret
    assert st.dir == plugin_api.data_dir("proxy", create=False)
    for f in [*files, st.dir / "salt"]:
        assert f.stat().st_mode & 0o777 == 0o600, f
    cost_dir = Path(os.environ["MODELLENS_HOME"]) / "cost"
    ledger = b"".join(f.read_bytes() for f in cost_dir.glob("ledger.sqlite*"))
    assert ledger and KEY.encode() not in ledger and b"QMARKER" not in ledger


# ---------------------------------------------------------------- A7 report

def test_A7_report_numbers_loop_model_change_and_cost(make, tmp_path):
    stub, px, st = make()
    assert agent(px, "openai") == 5
    stub2, px2, _ = make("agent-switch", "openai", session="sw")
    for _ in range(3):
        send(px2.port, "POST", "/v1/chat/completions", chat_body("openai", [{"role": "user", "content": "x"}],
                                                                  tools=False), headers_for("openai"))
    stub3, px3, _ = make("agent-anthropic", "anthropic", session="an")
    assert agent(px3, "anthropic", stream=True) == 5
    assert px.wait_done(5) and px2.wait_done(3) and px3.wait_done(5)
    con = store.open_ro()
    doc = report.build(con, "t1", None)
    sw = report.build(con, "sw", None)
    an = report.build(con, "an", None)
    con.close()
    assert doc["requests"] == {"total": 5, "ok": 5, "errors": 0, "refused": 0, "refused_reasons": {}, "streamed": 0}
    assert doc["tokens"] == {"input_tokens": 800, "output_tokens": 100, "cache_read_tokens": 200,
                             "cache_write_tokens": 0, "cache_hit_share": 0.25}
    assert doc["tool_calls"] == {"total": 4, "repeats": 3, "names": {"run": 4}}
    assert doc["loops"]["count"] == 1 and doc["loops"]["requests"] == 3 and doc["chains"] == 1
    assert doc["timing_ms"]["request_median"] is not None and doc["timing_ms"]["request_p90"] is not None
    assert doc["reply_models"] == {"agent-m": 5} and not doc["reply_model_changed"]
    assert doc["key_alias"] == plugin_api.key_alias(KEY)
    assert doc["cost"]["note"] == report.NOT_PRICED_PLUGIN
    assert sw["reply_models"] == {"model-a": 2, "model-b": 1} and sw["reply_model_changed"]
    assert an["tokens"]["input_tokens"] == 750 and an["tokens"]["cache_write_tokens"] == 30
    assert an["tokens"]["cache_hit_share"] == round(200 / 980, 4) and an["loops"]["count"] == 1
    text = "\n".join(report.text(sw))
    assert "the reply model changed" in text and "evidence, not a verdict" in text
    # cost through mll-cost's read API, fictional prices
    db = tmp_path / "db.sqlite"
    r = CliRunner().invoke(_cli().main, ["--db", str(db), "cost", "init"])
    assert r.exit_code == 0, r.output
    lens = ModelLens(db, tmp_path / "out")
    cost = report.cost_api(lens)
    con = store.open_ro()
    assert report.build(con, "t1", cost)["cost"]["note"] == report.NOT_PRICED_TABLE
    prices = Path(os.environ["MODELLENS_HOME"]) / "cost" / "prices.yaml"
    prices.write_text(yaml.safe_dump({"version": 1, "currency": "USD", "as_of": "2026-12-01", "source": "test fixture",
                                      "prices": [{"provider": "openai", "model": "agent-m", "input_per_mtok": 1.0,
                                                  "output_per_mtok": 2.0, "cache_read_per_mtok": 0.5}]}))
    c = report.build(con, "t1", cost)["cost"]
    con.close()
    assert c["usd"] == pytest.approx((600 * 1.0 + 200 * 0.5 + 100 * 2.0) / 1e6) and c["priced"] == 5
    r = CliRunner().invoke(_cli().main, ["--db", str(db), "proxy", "report", "t1", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["cost"]["priced"] == 5
    r = CliRunner().invoke(_cli().main, ["--db", str(db), "proxy", "report", "t1"])
    assert "loop spans: 1" in r.output and "cache-hit share 25.0%" in r.output and "cost: $0.000900" in r.output
    r = CliRunner().invoke(_cli().main, ["--db", str(db), "proxy", "sessions", "--json"])
    assert {s["id"] for s in json.loads(r.output)["sessions"]} == {"t1", "sw", "an"}
    assert CliRunner().invoke(_cli().main, ["--db", str(db), "proxy", "report", "nosuch"]).exit_code == 1


def _cli():
    from modellens import cli
    return cli


# ---------------------------------------------------------------- A8 ledger

def test_A8_ledger_rows_command_proxy(make):
    stub, px, st = make()
    agent(px, "openai")
    assert px.wait_done(5)
    from mll_cost import core, ledger
    got = ledger.rows(core.paths(create=False)["ledger"], ledger.this_month())
    assert len(got) == 5 and {(r["command"], r["host_class"], r["provider"], r["model"]) for r in got} == {
        ("proxy", "loopback", "openai", "agent-m")}
    assert sum(r["input_tokens"] for r in got) == 800 and all(r["key_alias"].startswith("key-") for r in got)


# ---------------------------------------------------------------- A9 upstream errors

def test_A9_upstream_errors(make):
    other = stubmod.Stub("agent-openai")
    try:
        stub, px, st = make(redirect_to=f"{other.url}/v1/chat/completions")
        for code in (404, 500):
            d = send(stub.port, "POST", f"/v1/status/{code}", b"{}")
            v = send(px.port, "POST", f"/v1/status/{code}", b"{}")
            assert (v[0], v[2]) == (d[0], d[2]) == (code, d[2])
        s, h, data = send(px.port, "POST", "/v1/redirect", b"{}", headers_for("openai"))
        assert s == 502 and json.loads(data)["error"]["code"] == "upstream_redirect"
        assert other.requests == []                              # the Location host is never contacted
    finally:
        other.close()
    assert px.wait_done(3)
    assert [r["outcome"] for r in rows()] == ["http_error", "http_error", "redirect_refused"]
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    dead = sock.getsockname()[1]
    sock.close()
    px2 = server.Proxy(server.upstream_for(f"http://127.0.0.1:{dead}/v1", "openai"), st, "dead").start()
    try:
        s, h, data = send(px2.port, "POST", "/v1/chat/completions", b"{}")
        assert s == 502 and json.loads(data)["error"]["code"] == "upstream_unreachable"
        assert px2.wait_done(1)
        (r,) = rows("dead")
        assert r["outcome"] == "transport_error" and r["status"] is None
    finally:
        px2.stop()


# ---------------------------------------------------------------- A10 CLI

@pytest.mark.parametrize("args,needle", [
    (["--upstream", "http://user:pw@127.0.0.1:1/v1", "--style", "openai"], "user info"),
    (["--upstream", "https://h.example/v1?key=x", "--style", "openai"], "query"),
    (["--upstream", "http://api.example.com/v1", "--style", "openai"], "http:// is refused"),
    (["--upstream", "https://api.example.com/v1"], "--style is required"),
    (["--upstream", "no-such-endpoint-name"], "not a URL or known endpoint"),
])
def test_A10_refused_upstreams_exit_2(tmp_path, args, needle):
    r = CliRunner().invoke(_cli().main, ["--db", str(tmp_path / "db.sqlite"), "proxy", "run", *args])
    assert r.exit_code == 2 and needle in r.output, r.output
    assert not (Path(os.environ["MODELLENS_HOME"]) / "plugins" / "proxy" / "proxy.sqlite").exists()


def test_A10_refused_in_the_shell(tmp_path):
    cli = _cli()
    tok = cli.IN_SHELL.set(True)
    try:
        r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "proxy", "run", "--upstream",
                                          "openai"])
    finally:
        cli.IN_SHELL.reset(tok)
    assert r.exit_code == 2 and "not available inside the shell" in r.output


def test_A10_shell_rows():
    from modellens import shell
    cli = _cli()
    assert shell.missing_rows(cli.main) == []
    assert shell.row_for(cli.main, "proxy", "run").reason == "refused inside the shell"


def test_A10_run_start_line_warning_sigint_130(tmp_path):
    stub = stubmod.Stub("agent-openai")
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_PLUGINS")}
    env["MODELLENS_HOME"] = os.environ["MODELLENS_HOME"]
    p = subprocess.Popen([sys.executable, "-m", "modellens.cli", "--db", str(tmp_path / "db.sqlite"), "proxy", "run",
                          "--upstream", f"{stub.url}/v1", "--style", "openai", "--session", "cli1"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=tmp_path)
    try:
        line = p.stdout.readline()
        assert line.startswith("mll proxy: http://127.0.0.1:") and f"-> {stub.url}/v1 (session cli1;" in line, line
        port = int(line.split("http://127.0.0.1:")[1].split("/")[0])
        assert send(port, "POST", "/v1/chat/completions",
                    chat_body("openai", [{"role": "user", "content": "x"}], tools=False), headers_for("openai"))[0] == 200
        assert len(stub.requests) == 1
        p.send_signal(signal.SIGINT)
        out, err = p.communicate(timeout=30)
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
        stub.close()
    assert p.returncode == 130, err
    assert "warning: single-user machine only" in err and f"127.0.0.1:{port}" in err
    con = store.open_ro()
    try:
        s = store.session_row(con, "cli1")
        assert s["ended_at"] and s["style"] == "openai" and len(store.requests(con, "cli1")) == 1
    finally:
        con.close()


# ---------------------------------------------------------------- minors m3, m4, m6

def _keepalive(make, **kw):
    plugins.active()
    stub = stubmod.Stub("agent-openai", keepalive=True, **kw)
    st = store.Store()
    px = server.Proxy(server.upstream_for(stub.url + "/v1", "openai"), st, "ka").start()
    return stub, px, st


def test_m3_upstream_connections_are_reused(make):
    stub, px, st = _keepalive(make)
    try:
        body = chat_body("openai", [{"role": "user", "content": "x"}], tools=False)
        direct = send(stub.port, "POST", "/v1/chat/completions", body, headers_for("openai"))
        stub.accepts = 0
        for _ in range(6):
            assert send(px.port, "POST", "/v1/chat/completions", body, headers_for("openai"))[2] == direct[2]
        assert stub.accepts == 1 and len(stub.requests) == 7
        assert send(px.port, "POST", "/v1/status/500", b"{}")[0] == 500        # an error status, read whole: kept
        assert send(px.port, "POST", "/v1/chat/completions", body, headers_for("openai"))[0] == 200
        assert stub.accepts == 1 and len(px.pool) <= server.POOL_MAX
        assert px.wait_done(8)
    finally:
        px.stop()
        stub.close()
        st.close()


def test_m3_never_pooled_after_close_redirect_or_stream(make):
    stub, px, st = make()                       # the stub says Connection: close: never pooled
    body = chat_body("openai", [{"role": "user", "content": "x"}], tools=False)
    for _ in range(3):
        send(px.port, "POST", "/v1/chat/completions", body, headers_for("openai"))
    send(px.port, "POST", "/v1/redirect", b"{}")
    send(px.port, "POST", "/v1/chat/completions", chat_body("openai", [{"role": "user", "content": "x"}],
                                                            stream=True), headers_for("openai"))
    assert px.wait_done(5)
    assert stub.accepts == 5 and px.pool == []


def test_M7_stale_idle_connection_discarded_before_sending(make):
    stub, px, st = _keepalive(make, close_after=1)   # every kept connection dies after one reply, unannounced
    try:
        body = chat_body("openai", [{"role": "user", "content": "x"}], tools=False)
        for i in range(3):
            s, h, data = send(px.port, "POST", "/v1/chat/completions", body, headers_for("openai"))
            assert s == 200 and json.loads(data)["model"] == "agent-m"
            with stub.closed:                          # the idle pooled connection is closed before the next send
                assert stub.closed.wait_for(lambda: stub.silent_closes > i, 10)
        assert px.wait_done(3)
        assert len(stub.requests) == 3 and stub.accepts == 3          # each request reached the upstream once
        assert [r["outcome"] for r in rows("ka")] == ["ok"] * 3
    finally:
        px.stop()
        stub.close()
        st.close()


def test_M7_death_after_the_upstream_read_it_is_502_never_resent(make):
    stub, px, st = _keepalive(make)
    try:
        body = chat_body("openai", [{"role": "user", "content": "x"}], tools=False)
        assert send(px.port, "POST", "/v1/chat/completions", body, headers_for("openai"))[0] == 200
        assert len(px.pool) == 1                        # the next request goes out on the pooled connection
        s, h, data = send(px.port, "POST", "/v1/drop", body, headers_for("openai"))
        assert s == 502 and json.loads(data)["error"]["code"] == "upstream_unreachable"
        assert [r[1] for r in stub.requests].count("/v1/drop") == 1 and stub.accepts == 1
        assert px.wait_done(2)
        assert [r["outcome"] for r in rows("ka")] == ["ok", "transport_error"]
    finally:
        px.stop()
        stub.close()
        st.close()


def test_m4_expect_100_continue(make):
    stub, px, st = make()
    body = chat_body("openai", [{"role": "user", "content": "x"}], tools=False)
    s = socket.create_connection(("127.0.0.1", px.port), timeout=10)
    try:
        s.sendall(f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{px.port}\r\nContent-Type: application/json\r\n"
                  f"Content-Length: {len(body)}\r\nExpect: 100-continue\r\n\r\n".encode())
        interim = b""
        while not interim.endswith(b"\r\n\r\n"):     # bounded by the socket timeout
            b = s.recv(1)
            if not b:
                break
            interim += b
        assert interim == b"HTTP/1.1 100 Continue\r\n\r\n"
        s.sendall(body)
        out = b""
        while True:
            b = s.recv(65536)
            if not b:
                break
            out += b
    finally:
        s.close()
    assert out.split()[1] == b"200" and stubmod.FINAL_TEXT.encode() in out
    assert "expect" not in {k.lower() for k in stub.requests[-1][2]}
    big = (f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{px.port}\r\nContent-Length: {server.MAX_BODY + 1}"
           "\r\nExpect: 100-continue\r\n\r\n")
    assert raw(px.port, big.encode()).split()[1] == b"413"           # refused before any 100, body never sent


def test_m6_report_reads_with_plain_read_only_mode(make, monkeypatch):
    stub, px, st = make()
    send(px.port, "POST", "/v1/chat/completions", chat_body("openai", [{"role": "user", "content": "x"}],
                                                            tools=False), headers_for("openai"))
    assert px.wait_done(1)
    seen = []
    real = store.sqlite3.connect

    def spy(target, *a, **k):
        seen.append((str(target), k.get("timeout")))
        return real(target, *a, **k)
    monkeypatch.setattr(store.sqlite3, "connect", spy)
    st.close()
    con = store.open_ro()
    assert len(store.requests(con, "t1")) == 1
    con.close()
    (target, timeout), = seen
    assert target.endswith("?mode=ro") and "immutable" not in target and timeout >= 5
    for f in st.dir.iterdir():
        if f.name.startswith("proxy.sqlite"):
            assert f.stat().st_mode & 0o777 == 0o600, f
    st.con = real(st.path)                       # the fixture closes it again


# ---------------------------------------------------------------- field trial v0.45.0 F1, F2

@pytest.mark.parametrize("style,system", [("openai", True), ("openai", False), ("anthropic", True),
                                          ("anthropic", False)])
def test_F1_one_conversation_is_one_chain(style, system):
    msgs = ([{"role": "system", "content": "sys"}] if style == "openai" and system else []) + [
        {"role": "user", "content": "task"}]
    chains = set()
    for i in range(5):
        b = {"model": "m", "messages": list(msgs)}
        if style == "anthropic" and system:
            b["system"] = "sys"
        chains.add(parse.parse_request(style, json.dumps(b).encode())["chain_material"])
        msgs += [{"role": "assistant", "content": f"a{i}"}, {"role": "user", "content": f"r{i}"}]
    assert len(chains) == 1 and None not in chains


def test_F1_report_chains_and_loops_both_styles(make):
    stub, px, st = make()
    stub2, px2, _ = make("agent-anthropic", "anthropic", session="an")
    assert agent(px, "openai") == 5 and agent(px2, "anthropic") == 5
    assert px.wait_done(5) and px2.wait_done(5)
    con = store.open_ro()
    docs = [report.build(con, s, None) for s in ("t1", "an")]
    con.close()
    for d in docs:
        assert d["chains"] == 1 and d["loops"]["count"] == 1 and d["loops"]["requests"] == 3


def test_F2_priced_model_without_usage_says_so():
    class Cost:
        def cost_of(self, *a):
            return 1.0, "x"
    row = {"model": "m", "usage_reported": 0, "input_tokens": None, "output_tokens": None,
           "cache_read_tokens": None, "cache_write_tokens": None}
    assert report._cost([row, row], "openai", Cost(), "public")["note"] == report.NOT_PRICED_USAGE
    assert report.NOT_PRICED_USAGE == "not priced (usage not reported)"

    class NoPrice:
        def cost_of(self, *a):
            return None, "no price on file"
    got = report._cost([dict(row, usage_reported=1, input_tokens=5)], "openai", NoPrice(), "public")
    assert got["note"] == report.NOT_PRICED_TABLE


# ---------------------------------------------------------------- 0.1.1 (backlog 177)

@pytest.mark.quiet
def test_177_idle_over_cap_clients_never_hold_up_the_accept_loop(make):
    stub, px, st = make()
    held = [socket.create_connection(("127.0.0.1", px.port), timeout=10) for _ in range(server.MAX_CONNECTIONS)]
    idle = []
    try:
        idle = [socket.create_connection(("127.0.0.1", px.port), timeout=10) for _ in range(3)]   # send nothing
        t0 = time.perf_counter()
        assert raw(px.port, b"GET /v1/models HTTP/1.1\r\n\r\n").split()[1] == b"503"
        took = time.perf_counter() - t0
        assert took < 0.9, took        # 0.1.0 drained each idle one first, 1 s each on the accept loop (≥ 3 s)
        assert px.wait_done(4)
        assert [r["outcome"] for r in rows()] == ["busy"] * 4
    finally:
        for s in held + idle:
            s.close()
    assert stub.requests == []


def test_177_past_busy_max_closed_at_once_and_recorded(make, monkeypatch):
    monkeypatch.setattr(server, "BUSY_MAX", 0)
    stub, px, st = make()
    held = [socket.create_connection(("127.0.0.1", px.port), timeout=10) for _ in range(server.MAX_CONNECTIONS)]
    try:
        try:
            got = raw(px.port, b"GET /v1/models HTTP/1.1\r\n\r\n")
        except ConnectionResetError:
            got = b""
        assert got == b""
        assert px.wait_done(1)
        assert [r["outcome"] for r in rows()] == ["busy"]
    finally:
        for s in held:
            s.close()


def test_188_busy_rows_carry_the_arrival_time(make, monkeypatch):
    """0.1.7 (backlog 188): an over-cap 503's row is timed when the connection arrived (the accept loop), not when the
    busy thread wrote it; both the threaded reply and the closed-at-once path."""
    stamp = "2026-01-01T00:00:00.000+00:00"
    monkeypatch.setattr(server, "_now", lambda: stamp)
    for busy_max in (server.BUSY_MAX, 0):
        monkeypatch.setattr(server, "BUSY_MAX", busy_max)
        stub, px, st = make()
        held = [socket.create_connection(("127.0.0.1", px.port), timeout=10) for _ in range(server.MAX_CONNECTIONS)]
        try:
            try:
                raw(px.port, b"GET /v1/models HTTP/1.1\r\n\r\n")
            except ConnectionResetError:
                pass
            assert px.wait_done(1)
            got = [(r["outcome"], r["ts"]) for r in rows()]
            assert got and all(x == ("busy", stamp) for x in got), got
        finally:
            for s in held:
                s.close()


def test_177_header_sessions_end_with_the_run_and_reopen_on_reuse():
    plugins.active()
    stub = stubmod.Stub("agent-openai")
    st = store.Store()
    stopper = server.Stopper()
    lines = []
    ready = threading.Event()

    def out(text):
        lines.append(text)
        ready.set()
    t = threading.Thread(target=server.run, args=(server.upstream_for(stub.url + "/v1", "openai"), st, "main1", 0),
                         kwargs={"out": out, "err": lambda _t: None, "stopper": stopper}, daemon=True)
    try:
        t.start()
        assert ready.wait(10)
        port = int(lines[0].split("http://127.0.0.1:")[1].split("/")[0])
        body = chat_body("openai", [{"role": "user", "content": "x"}], tools=False)
        for sid in ("hdr-a", "hdr-a", "hdr-b"):
            assert send(port, "POST", "/v1/chat/completions", body, {**headers_for("openai"), "X-MLL-Session": sid})[0] == 200
        stopper.request()
        t.join(30)
        assert not t.is_alive()
        con = store.open_ro()
        try:
            for sid in ("main1", "hdr-a", "hdr-b"):
                assert store.session_row(con, sid)["ended_at"], sid
        finally:
            con.close()
        st.session("hdr-a", "u", "openai", "loopback")       # a later run writes to it again: open until it ends
        con = store.open_ro()
        try:
            assert store.session_row(con, "hdr-a")["ended_at"] is None
            assert store.session_row(con, "hdr-a")["started_at"]
        finally:
            con.close()
    finally:
        if t.is_alive():
            stopper.request()
            t.join(30)
        stub.close()
        st.close()


# ---------------------------------------------------------------- 0.1.2: proxy remove

def _seed(sessions=(("s-a", True), ("s-b", True), ("s-open", False))):
    st = store.Store()
    try:
        for sid, ended in sessions:
            st.session(sid, "https://u.example/v1", "openai", "public")
            for _ in range(2):
                st.request({"session": sid, "method": "POST", "outcome": "ok", "path": "/v1/chat/completions"},
                           [{"name": "run", "args": '{"host":"10.0.0.5"}'}])
            if ended:
                st.end(sid)
    finally:
        st.close()


def _rm(tmp_path, *args, input=None, shell=False):
    cli = _cli()
    tok = cli.IN_SHELL.set(True) if shell else None
    try:
        return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "proxy", "remove", *args],
                                  input=input, prog_name="mll")
    finally:
        if tok is not None:
            cli.IN_SHELL.reset(tok)


def _ids():
    con = store.open_ro()
    try:
        return {r["id"] for r in store.sessions(con)}, \
            {r[0] for r in con.execute("SELECT DISTINCT session FROM proxy_request")}, \
            {r[0] for r in con.execute("SELECT DISTINCT session FROM proxy_tool_call")}
    finally:
        con.close()


def test_remove_one_session_with_yes_and_its_rows_go(tmp_path):
    _seed()
    r = _rm(tmp_path, "s-a", "--yes")
    assert r.exit_code == 0, r.output
    assert "removed s-a" in r.output
    sess, reqs, calls = _ids()
    assert sess == {"s-b", "s-open"} and reqs == {"s-b", "s-open"} and calls == {"s-b", "s-open"}


def test_remove_dry_run_lists_and_changes_nothing(tmp_path):
    _seed()
    before = (store.folder(create=False) / "proxy.sqlite").read_bytes()
    r = _rm(tmp_path, "s-a", "s-b", "--dry-run")
    assert r.exit_code == 0, r.output
    assert "s-a" in r.output and "2 requests" in r.output and "dry run: nothing removed" in r.output
    assert (store.folder(create=False) / "proxy.sqlite").read_bytes() == before
    assert _ids()[0] == {"s-a", "s-b", "s-open"}


def test_remove_unknown_name_removes_nothing(tmp_path):
    _seed()
    r = _rm(tmp_path, "s-a", "nope", "--yes")
    assert r.exit_code == 1 and "no proxy session nope" in r.output and "nothing removed" in r.output
    assert _ids()[0] == {"s-a", "s-b", "s-open"}


def test_remove_open_session_needs_force(tmp_path):
    _seed()
    r = _rm(tmp_path, "s-open", "--yes")
    assert r.exit_code == 1 and "no end time" in r.output and "--force" in r.output
    assert "s-open" in _ids()[0]
    r = _rm(tmp_path, "s-open", "--yes", "--force")
    assert r.exit_code == 0, r.output
    assert "s-open" not in _ids()[0]


def test_remove_needs_names_or_all_never_both(tmp_path):
    _seed()
    assert _rm(tmp_path, "--yes").exit_code == 2
    assert _rm(tmp_path, "s-a", "--all", "--yes").exit_code == 2
    assert _rm(tmp_path, "BAD NAME", "--yes").exit_code == 2
    assert _ids()[0] == {"s-a", "s-b", "s-open"}


def test_remove_all_ended_and_open_refused_without_force(tmp_path):
    _seed()
    r = _rm(tmp_path, "--all", "--yes")
    assert r.exit_code == 1 and "s-open" in r.output
    assert _ids()[0] == {"s-a", "s-b", "s-open"}
    r = _rm(tmp_path, "--all", "--yes", "--force")
    assert r.exit_code == 0, r.output
    assert _ids() == (set(), set(), set())


def test_remove_consent(tmp_path, monkeypatch):
    _seed()
    r = _rm(tmp_path, "s-a")                          # no terminal (CliRunner): --yes needed
    assert r.exit_code == 1 and "needs --yes" in r.output
    r = _rm(tmp_path, "s-a", shell=True)             # in the shell: --yes needed
    assert r.exit_code == 1 and "needs --yes" in r.output
    monkeypatch.setattr(mll_proxy, "_can_ask", lambda: True)
    r = _rm(tmp_path, "s-a", input="n\n")
    assert r.exit_code == 1 and "nothing removed" in r.output and "s-a" in _ids()[0]
    r = _rm(tmp_path, "s-a", input="y\n")
    assert r.exit_code == 0 and "s-a" not in _ids()[0]


def test_remove_json_and_no_store(tmp_path):
    r = _rm(tmp_path, "s-a", "--yes", "--json")      # no store at all: nothing created
    assert r.exit_code == 1 and json.loads(r.stdout)["unknown"] == ["s-a"]
    assert not store.folder(create=False).exists() or not (store.folder(create=False) / "proxy.sqlite").exists()
    _seed()
    r = _rm(tmp_path, "s-a", "s-b", "--yes", "--json")
    doc = json.loads(r.stdout)
    assert r.exit_code == 0 and [d["id"] for d in doc["removed"]] == ["s-a", "s-b"] and doc["dry_run"] is False
    assert doc["removed"][0]["requests"] == 2 and doc["removed"][0]["tool_calls"] == 2


def test_remove_leaves_no_hash_in_the_file(tmp_path):
    _seed((("s-a", True),))
    st = store.Store()
    h = st.mac('run\x00{"host":"10.0.0.5"}')
    st.close()
    d = store.folder(create=False)
    assert any(h.encode() in (d / f).read_bytes() for f in ("proxy.sqlite", "proxy.sqlite-wal") if (d / f).exists())
    assert _rm(tmp_path, "s-a", "--yes").exit_code == 0
    for f in ("proxy.sqlite", "proxy.sqlite-wal"):
        if (d / f).exists():
            assert h.encode() not in (d / f).read_bytes(), f


def test_remove_wr_m1_session_reopened_before_commit_is_kept(tmp_path):
    _seed()
    con = store.open_rw()
    try:
        st = store.Store()
        st.session("s-a", "u", "openai", "loopback")     # a run reuses the name after the check: open again
        st.close()
        assert store.remove(con, ["s-a", "s-b"]) == ["s-b"]
        assert store.remove(con, ["s-a"], force=True) == ["s-a"]
    finally:
        con.close()


# ---------------------------------------------------------------- 0.1.3: backlog 179 and the v0.45.1 m5 test gaps

class _GatedStore:
    """The real store, with `session(sid)` for one id held until `release` is set (to order threads, no sleeps)."""

    def __init__(self, st, sid):
        self.st, self.sid = st, sid
        self.entered, self.release = threading.Event(), threading.Event()

    def session(self, sid, *a):
        if sid == self.sid:
            self.entered.set()
            assert self.release.wait(20)
        return self.st.session(sid, *a)

    def __getattr__(self, name):
        return getattr(self.st, name)


def _ended(sid):
    con = store.open_ro()
    try:
        return store.session_row(con, sid)["ended_at"]
    finally:
        con.close()


def test_179_header_session_first_seen_after_end_sessions_is_ended():
    st = store.Store()
    try:
        px = server.Proxy(server.upstream_for("http://127.0.0.1:9/v1", "openai"), st, "main9")
        px.server.server_close()
        px.end_sessions()
        px.ensure_session("late")                    # a handler past the header check when the run ended
        assert _ended("main9") and _ended("late")
    finally:
        st.close()


def test_179_end_sessions_waits_for_a_session_write_in_flight():
    st = store.Store()
    gated = _GatedStore(st, "race")
    try:
        px = server.Proxy(server.upstream_for("http://127.0.0.1:9/v1", "openai"), gated, "main9")
        px.server.server_close()
        t1 = threading.Thread(target=px.ensure_session, args=("race",), daemon=True)
        t1.start()
        assert gated.entered.wait(20)                # the session write has started, not finished
        t2 = threading.Thread(target=px.end_sessions, daemon=True)
        t2.start()
        t2.join(0.5)                                 # 0.1.2: end_sessions ran here and the write reopened "race"
        gated.release.set()
        t1.join(20)
        t2.join(20)
        assert not t1.is_alive() and not t2.is_alive()
        assert _ended("main9") and _ended("race")
    finally:
        gated.release.set()
        st.close()


class _FailingDelete:
    """A connection whose session DELETE raises mid-transaction (after the request and tool-call deletes ran)."""

    def __init__(self, con):
        self.con = con

    def execute(self, sql, *a):
        if sql.startswith("DELETE FROM proxy_session"):
            raise sqlite3.OperationalError("disk I/O error (test)")
        return self.con.execute(sql, *a)

    def __getattr__(self, name):
        return getattr(self.con, name)


def test_remove_m5_failing_delete_rolls_back_everything(tmp_path, monkeypatch):
    _seed()
    real = store.open_rw
    monkeypatch.setattr(store, "open_rw", lambda: (lambda c: c and _FailingDelete(c))(real()))
    r = _rm(tmp_path, "s-a", "s-b", "--yes")
    assert r.exit_code == 1 and "nothing removed" in r.output
    assert _ids() == ({"s-a", "s-b", "s-open"},) * 3


def test_remove_m5_busy_store_removes_rows_and_warns(tmp_path):
    _seed()
    reader = sqlite3.connect(store.folder(create=False) / "proxy.sqlite")
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM proxy_request").fetchone()   # a live read transaction holds the WAL
        r = _rm(tmp_path, "s-a", "--yes")
    finally:
        reader.close()
    assert r.exit_code == 0, r.output
    assert "removed s-a" in r.output and "could not be compacted" in r.output
    assert "s-a" not in _ids()[0]


def test_remove_m5_all_with_no_store_creates_nothing(tmp_path):
    r = _rm(tmp_path, "--all", "--yes")
    assert r.exit_code == 0 and "no proxy sessions recorded" in r.output
    assert not (store.folder(create=False) / "proxy.sqlite").exists()


def test_remove_m5_json_dry_run(tmp_path):
    _seed()
    r = _rm(tmp_path, "s-a", "--dry-run", "--json")
    doc = json.loads(r.stdout)
    assert r.exit_code == 0 and doc["dry_run"] is True and [d["id"] for d in doc["removed"]] == ["s-a"]
    assert "s-a" in _ids()[0]


# ---------------------------------------------------------------- 0.1.4 (mll-gui 0.20.0): read_api, events, stdin EOF

def _ra(tmp_path):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    state = lens.ext.get("proxy")
    assert state is not None and callable(getattr(state, "read_api", None))
    ra = state.read_api()
    assert ra.READ_API >= 1 and isinstance(ra.version, str)
    return lens, ra


def test_014_read_api_shape_and_no_hash_leaves(tmp_path):
    lens, ra = _ra(tmp_path)
    assert re.fullmatch(ra.SESSION_PATTERN, "s-a") and ra.SESSION_PATTERN == mll_proxy.SESSION_RE.pattern
    _seed()
    st = store.Store()
    try:
        st.request({"session": "s-a", "method": "POST", "outcome": "ok", "path": "/v1/x", "chain": "CHAINHASH" * 4})
        args_hash = st.mac('run\x00{"host":"10.0.0.5"}')
    finally:
        st.close()
    docs = [ra.sessions(), ra.report("s-a", lens), ra.requests("s-a")]
    assert [s["id"] for s in docs[0]["sessions"]] == ["s-a", "s-b", "s-open"]
    assert docs[1]["report"]["requests"]["total"] == 3
    rows = docs[2]["rows"]
    assert [r["path"] for r in rows] == ["/v1/chat/completions", "/v1/chat/completions", "/v1/x"]
    assert rows[0]["tools"] == [{"name": "run", "repeat": False}] and rows[1]["tools"] == [{"name": "run", "repeat": True}]
    assert set(rows[0]) == set(ra.REQUEST_FIELDS) | {"tools"} and docs[2]["last"] == rows[-1]["id"]
    blob = json.dumps(docs)
    assert "CHAINHASH" not in blob and args_hash not in blob
    after = ra.requests("s-a", after=rows[0]["id"], limit=1)
    assert [r["id"] for r in after["rows"]] == [rows[1]["id"]]
    assert ra.report("nope", lens) == {"report": None} and ra.report("../x", lens) == {"report": None}
    assert ra.requests("BAD", after=-5) == {"rows": [], "last": 0}


def test_014_read_api_without_a_store_creates_nothing(tmp_path):
    _lens, ra = _ra(tmp_path)
    assert ra.sessions() == {"sessions": []} and ra.requests("s-a") == {"rows": [], "last": 0}
    assert ra.report("s-a") == {"report": None}
    assert not store.folder(create=False).exists()


def _run_proc(tmp_path, stub, *extra, stdin=subprocess.DEVNULL):
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_PLUGINS")}
    env["MODELLENS_HOME"] = os.environ["MODELLENS_HOME"]
    return subprocess.Popen([sys.executable, "-m", "modellens.cli", "--db", str(tmp_path / "db.sqlite"), "proxy", "run",
                             "--upstream", f"{stub.url}/v1", "--style", "openai", "--session", "gui1", *extra],
                            stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=tmp_path)


def _port_of(line):
    assert line.startswith("mll proxy: http://127.0.0.1:"), line
    return int(line.split("http://127.0.0.1:")[1].split("/")[0])


def test_014_events_arrive_one_per_request_through_a_real_pipe(tmp_path):
    stub = stubmod.Stub("agent-openai")
    p = _run_proc(tmp_path, stub, "--events")
    try:
        port = _port_of(p.stdout.readline())
        body = chat_body("openai", [{"role": "user", "content": "x"}], tools=False)
        assert send(port, "POST", "/v1/chat/completions", body, headers_for("openai"))[0] == 200
        assert p.stdout.readline() == "mll proxy: event 1 session gui1\n"      # read before the next request: flushed
        assert send(port, "POST", "/v1/chat/completions", body,
                    {**headers_for("openai"), "X-MLL-Session": "hdr-x"})[0] == 200
        assert p.stdout.readline() == "mll proxy: event 2 session hdr-x\n"
        assert send(port, "POST", "/v1/chat/completions", body, headers_for("openai"), host="evil:1")[0] == 400
        assert p.stdout.readline() == "mll proxy: event 3 session gui1\n"      # refused requests count too
        p.send_signal(signal.SIGINT)
        out, _err = p.communicate(timeout=30)
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
        stub.close()
    assert p.returncode == 130 and out == ""


def test_014_no_event_lines_without_the_flag(tmp_path):
    stub = stubmod.Stub("agent-openai")
    p = _run_proc(tmp_path, stub)
    try:
        port = _port_of(p.stdout.readline())
        assert send(port, "POST", "/v1/chat/completions",
                    chat_body("openai", [{"role": "user", "content": "x"}], tools=False), headers_for("openai"))[0] == 200
        p.send_signal(signal.SIGINT)
        out, _err = p.communicate(timeout=30)
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
        stub.close()
    assert p.returncode == 130 and out == ""


def test_014_stdin_eof_stops_the_run_and_ends_its_sessions(tmp_path):
    stub = stubmod.Stub("agent-openai")
    p = _run_proc(tmp_path, stub, "--stop-on-stdin-eof", stdin=subprocess.PIPE)
    try:
        port = _port_of(p.stdout.readline())
        assert send(port, "POST", "/v1/chat/completions",
                    chat_body("openai", [{"role": "user", "content": "x"}], tools=False),
                    {**headers_for("openai"), "X-MLL-Session": "hdr-y"})[0] == 200
        p.stdin.close()                                   # the GUI went away, however it ended
        p.communicate(timeout=30)
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
        stub.close()
    assert p.returncode == 130
    con = store.open_ro()
    try:
        assert store.session_row(con, "gui1")["ended_at"] and store.session_row(con, "hdr-y")["ended_at"]
    finally:
        con.close()


def test_014_sigint_with_stdin_still_open_exits_130(tmp_path):
    """mll-gui 0.20.0 build: the GUI keeps the pipe open and stops the proxy with SIGINT; the stdin watcher must not
    abort interpreter shutdown (a buffered read held the stdin lock: SIGABRT, -6)."""
    stub = stubmod.Stub("agent-openai")
    p = _run_proc(tmp_path, stub, "--stop-on-stdin-eof", "--events", stdin=subprocess.PIPE)
    try:
        _port_of(p.stdout.readline())
        p.send_signal(signal.SIGINT)
        code = p.wait(timeout=30)                          # stdin stays open (no communicate)
        err = p.stderr.read()
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stdin.close()
        stub.close()
    assert code == 130 and "Fatal Python error" not in err
    con = store.open_ro()
    try:
        assert store.session_row(con, "gui1")["ended_at"]
    finally:
        con.close()


def test_014_event_writer_never_raises_and_stops_once():
    class Broken:
        def write(self, _t):
            raise BrokenPipeError(32, "Broken pipe")

        def flush(self):
            pass

    class Stop:
        n = 0

        def request(self):
            self.n += 1
    stop = Stop()
    w = server.EventWriter(Broken(), stop)
    w.write(1, "a")
    w.write(2, "a")
    assert w.failed and stop.n == 1


def test_014_wr_m5_stopper_request_after_close_writes_nothing():
    st = server.Stopper()
    st.close()
    st.request()                                   # a late EventWriter failure at exit: no write to a closed fd
    st.close()
    assert st.flag and st.closed


def test_180_no_orphan_row_after_remove_and_ts_is_the_arrival_time():
    """0.1.5 (backlog 180): a request written after `proxy remove` deleted its session leaves no row; `ts` is kept."""
    st = store.Store()
    try:
        st.session("gone", "u", "openai", "loopback")
        st.session("kept", "u", "openai", "loopback")
        assert st.request({"session": "kept", "method": "POST", "outcome": "ok", "ts": "2026-01-01T00:00:00.000+00:00"},
                          [{"name": "t", "args": "{}"}]) is not None
        con = store.open_rw()
        try:
            assert store.remove(con, ["gone"], force=True) == ["gone"]
        finally:
            con.close()
        assert st.request({"session": "gone", "method": "POST", "outcome": "ok"}, [{"name": "t", "args": "{}"}]) is None
        con = store.open_ro()
        try:
            assert con.execute("SELECT COUNT(*) FROM proxy_request WHERE session='gone'").fetchone()[0] == 0
            assert con.execute("SELECT COUNT(*) FROM proxy_tool_call WHERE session='gone'").fetchone()[0] == 0
            assert [r["ts"] for r in store.requests(con, "kept")] == ["2026-01-01T00:00:00.000+00:00"]
        finally:
            con.close()
    finally:
        st.close()


def test_180_forward_takes_ts_before_the_upstream_call():
    src = (Path(server.__file__)).read_text()
    fwd = src[src.index("    def _forward("):src.index("        try:\n            conn, resp = self._request(")]
    assert '"ts": getattr(self, "_arrived", None) or _now()' in fwd


def test_183_refused_rows_carry_the_arrival_time(monkeypatch):
    """0.1.6 (backlog 183): a refused request's row is timed when it arrived, not when the row was written."""
    src = Path(server.__file__).read_text()
    assert "arrived = getattr(self, \"_arrived\", None) or _now()" in src
    assert "p.record_refused(session or p.session, self.command, code, ts=arrived)" in src
    st = store.Store()
    try:
        st.session("r183", "u", "openai", "loopback")
        px = server.Proxy(server.upstream_for("http://127.0.0.1:9/v1", "openai"), st, "r183")
        px.record_refused("r183", "GET", "bad_host", ts="2026-01-01T00:00:00.000+00:00")
        px.record_refused("r183", "GET", "bad_host")
        con = store.open_ro()
        try:
            ts = [r["ts"] for r in store.requests(con, "r183")]
        finally:
            con.close()
        assert ts[0] == "2026-01-01T00:00:00.000+00:00" and ts[1] > ts[0]
        px.server.server_close()
    finally:
        st.close()
