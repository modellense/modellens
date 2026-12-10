# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.59.0: the WebSocket opening handshake of the API-route check (/realtime, /live), against loopback raw-socket
servers only (no real host)."""
from __future__ import annotations

import base64
import hashlib
import socket
import threading
import time

import pytest

from modellens import api_routes as ar
from modellens import hooks, wshandshake as wh
from modellens import service_probes as sp
from modellens.detectors import endpoint as ep

KEY = "sk-wsroutes-0123456789abcdefghij"


def test_accept_rfc_6455_vector():
    assert wh.accept_for("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
    k = wh.new_key()
    assert len(base64.b64decode(k)) == 16 and k != wh.new_key()


# ---------------------------------------------------------------- the request
def test_request_bytes_shape():
    raw, host, port, tls = wh.request_bytes("https://api.example.com/v1/realtime",
                                            {"Authorization": f"Bearer {KEY}", "content-type": "application/json",
                                             "Upgrade": "h2c", "Host": "evil"}, "a2V5a2V5a2V5a2V5a2V5aw==")
    text = raw.decode()
    assert (host, port, tls) == ("api.example.com", 443, True)
    lines = text.split("\r\n")
    assert lines[0] == "GET /v1/realtime HTTP/1.1" and text.endswith("\r\n\r\n")
    assert "Host: api.example.com" in lines and "Upgrade: websocket" in lines and "Connection: Upgrade" in lines
    assert "Sec-WebSocket-Version: 13" in lines and "Sec-WebSocket-Key: a2V5a2V5a2V5a2V5a2V5aw==" in lines
    assert f"Authorization: Bearer {KEY}" in lines
    low = text.lower()
    assert "content-type" not in low and "h2c" not in low and "evil" not in low
    assert "sec-websocket-protocol" not in low and "sec-websocket-extensions" not in low   # nothing configured


@pytest.mark.parametrize("url, host_line, port", [
    ("http://127.0.0.1:8080/v1/live", "Host: 127.0.0.1:8080", 8080),
    ("http://[::1]:9000/live", "Host: [::1]:9000", 9000),
    ("https://example.com:443/x", "Host: example.com", 443),
])
def test_host_header(url, host_line, port):
    raw, _, p, _ = wh.request_bytes(url, {}, "a2V5a2V5a2V5a2V5a2V5aw==")
    assert host_line in raw.decode().split("\r\n") and p == port


@pytest.mark.parametrize("url", ["https://a.example/x?model=gpt", "https://a.example/x#f", "https://u:p@a.example/x",
                                 "ftp://a.example/x", "https:///x", "https://a.example/a b"])
def test_request_refuses_query_userinfo_and_odd_urls(url):
    with pytest.raises(wh.HandshakeError):
        wh.request_bytes(url, {}, "k")


@pytest.mark.parametrize("headers", [{"x-a": "v\r\nInjected: 1"}, {"x\nb": "v"}, {"x-a": "café"}, {"": "v"}])
def test_request_refuses_header_injection(headers):
    with pytest.raises(wh.HandshakeError):
        wh.request_bytes("https://a.example/x", headers, "k")


def test_parse_head():
    st, h = wh.parse_head(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nX-A: 1\r\nx-a: 2")
    assert st == 101 and h == {"upgrade": "websocket", "x-a": "1, 2"}
    for bad in (b"garbage", b"HTTP/1.1 1x1 no", b"HTTP/1.1 101 OK\r\nno colon line", b"HTTP/2 200 OK"):
        with pytest.raises(wh.HandshakeError):
            wh.parse_head(bad)


def test_verdict():
    k = "dGhlIHNhbXBsZSBub25jZQ=="
    good = {"upgrade": "WebSocket", "sec-websocket-accept": "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="}
    assert wh.verdict(101, good, k) == "valid"
    assert wh.verdict(101, {**good, "upgrade": "h2c"}, k) == "invalid"
    assert wh.verdict(101, {**good, "sec-websocket-accept": "x"}, k) == "invalid"
    assert wh.verdict(101, {"upgrade": "websocket"}, k) == "missing"
    assert wh.verdict(401, good, k) is None


# ---------------------------------------------------------------- loopback raw servers
class RawServer:
    """One-thread loopback server: for each connection read the head, answer `reply(head)`, then wait up to
    `linger` seconds for anything else the client sends (recorded in `after`) and close."""

    def __init__(self, reply, linger: float = 0.3, read_head: bool = True):
        self.reply, self.linger, self.read_head = reply, linger, read_head
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.1)              # close() is seen within 0.1 s
        self.port = self.sock.getsockname()[1]
        self.heads: list[bytes] = []
        self.after: list[int] = []
        self.connections = 0
        self._stop = False
        self.t = threading.Thread(target=self._serve, daemon=True)
        self.t.start()

    def _serve(self):
        while not self._stop:
            try:
                c, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.connections += 1
            with c:
                c.settimeout(5)
                buf = b""
                try:
                    while self.read_head and b"\r\n\r\n" not in buf:
                        chunk = c.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                except OSError:
                    pass
                head, _, rest = buf.partition(b"\r\n\r\n")
                self.heads.append(head)
                out = self.reply(head)
                if out is None:                    # say nothing: the client's timeout ends it
                    time.sleep(self.linger)
                    self.after.append(len(rest))
                    continue
                try:
                    c.sendall(out)
                except OSError:
                    pass
                n = len(rest)
                c.settimeout(self.linger)
                try:
                    while chunk := c.recv(4096):
                        n += len(chunk)
                except OSError:
                    pass
                self.after.append(n)

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def close(self):
        self._stop = True
        self.sock.close()
        self.t.join(timeout=10)


def _key_of(head: bytes) -> str:
    for ln in head.decode("iso-8859-1").split("\r\n"):
        if ln.lower().startswith("sec-websocket-key:"):
            return ln.split(":", 1)[1].strip()
    return ""


def routed(head: bytes) -> bytes:
    """/realtime: 101 + valid accept + a frame; /bad: 101 + wrong accept; /noaccept: 101 without one; /live: 401;
    /redirect: 302 to another host; anything else 404."""
    path = head.split(b" ")[1].decode()
    accept = base64.b64encode(hashlib.sha1((_key_of(head) + wh.GUID).encode()).digest()).decode()
    if path.endswith(("/realtime", "/bad", "/noaccept")):
        acc = "" if path.endswith("/noaccept") else \
            f"Sec-WebSocket-Accept: {'AAAA' if path.endswith('/bad') else accept}\r\n"
        return (f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n{acc}"
                f"Sec-WebSocket-Protocol: realtime\r\nServer: loop-ws {KEY}\r\n\r\n").encode() + b"\x81\x05hello"
    if path.endswith("/live"):
        return b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n"
    if path.endswith("/redirect"):
        return b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.2:9/elsewhere\r\nContent-Length: 0\r\n\r\n"
    return b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n"


@pytest.fixture
def srv():
    s = RawServer(routed)
    yield s
    s.close()


def test_101_valid_closes_without_reading_or_sending_a_frame(srv):
    st, h, d = wh.handshake(srv.url("/v1/realtime"), {"authorization": f"Bearer {KEY}"}, timeout=5)
    assert st == 101 and d == {"accept": "valid"} and h["sec-websocket-protocol"] == "realtime"
    srv.close()
    assert srv.after == [0]                       # the client sent nothing after its head: no frame, no close frame
    head = srv.heads[0].decode()
    assert head.startswith("GET /v1/realtime HTTP/1.1\r\n") and "?" not in head.split("\r\n")[0]


@pytest.mark.parametrize("path, status, accept", [("/v1/bad", 101, "invalid"), ("/v1/noaccept", 101, "missing"),
                                                  ("/v1/live", 401, None), ("/v1/nothing", 404, None),
                                                  ("/v1/redirect", 302, None)])
def test_other_answers(srv, path, status, accept):
    st, _, d = wh.handshake(srv.url(path), {}, timeout=5)
    assert (st, d["accept"]) == (status, accept)
    srv.close()
    assert srv.connections == 1                   # a redirect is never followed


def test_header_cap_and_line_cap():
    big = RawServer(lambda h: b"HTTP/1.1 101 X\r\n" + b"X-Pad: " + b"a" * (wh.MAX_HEAD + 10) + b"\r\n\r\n")
    many = RawServer(lambda h: b"HTTP/1.1 101 X\r\n" + b"X: 1\r\n" * (wh.MAX_LINES + 5) + b"\r\n")
    try:
        for s in (big, many):
            with pytest.raises(wh.HandshakeError):
                wh.handshake(s.url("/v1/realtime"), {}, timeout=5)
    finally:
        big.close()
        many.close()


def test_silent_server_is_bounded_by_the_timeout():
    s = RawServer(lambda h: None, linger=1.5)
    try:
        t0 = time.monotonic()
        with pytest.raises((wh.HandshakeError, OSError)):
            wh.handshake(s.url("/v1/realtime"), {}, timeout=0.5)
        assert time.monotonic() - t0 < 1.4
    finally:
        s.close()


def test_closed_before_head_ends():
    s = RawServer(lambda h: b"HTTP/1.1 101 Switch")
    try:
        with pytest.raises(wh.HandshakeError):
            wh.handshake(s.url("/v1/realtime"), {}, timeout=5)
    finally:
        s.close()


# ---------------------------------------------------------------- through the client and the stage
def test_requests_transport_dispatches_the_handshake(srv):
    st, _, d = ep.requests_transport(ep.WEBSOCKET, srv.url("/v1/realtime"), {}, None)
    assert st == 101 and d == {"accept": "valid"}


def _stage(srv, key=KEY):
    base = srv.url("/v1")
    spec = sp.load()
    c = ep.client_for(base, "m", "openai", key, ep.requests_transport)
    planned = ar.plan(spec.api_routes, base, "openai", 2, keyed=bool(key))
    return c, planned


def test_stage_against_a_loopback_handshake_server(srv):
    c, planned = _stage(srv)
    rows, det = ar.run(c, planned)
    ws = {r["route"]: r for r in rows if r["method"] == ar.WEBSOCKET}
    assert ws["realtime"]["class"] == "present" and ws["realtime"]["status"] == 101
    assert ws["realtime"]["websocket"]["accept"] == "valid" and ws["realtime"]["websocket"]["subprotocol"] == "realtime"
    assert KEY not in ws["realtime"]["websocket"]["server"]          # scrubbed with the key in use
    assert ws["live"]["class"] == "auth required" and det["control_ws"] == 404
    srv.close()
    handshakes = [h.decode() for h in srv.heads if b"upgrade: websocket" in h.lower()]
    assert len(handshakes) == 3                                      # the handshake control + realtime + live
    assert handshakes[0].startswith(f"GET /v1{ar.CONTROL_PATH} HTTP/1.1")
    for h in handshakes:
        assert f"authorization: bearer {KEY}".lower() in h.lower() and "?" not in h.split("\r\n")[0]
    assert {n for h, n in zip(srv.heads, srv.after) if b"upgrade: websocket" in h.lower()} == {0}   # never a frame
    assert c.replies == []


def test_a_server_accepting_every_handshake_is_inconclusive():
    def any_101(head):
        accept = base64.b64encode(hashlib.sha1((_key_of(head) + wh.GUID).encode()).digest()).decode()
        return f"HTTP/1.1 101 OK\r\nUpgrade: websocket\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode()
    s = RawServer(any_101)
    try:
        c, planned = _stage(s)
        rows, det = ar.run(c, [p for p in planned if p.method == ar.WEBSOCKET])
        assert {r["class"] for r in rows} == {"inconclusive"}
        assert any("accepted the WebSocket handshake" in n for n in det["notes"])
    finally:
        s.close()


def test_no_key_no_stage_and_plan_only_sends_nothing(srv, monkeypatch):
    assert _stage(srv, key="")[1] == []
    c, planned = _stage(srv)
    monkeypatch.setattr(hooks, "plan_only", lambda: True)
    with pytest.raises(hooks.PlanOnlyBreach):
        ar.run(c, planned)
    srv.close()
    assert srv.connections == 0


@pytest.mark.parametrize("status, accept, control, caccept, cls", [
    (101, "valid", 404, None, "present"), (101, "invalid", 404, None, "inconclusive"),
    (101, "missing", 404, None, "inconclusive"), (101, "valid", 101, "valid", "inconclusive"),
    (401, None, 404, None, "auth required"), (403, None, 404, None, "auth required"),
    (401, None, 401, None, "inconclusive"), (404, None, 404, None, "not found"), (410, None, 404, None, "not found"),
    (426, None, 404, None, "inconclusive"), (400, None, 404, None, "inconclusive"), (200, None, 404, None, "inconclusive"),
    (302, None, 404, None, "redirect"), (429, None, 404, None, "rate limited"), (503, None, 404, None, "error"),
    (None, None, 404, None, "no reply"), (True, None, 404, None, "no reply"),
])
def test_classify_ws(status, accept, control, caccept, cls):
    assert ar.classify_ws(status, accept, control, caccept) == cls


def test_ws_kept_keeps_only_server_and_subprotocol():
    kept = ar.ws_kept({"Server": f"edge {KEY}", "Sec-WebSocket-Protocol": "realtime\x1b[2J", "Set-Cookie": "s=1",
                       "Sec-WebSocket-Accept": "x"}, "valid", KEY)
    assert kept == {"accept": "valid", "server": "edge ***", "subprotocol": "realtime\\x1b[2J"}
    assert ar.ws_kept({"server": "https://h/x?token=1"}, None) == {}
    assert ar.ws_kept(None, "bogus") == {}


def test_drift_and_keyless_never_send_the_stage():
    from modellens import drift
    assert all(s.name != ep.ROUTES_STAGE for s in ep.drift_stages("openai", 9))
    assert ep.ROUTES_STAGE not in str(drift.STAGES)
    # a keyless profile's client carries no key, so the stage never plans (`applies` needs a key)
    assert ar.plan(sp.load().api_routes, "https://api.example.com/v1", "openai", 9, keyed=False) == []


# ---------------------------------------------------------------- review fixes
def test_review_m1_echoed_key_without_a_known_shape_is_scrubbed():
    odd = "zz-odd-key-0123456789-ABCDEFGHIJ"            # no secrets.SHAPES shape: only the key in use catches it
    kept = ar.ws_kept({"Sec-WebSocket-Protocol": odd, "Server": f"srv {odd}"}, "valid", odd)
    assert odd not in str(kept) and kept["subprotocol"] == "***" and kept["server"] == "srv ***"


def test_review_m5_budget_refusal_is_not_counted_as_sent():
    class Spent:
        api_key = KEY

        def route_request(self, *a):
            raise ep.RequestBudget("request budget spent")
    planned = ar.plan(sp.load().api_routes, "https://api.example.com/v1", "openai", 2, True)
    rows, det = ar.run(Spent(), planned)
    assert rows == [] and det["sent"] == 0 and "budget spent" in det["notes"][0]


def test_review_m6_tls_is_verified(tmp_path, monkeypatch):
    import shutil
    import ssl
    import subprocess
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("no openssl CLI")
    c, k = tmp_path / "c.pem", tmp_path / "k.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-keyout", str(k), "-out", str(c), "-days", "2", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"], check=True, capture_output=True, timeout=60)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(c), str(k))

    class TLSServer(RawServer):
        def _serve(self):
            while not self._stop:
                try:
                    raw, _ = self.sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                self.connections += 1
                try:
                    with ctx.wrap_socket(raw, server_side=True) as s:
                        s.settimeout(5)
                        head = b""
                        while b"\r\n\r\n" not in head and (chunk := s.recv(4096)):
                            head += chunk
                        s.sendall(routed(head.partition(b"\r\n\r\n")[0]))
                except (OSError, ssl.SSLError):
                    pass
    srv = TLSServer(routed)
    try:
        url = f"https://localhost:{srv.port}/v1/realtime"
        monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
        monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
        with pytest.raises(ssl.SSLError):
            wh.handshake(url, {}, timeout=5)                  # self-signed: refused without the bundle
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(c))
        st, _, d = wh.handshake(url, {}, timeout=5)
        assert st == 101 and d == {"accept": "valid"}
    finally:
        srv.close()


def test_work_review_w3_budget_refusal_not_counted_in_route_sent():
    c = ep.client_for("https://api.example.com/v1", "m", "openai", KEY, lambda *a, **k: (404, {}, {}))
    c.request_limit = 0
    with pytest.raises(ep.RequestBudget):
        c.route_request("POST", "/v1/x", "https://api.example.com/v1/x", {})
    assert c.route_sent == 0


def test_work_review_w4_ca_directory_is_used(tmp_path, monkeypatch):
    seen = {}
    real = wh.ssl.create_default_context

    def spy(**kw):
        seen.update(kw)
        return real()
    monkeypatch.setattr(wh.ssl, "create_default_context", spy)
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(tmp_path))
    wh._context()
    assert seen == {"capath": str(tmp_path)}
