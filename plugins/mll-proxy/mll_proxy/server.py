# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The listener (core): 127.0.0.1 only, one upstream, a tap that
never changes a request or a reply.

Each client connection gets a thread (`ThreadingHTTPServer`, at most `MAX_CONNECTIONS` open; past it a 503 JSON error,
recorded `busy`). A request that passes the checks is sent to the upstream with the client's own headers and body bytes
(hop-by-hop headers, `Host`, `Expect` and `X-MLL-Session` dropped); the reply goes back as it arrives, close-delimited
(HTTP/1.0 handler, `Connection: close`). The tee (≤ 8 MiB) is parsed after the client's side is shut, so measuring never
delays the agent."""
from __future__ import annotations

import errno
import http.client
import ipaddress
import json
import os
import re
import select
import signal
import socket
import ssl
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from modellens.plugin_api import endpoint, key_alias, passive_record, scrub

from . import parse
from .store import now as _now

MAX_CONNECTIONS = 32
MAX_BODY = 32 * 1024 * 1024
CONNECT_TIMEOUT = 30
READ_TIMEOUT = 600
CLIENT_TIMEOUT = 60                 # reading the client's request
CHUNK = 64 * 1024
DRAIN_MAX = 64 * 1024
POOL_MAX = 8                        # idle upstream connections kept for reuse (LIFO)
BUSY_MAX = 8                        # 0.1.1 (backlog 177): 503 replies being written at once, off the accept loop
BUSY_DRAIN_TIMEOUT = 1.0
SESSION_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
HOP_BY_HOP = frozenset({"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
                        "trailers", "transfer-encoding", "upgrade", "proxy-connection"})
DROP_REQUEST = HOP_BY_HOP | {"host", "x-mll-session", "expect", "content-length"}
DROP_RESPONSE = HOP_BY_HOP | {"content-length"}
KEY_HEADERS = ("authorization", "x-api-key", "api-key", "x-goog-api-key")
QUERY_KEYS = ("key", "api_key")
LOOPBACK = ("127.0.0.1", "::1", "localhost")
LOCAL_PREFIX = "/v1"
# fixed refusal codes (recorded; never the offending path, header or value)
REFUSALS = {"bad_host": 400, "absolute_form": 400, "bad_path": 400, "not_under_base": 404, "method": 405,
            "browser": 403, "length_required": 411, "too_large": 413, "busy": 503}
O3_WARNING = ("single-user machine only: while it runs, any local process that can reach 127.0.0.1:{port} can send "
              "requests through it to {upstream} with its own key")


class UpstreamError(ValueError):
    """An upstream mll-proxy refuses (CLI exit 2, nothing bound)."""


@dataclass(frozen=True)
class Upstream:
    style: str              # openai | anthropic
    scheme: str
    host: str
    port: int
    root: str               # the path a forwarded request path (after LOCAL_PREFIX) is appended to
    shown: str              # scheme://host[:port]/path, nothing else
    host_class: str         # loopback | private | public | a provider host

    def target(self, client_path: str) -> str | None:
        """M1: the upstream path for a client path under `/v1`, or None (not under the local base)."""
        if client_path == LOCAL_PREFIX:
            rest = ""
        elif client_path.startswith(LOCAL_PREFIX + "/"):
            rest = client_path[len(LOCAL_PREFIX):]
        else:
            return None
        return (self.root + rest) or "/"

    def local_base(self, port: int) -> str:
        return f"http://127.0.0.1:{port}" + (LOCAL_PREFIX if self.style == "openai" else "")


def upstream_for(base_url: str, style: str) -> Upstream:
    """The forwarding root per style (M1): OpenAI style = the base URL's path (SDKs append `/chat/completions` to a
    base ending in `/v1`, the printed local base); Anthropic style = `endpoint.request_base` (the base with `/v1`
    once), since SDKs append `/v1/messages` to a bare local origin."""
    problem = endpoint.url_credential_problem(base_url)
    if problem:
        raise UpstreamError(f"the upstream URL has {problem}: give scheme://host[:port]/path only")
    if style not in ("openai", "anthropic"):
        raise UpstreamError("--style must be openai or anthropic")
    try:
        u = urlsplit(base_url)
        port = u.port
    except ValueError:
        raise UpstreamError("the upstream URL cannot be read") from None
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host:
        raise UpstreamError("the upstream must be an http(s) URL")
    if u.scheme == "http" and not _loopback(host):
        raise UpstreamError("http:// is refused for a remote upstream (the key would cross the network in clear); "
                            "use https://")
    port = port or (443 if u.scheme == "https" else 80)
    base = base_url.rstrip("/")
    root = urlsplit(endpoint.request_base(base, "anthropic") if style == "anthropic" else base).path
    root = root.rstrip("/")
    hp = f"[{host}]" if ":" in host else host
    default = (u.scheme == "https" and port == 443) or (u.scheme == "http" and port == 80)
    shown = f"{u.scheme}://{hp}{'' if default else f':{port}'}{u.path.rstrip('/')}"
    return Upstream(style, u.scheme, host, port, root, shown, host_class(host))


PROVIDER_HOSTS = ("api.anthropic.com", "api.openai.com")   # = core hooks.PROVIDER_HOSTS (pinned by a test)


def host_class(host: str) -> str:
    """The class a plan of mll's would carry for this host (core `hooks.host_class`'s rule, no DNS; pinned equal by a
    test): an exact provider host, loopback, private or public."""
    host = host.lower()
    if host in PROVIDER_HOSTS:
        return host
    if host == "localhost" or host.endswith(".localhost"):
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "public"
    if ip.is_loopback:
        return "loopback"
    return "private" if ip.is_private or ip.is_link_local else "public"


def _loopback(host: str) -> bool:
    if host in LOOPBACK:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def path_ok(path: str) -> bool:
    if not path.startswith("/") or path.startswith("//"):
        return False
    low = path.lower()
    if "\\" in path or "%2e" in low or "%2f" in low or "%5c" in low:
        return False
    if any(ord(c) < 0x20 or ord(c) == 0x7f or c == " " for c in path):
        return False
    segs = path[1:].split("/")
    return all(s not in (".", "..") for s in segs) and all(segs[:-1])


def keys_of(headers, query: str) -> tuple[str | None, list[str]]:
    """M5: (the key for the alias: the first key header present, Bearer stripped; every key header value and query
    key/api_key value to scrub)."""
    alias_key, scrub = None, []
    for name in KEY_HEADERS:
        v = headers.get(name)
        if not v:
            continue
        v = v.strip()
        if name == "authorization" and v.lower().startswith("bearer "):
            v = v[7:].strip()
        scrub.append(v)
        if alias_key is None:
            alias_key = v
    try:
        for k, v in parse_qsl(query, keep_blank_values=False):
            if k.lower() in QUERY_KEYS and v:
                scrub.append(v)
    except ValueError:
        pass
    return alias_key, scrub


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, addr, handler, proxy):
        self.proxy = proxy
        self.open = 0
        self.busy = 0                                  # 0.1.1: busy replies in flight (each on its own thread)
        self.open_lock = threading.Lock()
        super().__init__(addr, handler)

    def process_request(self, request, client_address):
        with self.open_lock:
            busy = self.open >= MAX_CONNECTIONS
            if not busy:
                self.open += 1
        if busy:                                       # M3: a cap on open client connections
            arrived = _now()                           # 0.1.7 (backlog 188): the row's time is the arrival, as 0.1.6's
            # 0.1.1 (backlog 177): the 503 is written on its own thread (at most BUSY_MAX at once), so a client that
            # connects and sends nothing never holds up the accept loop; past BUSY_MAX the socket is closed at once
            with self.open_lock:
                spare = self.busy < BUSY_MAX
                if spare:
                    self.busy += 1
            if spare:
                try:
                    threading.Thread(target=self._busy_reply, args=(request, arrived), name="mll-proxy-busy",
                                     daemon=True).start()
                except RuntimeError:                   # no thread, no leaked slot
                    with self.open_lock:
                        self.busy -= 1
                    self.shutdown_request(request)
                    self.proxy.record_refused(self.proxy.session, None, "busy", ts=arrived)
            else:
                self.shutdown_request(request)
                self.proxy.record_refused(self.proxy.session, None, "busy", ts=arrived)
            return
        super().process_request(request, client_address)

    def _busy_reply(self, request, arrived: str | None = None) -> None:
        try:
            request.settimeout(BUSY_DRAIN_TIMEOUT)
            try:
                request.recv(DRAIN_MAX)          # the request head, so closing never resets the reply (≤ 1 s)
            except OSError:
                pass
            body = json.dumps({"error": {"type": "mll_proxy", "code": "busy",
                                         "message": "mll proxy: too many open connections"}}).encode()
            request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Type: application/json\r\n"
                            b"Connection: close\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
        except OSError:
            pass
        finally:
            with self.open_lock:
                self.busy -= 1
            self.shutdown_request(request)
            self.proxy.record_refused(self.proxy.session, None, "busy", ts=arrived)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self.open_lock:
                self.open -= 1


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"        # M6: every reply close-delimited
    timeout = CLIENT_TIMEOUT
    server_version = "mll-proxy"

    def log_message(self, *a):
        pass

    def _proxy(self) -> "Proxy":
        return self.server.proxy

    def _refuse(self, code: str, session: str | None = None) -> None:
        p = self._proxy()
        arrived = getattr(self, "_arrived", None) or _now()   # 0.1.6 (backlog 183): the arrival time
        status = REFUSALS[code]
        cl = (self.headers.get("Content-Length") or "").strip() if self.headers else ""
        expect = self._expects_continue()          # m4: such a client sends no body before a 100: nothing to drain
        if code != "too_large" and not expect and cl.isdigit() and 0 < int(cl) <= DRAIN_MAX:
            try:
                self.rfile.read(int(cl))         # a small body is read first, so closing never resets the reply
            except OSError:
                pass
        body = json.dumps({"error": {"type": "mll_proxy", "code": code,
                                     "message": f"mll proxy refused the request ({code})"}}).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass
        self.close_connection = True
        p.record_refused(session or p.session, self.command, code, ts=arrived)

    def _expects_continue(self) -> bool:
        return bool(self.headers) and (self.headers.get("Expect") or "").strip().lower() == "100-continue" \
            and self.request_version != "HTTP/1.0"

    def _refused_method(self):
        self._arrived = _now()
        self._refuse("method")

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_CONNECT = do_TRACE = _refused_method

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def _handle(self) -> None:
        self._arrived = _now()                      # 0.1.6 (backlog 183)
        p = self._proxy()
        host = self.headers.get("Host")
        if host not in (f"127.0.0.1:{p.port}", f"localhost:{p.port}") or len(self.headers.get_all("Host") or []) != 1:
            return self._refuse("bad_host")
        if not self.path.startswith("/"):
            return self._refuse("absolute_form")
        if self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site", "none") != "none":
            return self._refuse("browser")
        raw_path, _, query = self.path.partition("?")
        if "#" in self.path or not path_ok(raw_path):
            return self._refuse("bad_path")
        target = p.upstream.target(raw_path)
        if target is None:
            return self._refuse("not_under_base")
        session = p.session
        sh = self.headers.get("X-MLL-Session")
        if sh is not None:
            if SESSION_RE.fullmatch(sh):
                session = sh
                p.ensure_session(session)
            else:
                p.store_call(p.store.bad_session_header, p.session)
        body = b""
        if self.command == "POST":
            cl = self.headers.get("Content-Length")
            if cl is None or self.headers.get("Transfer-Encoding") or not cl.strip().isdigit():
                return self._refuse("length_required", session)
            n = int(cl)
            if n > MAX_BODY:
                return self._refuse("too_large", session)
            if self._expects_continue():           # m4: the interim reply, after every check, before the body
                try:
                    self.wfile.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                except OSError:
                    self.close_connection = True
                    return
            body = self.rfile.read(n)
            if len(body) != n:
                self.close_connection = True
                return
        self._forward(session, raw_path, target + (("?" + query) if query else ""), body)

    def _forward(self, session: str, raw_path: str, target: str, body: bytes) -> None:
        p = self._proxy()
        t0 = time.perf_counter()
        alias_key, scrub_keys = keys_of(self.headers, self.path.partition("?")[2])
        row = {"session": session, "method": self.command, "path": raw_path, "stream": 0,
               "ts": getattr(self, "_arrived", None) or _now()}   # 0.1.5 (backlog 180) / 0.1.6: the arrival time
        status, outcome, error, first = None, "ok", None, None
        tee, tee_over, ctype, cenc = bytearray(), False, None, None
        try:
            conn, resp = self._request(p, target, body)
        except (OSError, ValueError, http.client.HTTPException) as exc:   # ValueError: a header http.client refuses
            self._error(502, "upstream_unreachable", "mll proxy: the upstream could not be reached")
            p.finish(row, status=None, outcome="transport_error", error=type(exc).__name__, t0=t0, first=None,
                     body=body, reply=b"", ctype=None, cenc=None, over=False, alias_key=alias_key, keys=scrub_keys,
                     reason="upstream_unreachable")
            return
        status = resp.status
        first = time.perf_counter()
        if 300 <= status < 400:                        # never followed: the key never chases a Location
            conn.close()
            self._error(502, "upstream_redirect", "mll proxy: upstream redirect not followed")
            p.finish(row, status=502, outcome="redirect_refused", error="upstream redirect not followed", t0=t0,
                     first=first, body=body, reply=b"", ctype=None, cenc=None, over=False, alias_key=alias_key,
                     keys=scrub_keys, reason="upstream_redirect")
            return
        reusable = False
        ctype = resp.getheader("Content-Type")
        cenc = resp.getheader("Content-Encoding")
        stream = "text/event-stream" in (ctype or "").lower()
        row["stream"] = int(stream)
        try:
            self.send_response_only(status, resp.reason)
            conn_named = {t.strip().lower() for t in (resp.getheader("Connection") or "").split(",")}
            for k, v in resp.getheaders():
                lk = k.lower()
                if lk in DROP_RESPONSE or lk in conn_named:
                    continue
                self.send_header(k, v)
            cl = resp.getheader("Content-Length")
            if cl is not None and not resp.chunked and cl.strip().isdigit():
                self.send_header("Content-Length", cl.strip())
            self.send_header("Connection", "close")
            self.end_headers()
            while True:
                try:
                    chunk = resp.read1(CHUNK)
                except (OSError, http.client.HTTPException) as exc:
                    outcome, error = "transport_error", type(exc).__name__
                    break
                if not chunk:
                    reusable = not resp.will_close     # read to its end without error (m3)
                    break
                self.wfile.write(chunk)
                if not tee_over and len(tee) + len(chunk) <= parse.MAX_REPLY:
                    tee += chunk
                else:
                    tee_over = True
        except OSError:                                # the client went away: stop paying for the reply
            outcome, error = "client_closed", "client closed the connection"
        finally:
            if reusable and outcome == "ok":
                p.give_back(conn)
            else:
                conn.close()
        self.close_connection = True
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)   # the agent has its reply; measuring happens after
        except OSError:
            pass
        if outcome == "ok" and status >= 400:
            outcome = "http_error"
        p.finish(row, status=status, outcome=outcome, error=error, t0=t0, first=first, body=body, reply=bytes(tee),
                 ctype=ctype, cenc=cenc, over=tee_over, alias_key=alias_key, keys=scrub_keys, reason=None)

    def _request(self, p: "Proxy", target: str, body: bytes):
        """Send the request upstream on a pooled or new connection; (conn, response headers read). Sent once, never
        again (M7): a pooled connection the upstream closed while idle is dropped by `Proxy.take` before use, and any
        failure after that is the caller's 502 (`transport_error`); the client's own retry policy decides."""
        up = p.upstream
        hp = f"[{up.host}]" if ":" in up.host else up.host
        default = (up.scheme == "https" and up.port == 443) or (up.scheme == "http" and up.port == 80)
        conn_named = {t.strip().lower() for t in (self.headers.get("Connection") or "").split(",")}
        conn = p.take()
        try:
            conn.putrequest(self.command, target, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", hp if default else f"{hp}:{up.port}")
            for k, v in self.headers.items():
                lk = k.lower()
                if lk in DROP_REQUEST or lk in conn_named:
                    continue
                conn.putheader(k, v)
            if self.command == "POST":
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body if body else None)
            conn.sock.settimeout(READ_TIMEOUT)
            return conn, conn.getresponse()
        except BaseException:
            conn.close()
            raise

    def _error(self, status: int, code: str, message: str) -> None:
        body = json.dumps({"error": {"type": "mll_proxy", "code": code, "message": message}}).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass
        self.close_connection = True


class Proxy:
    """One listener: `start()` binds 127.0.0.1:<port> and serves on a daemon thread; `stop()` shuts it down."""

    def __init__(self, upstream: Upstream, store, session: str, port: int = 0):
        self.upstream, self.store, self.session = upstream, store, session
        self.parse_failures = 0
        self._aliases: dict[str, str] = {}
        self.pool: list = []                   # m3: idle upstream connections, LIFO, at most POOL_MAX
        self.pool_lock = threading.Lock()
        self.sessions = {session}              # 0.1.1 (backlog 177): every session this run wrote, ended at stop
        self.sessions_lock = threading.Lock()
        self.ended = False                     # 0.1.3 (backlog 179): set by end_sessions; a later header session ends at once
        self.done = 0                          # requests fully recorded (store + passive record); tests wait on it
        self.done_cond = threading.Condition()
        self.on_event = None                   # 0.1.4: `--events` (EventWriter.write), else None
        try:
            self.server = Server(("127.0.0.1", port), Handler, self)
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                raise UpstreamError(f"port {port} on 127.0.0.1 is in use") from None
            raise UpstreamError(f"cannot listen on 127.0.0.1:{port}: {exc.strerror or exc}") from None
        self.port = self.server.server_address[1]
        self.thread: threading.Thread | None = None
        store.session(session, upstream.shown, upstream.style, upstream.host_class)

    def take(self):
        """The most recently returned idle connection that is still usable, else a new one. M7: an idle connection
        whose socket is readable (the upstream closed it, or sent stray bytes) is closed, never used (as urllib3 checks
        before reuse); nothing is ever sent twice."""
        while True:
            with self.pool_lock:
                conn = self.pool.pop() if self.pool else None
            if conn is None:
                break
            try:
                readable = conn.sock is None or bool(select.select([conn.sock], [], [], 0)[0])
            except (OSError, ValueError):
                readable = True
            if not readable:
                return conn
            conn.close()
        up = self.upstream
        if up.scheme == "https":
            return http.client.HTTPSConnection(up.host, up.port, timeout=CONNECT_TIMEOUT,
                                               context=ssl.create_default_context())
        return http.client.HTTPConnection(up.host, up.port, timeout=CONNECT_TIMEOUT)

    def give_back(self, conn) -> None:
        with self.pool_lock:
            if len(self.pool) < POOL_MAX and conn.sock is not None:
                self.pool.append(conn)
                return
        conn.close()

    def start(self) -> "Proxy":
        self.thread = threading.Thread(target=self.server.serve_forever, name="mll-proxy", daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        with self.pool_lock:
            idle, self.pool = self.pool, []
        for c in idle:
            c.close()

    def _done(self, session: str | None = None) -> None:
        with self.done_cond:
            self.done += 1
            n = self.done
            self.done_cond.notify_all()
        if self.on_event is not None:          # 0.1.4 (mll-gui 0.20.0): one event line per recorded request
            self.on_event(n, session)

    def wait_done(self, n: int, timeout: float = 10.0) -> bool:
        """Block until `n` requests were recorded (a condition wait, no polling)."""
        with self.done_cond:
            return self.done_cond.wait_for(lambda: self.done >= n, timeout)

    def alias(self, key: str) -> str:
        a = self._aliases.get(key)
        if a is None:
            a = self._aliases[key] = key_alias(key)
        return a

    def ensure_session(self, sid: str) -> None:
        """A session named by `X-MLL-Session`: written (or reopened) once per run and ended with the run. 0.1.3 (backlog
        179): the write happens under `sessions_lock`, so `end_sessions` never runs between the set and the write; a
        session first seen after the run ended (a handler past the header check at Ctrl-C) is ended at once. Handler
        threads are never joined: a long stream must not hold up Ctrl-C."""
        if sid in self.sessions:                   # a known session never waits on another's write
            return
        with self.sessions_lock:
            if sid in self.sessions:
                return
            self.sessions.add(sid)
            self.store_call(self.store.session, sid, self.upstream.shown, self.upstream.style, self.upstream.host_class)
            if self.ended:
                self.store_call(self.store.end, sid)

    def end_sessions(self) -> None:
        """0.1.1 (backlog 177): the run's own session and every header-named one it served get this run's end time."""
        with self.sessions_lock:
            self.ended = True
            for sid in sorted(self.sessions):
                self.store_call(self.store.end, sid)

    def store_call(self, fn, *a):
        try:
            return fn(*a)
        except Exception as exc:  # noqa: BLE001 — the store never breaks the forward
            _warn_once(f"mll proxy: the store could not be written ({type(exc).__name__})")
            return None

    def record_refused(self, session: str, method: str | None, code: str, ts: str | None = None) -> None:
        self.store_call(self.store.request, {"session": session, "method": (method or "")[:16] or None,
                                             **({"ts": ts} if ts else {}),
                                             "outcome": "busy" if code == "busy" else "refused", "reason": code})
        self._done(session)

    def finish(self, row: dict, **kw) -> None:
        """After the client's side is shut: parse the tee, write the store, deliver the passive record. Never raises."""
        try:
            self._finish(row, **kw)
        except Exception as exc:  # noqa: BLE001
            _warn_once(f"mll proxy: a request could not be recorded ({type(exc).__name__})")
        finally:
            self._done(row.get("session"))

    def _finish(self, row: dict, *, status, outcome, error, t0, first, body, reply, ctype, cenc, over, alias_key, keys,
                reason) -> None:
        end = time.perf_counter()
        style = self.upstream.style
        notes: list[str] = []
        try:
            req = parse.parse_request(style, body) if row["method"] == "POST" else parse.parse_request(style, b"")
            notes += req["notes"]
            rep = parse._empty()
            if reply and outcome in ("ok", "http_error"):
                if over:
                    notes.append("too_large")
                else:
                    data, note = parse.decode(reply, cenc)
                    if note:
                        notes.append(note)
                    else:
                        rep = parse.parse_reply(style, ctype, data, keys)
                        notes += rep["notes"]
        except Exception:  # noqa: BLE001
            self.parse_failures += 1
            req, rep = parse.parse_request(style, b""), parse._empty()
            notes.append("parse_error")
        model = parse.clean(req["model"], keys, parse.MODEL_CUT)
        u = rep["usage"]
        row.update({"ms": round((end - t0) * 1000, 3),
                    "first_byte_ms": None if first is None else round((first - t0) * 1000, 3),
                    "status": status, "outcome": outcome, "reason": reason,
                    "path": endpoint.escape_control(scrub(row["path"], keys))[:120],
                    "include_usage": int(bool(req["include_usage"])), "model": model,
                    "reply_model": rep["model"], "reply_provider": rep["provider"], **u,
                    "usage_reported": int(bool(rep["usage_reported"])),
                    "chain": self.store.mac(req["chain_material"])[:12] if req["chain_material"] else None,
                    "tool_calls": len(rep["tool_calls"]), "notes": ",".join(sorted(set(notes))) or None})
        self.store_call(self.store.request, row, rep["tool_calls"])
        if alias_key:
            self.store_call(self.store.key_alias, row["session"], self.alias(alias_key))
        try:
            passive_record("proxy", provider=style, model=model, key=alias_key, host_class=self.upstream.host_class,
                                      method=row["method"], path=row["path"], status=status,
                                      usage=u if rep["usage_reported"] else None, error=error)
        except Exception:  # noqa: BLE001 — a ledger never breaks the proxy
            pass


