# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Shared helpers of the v0.53.0 tests (plan): a fake fleet whose models drift on demand, the
CLI runner, a fake clock and waiter for the `--every` loop, a loopback HTTPS webhook stub with a self-signed
certificate (the 0.52.0 pattern) and a `notify.yaml` writer. Fake transports only, no network beyond loopback."""
from __future__ import annotations

import http.server
import json
import os
import ssl
import threading
import time
from pathlib import Path

from click.testing import CliRunner

from modellens import cli
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

URL = "http://127.0.0.1:1/v1"
URL2 = "http://127.0.0.2:1/v1"
M = "gpt-4o-2024-08-06"


class Fleet(FakeAPI):
    """One fake OpenAI-style API for several model ids (any host). After `drifted = True`: `*-minor` changes its
    system_fingerprint, `*-major` its served id, `*-gone` is no longer served, `*-fail` answers 500 with a provider
    error text."""

    ERROR_TEXT = "PLANTED-PROVIDER-ERROR upstream exploded"

    def __init__(self, models=(M,)):
        super().__init__(served=M)
        self.models, self.drifted = list(models), False
        self.served_suffix = ""

    def __call__(self, method, url, headers, body):
        if url.endswith("/models"):
            self.log.append((method, url, body))
            listed = [m for m in self.models if not (self.drifted and m.endswith("-gone"))]
            return 200, {}, {"data": [{"id": m} for m in listed]}
        asked = (body or {}).get("model") or M
        if self.drifted and asked.endswith("-gone"):
            self.log.append((method, url, body))
            return 404, {}, {"error": {"code": "model_not_found", "message": f"The model {asked} does not exist"}}
        if self.drifted and asked.endswith("-fail"):
            self.log.append((method, url, body))
            return 500, {}, {"error": {"message": self.ERROR_TEXT}}
        self.served = asked
        status, hdrs, doc = super().__call__(method, url, headers, body)
        if self.drifted and status == 200 and asked.endswith("-minor"):
            doc["system_fingerprint"] = "fp_new456"
        if self.drifted and status == 200 and asked.endswith("-major"):
            doc["model"] = asked + "-2" + self.served_suffix
        return status, hdrs, doc


def lens(tmp_path) -> ModelLens:
    return ModelLens(tmp_path / "db.sqlite", tmp_path / "out")


def fleet(tmp_path, monkeypatch, models, url=URL):
    api = Fleet(models=models)
    lz = lens(tmp_path)
    pids = {}
    for m in models:
        p, _ = lz.probe(url, m, transport=api, guardrails=False)
        pids[m] = p.id
    lz.close()
    api.drifted = True
    api.log.clear()
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    return api, pids


SWEEP = ["drift", "--all", "--host-interval", "0", "--parallel", "1"]


def run(db, args, **kw):
    return CliRunner().invoke(cli.main, ["--db", str(db), *args], **kw)


def alert_rows(db) -> list[dict]:
    import sqlite3
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute("SELECT * FROM alerts ORDER BY id")]
    finally:
        c.close()


class FakeTime:
    """A wall clock the test moves; `waiter(seconds)` advances it (no real sleep) and calls `on_wait`."""

    def __init__(self, start: float = 1_800_000_000.0):
        self.now, self.waits, self.on_wait = start, [], None

    def clock(self) -> float:
        return self.now

    def waiter(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds
        if self.on_wait:
            self.on_wait(self)


def patch_loop(monkeypatch, ft: FakeTime, stop_after_waits: int | None = None, on_wait=None):
    """The CLI's `--every` loop on a fake clock: `every.make_clock()` returns the fake clock, `every.make_waiter()` a
    waiter that advances it; after `stop_after_waits` waits (or when `on_wait` returns True) the flag-only state gets
    SIGINT, as the handler would set it."""
    import signal

    from modellens import every
    holder = {}

    def make_waiter(wake_r, state):
        holder["state"] = state

        def w(seconds):
            ft.waiter(seconds)
            stop = on_wait(ft, state) if on_wait else False
            if stop or (stop_after_waits is not None and len(ft.waits) >= stop_after_waits):
                state["signal"] = signal.SIGINT
        return w
    monkeypatch.setattr(every, "make_clock", lambda: ft.clock)
    monkeypatch.setattr(every, "make_waiter", make_waiter)
    return holder


# ---------------------------------------------------------------- notify.yaml and the HTTPS stub

def home() -> Path:
    return Path(os.environ["MODELLENS_HOME"])


def write_notify(doc_text: str, mode: int = 0o600) -> Path:
    p = home() / "notify.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        p.unlink()
    p.write_text(doc_text)
    os.chmod(p, mode)
    return p


class Hook:
    """A loopback HTTPS server (self-signed P-256 certificate, the 0.52.0 pattern) recording each request:
    `status` decides the reply (3xx carries a Location), `delay` makes it slow."""

    def __init__(self, tmp: Path):
        from test_v0520_tls import make_cert
        self.cert, key, _ = make_cert(tmp / "hookcert")
        self.requests: list[dict] = []
        self.status, self.delay = 200, 0.0
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n)
                outer.requests.append({"path": self.path, "headers": dict(self.headers.items()), "body": body})
                if outer.delay:
                    time.sleep(outer.delay)
                self.send_response(outer.status)
                if 300 <= outer.status < 400:
                    self.send_header("Location", "https://127.0.0.1:1/elsewhere")
                self.send_header("Content-Length", "2")
                self.end_headers()
                try:
                    self.wfile.write(b"ok")
                except OSError:
                    pass

            def do_GET(self):
                outer.requests.append({"path": self.path, "headers": dict(self.headers.items()), "body": b""})
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(self.cert), str(key))
        self.srv.socket = ctx.wrap_socket(self.srv.socket, server_side=True)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def url(self, path="/services/T0AAAA/B0BBBB/SLACKSECRETPATH0123"):
        return f"https://127.0.0.1:{self.port}{path}"

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


def hook_notify(hook: Hook, monkeypatch, *, header: bool = False, extra: str = "") -> Path:
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(hook.cert))
    hdr = "    header: Authorization\n    header_env: OPS_TOKEN\n" if header else ""
    return write_notify(f"version: 1\ntargets:\n  ops:\n    kind: webhook\n    url: {hook.url()}\n{hdr}{extra}")


def doc_of(row: dict) -> dict:
    return json.loads(row["doc"])