_WARNED: set[str] = set()


def _warn_once(text: str) -> None:
    if text not in _WARNED:
        _WARNED.add(text)
        try:
            sys.stderr.write(text + "\n")
        except (OSError, ValueError):
            pass


class Stopper:
    """Wakes the main thread (copied from mll-gui's server.Stopper): a self-pipe SIGINT writes to through
    `signal.set_wakeup_fd`, while the Python-level handler only sets a flag (DEVELOPMENT)."""

    def __init__(self):
        self.r, self.w = os.pipe()
        os.set_blocking(self.w, False)
        self.flag = False
        self.closed = False
        self.lock = threading.Lock()          # 0.1.4: never a write to a closed (reused) fd

    def request(self) -> None:
        self.flag = True
        with self.lock:
            if self.closed:
                return
            try:
                os.write(self.w, b"x")
            except BlockingIOError:
                pass

    def wait(self) -> None:
        while not self.flag:
            os.read(self.r, 1)              # blocks until a signal or request() writes a byte

    def close(self) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
        for fd in (self.r, self.w):
            try:
                os.close(fd)
            except OSError:
                pass


class EventWriter:
    """0.1.4 (mll-gui 0.20.0, review M2/M3): `mll proxy: event <n> session <sid>` per recorded request, for the
    GUI's live view. One lock, each line flushed at once; it never raises: a closed or broken stdout (the GUI went away)
    asks the run to stop, once, and nothing more is written. The line carries a count and a checked session name only."""

    def __init__(self, stream, stopper: "Stopper"):
        self.stream, self.stopper = stream, stopper
        self.lock = threading.Lock()
        self.failed = False

    def write(self, n: int, session: str | None) -> None:
        with self.lock:
            if self.failed:
                return
            try:
                self.stream.write(f"mll proxy: event {n} session {session or '-'}\n")
                self.stream.flush()
            except (OSError, ValueError):
                self.failed = True
                try:
                    self.stopper.request()
                except OSError:
                    pass


def watch_stdin_eof(stream, stopper: "Stopper") -> threading.Thread:
    """0.1.4 (review B1): `--stop-on-stdin-eof`: the GUI holds this pipe open; at EOF (the GUI exited, however it
    ended) the run stops the normal way (sessions ended, exit 130). Blocking reads, no polling."""
    def reader():
        # mll-gui 0.20.0 build: read the raw descriptor, never the buffered `sys.stdin.buffer`: a daemon thread blocked in
        # a BufferedReader holds its lock, and interpreter shutdown after Ctrl-C/SIGINT then aborts ("could not acquire
        # lock for <stdin> at interpreter shutdown", SIGABRT instead of exit 130)
        try:
            fd = stream.fileno()
            while os.read(fd, 4096):
                pass
        except (OSError, ValueError, AttributeError):
            pass
        try:
            stopper.request()
        except OSError:
            pass
    t = threading.Thread(target=reader, name="mll-proxy-stdin", daemon=True)
    t.start()
    return t


def run(upstream: Upstream, store, session: str, port: int, *, out, err, stopper: Stopper | None = None,
        events=None, stdin=None) -> int:
    """`mll proxy run`: serve until Ctrl-C; the session's end time is written by this thread after the loop; 130.
    0.1.4: `events` = a text stream for event lines (`--events`); `stdin` = a binary stream whose EOF stops the run
    (`--stop-on-stdin-eof`)."""
    proxy = Proxy(upstream, store, session, port)
    stopper = stopper or Stopper()
    if events is not None:
        proxy.on_event = EventWriter(events, stopper).write
    if stdin is not None:
        watch_stdin_eof(stdin, stopper)
    main = threading.current_thread() is threading.main_thread()
    old_handler = old_fd = None
    if main:
        def on_sigint(signum, frame):
            stopper.flag = True            # flag only; the wakeup fd wakes the main thread
        old_handler = signal.signal(signal.SIGINT, on_sigint)
        old_fd = signal.set_wakeup_fd(stopper.w)
    try:
        proxy.start()
        out(f"mll proxy: {upstream.local_base(proxy.port)} -> {upstream.shown} (session {session}; Ctrl-C stops it)")
        err("warning: " + O3_WARNING.format(port=proxy.port, upstream=upstream.shown))
        stopper.wait()
    finally:
        proxy.stop()
        proxy.end_sessions()
        if main:
            signal.set_wakeup_fd(old_fd if old_fd is not None else -1)
            signal.signal(signal.SIGINT, old_handler if old_handler is not None else signal.SIG_DFL)
        stopper.close()
    return 130
