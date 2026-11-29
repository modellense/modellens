# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The HTTP side. 127.0.0.1 only, no host option. Every request: Host exactly
`127.0.0.1:<port>` or `localhost:<port>`. Every POST: an Origin equal to that origin (no Referer fallback), media type
exactly application/json, a body of at most 64 KiB (0.14.0: 6 MiB on /api/chat/attach only). Runs only by POST. Security headers on every response; JSON with
<, >, & as \\u escapes and control characters visible; error pages built with html.escape; nothing logged."""
from __future__ import annotations

import errno
import html
import json
import os
import re
import signal
import socketserver
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import modellens.plugin_api as plugin_api
from modellens.plugin_api import command_tree, endpoint, scrub

from . import O3_WARNING, __version__, introspect
from .flows import Flows, Refusal
from .jobs import Runner, clean_text
from . import modaccess
from .analysis import NO_MODEL, Analysis, AnalysisError
from .chatflows import ChatFlows
from .modflows import ModFlows
from .reads import ID_RE, NotInCatalogue, Reads, Workbench, clean_location

known_values = getattr(plugin_api, "known_values", None)          # core 0.30.1 (review M3: the floor is 0.30.1)
escape_control = endpoint.escape_control

STATIC = Path(__file__).resolve().parent / "static"
# 0.2.0: an explicit allow-list of the static files (flat folder, no directory serving)
SCRIPTS = ("core.js", "router.js", "keys.js", "catalogue.js", "drawer.js", "tab_overview.js", "tab_evidence.js",
           "tab_history.js", "tab_weights.js", "tab_evals.js", "tab_modify.js", "tab_chat.js",
           "compare.js", "advanced.js", "free.js", "special.js", "specialcat.js", "watchlist.js", "monogram.js", "history.js", "shell.js",
           "newanalysis.js", "palette.js", "contextmenu.js", "map.js", "workspace.js")
# 0.4.0: free.js; 0.6.0: palette.js; 0.7.0: monogram..newanalysis; 0.8.0: tab_chat; 0.10.0: special.js, watchlist.js
# 0.2.3: loaded in <head> without defer, before the stylesheet (sets the theme before the body is parsed); 0.9.0: splash.js
# decides there whether this tab shows the start-up splash
HEAD_SCRIPTS = ("theme.js", "splash.js")
# 0.9.0 (S6): the four upstream woff2 files, unmodified (the mll-gui 0.9.0 font record); their OFL texts are
# package data under mll_gui/licences/ and are not served
FONTS = ("SpaceGrotesk-Regular.woff2", "SpaceGrotesk-Bold.woff2", "JetBrainsMono-Regular.woff2", "JetBrainsMono-SemiBold.woff2")
# 0.9.0 (S2): under `mll gui --no-splash` these two are served with an empty body (200, same type and headers), so the
# overlay stays hidden by app.css and nothing else changes
SPLASH_FILES = ("/splash.js", "/splash.css")
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
         "/app.css": ("app.css", "text/css; charset=utf-8"),
         "/splash.css": ("splash.css", "text/css; charset=utf-8"),       # 0.9.0: after app.css; shows #splash under html.splash
         "/mll-favicon.svg": ("mll-favicon.svg", "image/svg+xml"),     # 0.2.2: the brand favicon
         **{f"/{name}": (name, "text/javascript; charset=utf-8") for name in (*HEAD_SCRIPTS, *SCRIPTS)},
         **{f"/{name}": (name, "font/woff2") for name in FONTS}}
MAX_BODY = 64 * 1024
# 0.14.0: the one route that takes a larger body (a 4 MiB file as base64 + JSON); decided
# from the path before the body is read
ATTACH_PATH = "/api/chat/attach"
ATTACH_BODY_MAX = 6 * 1024 * 1024
AUDIO_PREFIX = "/api/chat/audio/"
RANGE_RE = re.compile(r"^bytes=(\d{0,18})-(\d{0,18})$", re.I)       # bounded digits, any case
MAX_LIST_VALUE = 200            # 0.2.4: a pick-list value longer than this is dropped
MAX_WAIT = 30
CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
           "X-Frame-Options": "DENY", "Cache-Control": "no-store"}
# F2: GET routes that start a subprocess; one capture per route at a time (a second one gets 429)
CAPTURE_GETS = ("/api/start", "/api/reads/endpoints", "/api/reads/packs")
SAME_SITE = ("same-origin", "none")
WB_MODEL = re.compile(r"^/api/model/([^/]*)(?:/(evidence|history|evals|jobs|gates|modifiers))?$")
WB_ANALYSIS = re.compile(r"^/api/model/([^/]*)/analysis/([a-z-]{1,40})$")
NO_MODEL_ANALYSIS = re.compile(r"^/api/analysis/([a-z-]{1,40})$")     # 0.4.0 (M9): free-list
WB_OTHER = re.compile(r"^/api/(evals|modjobs)/([^/]*)$")
POST_ROUTES = {"/api/run": "run", "/api/plan": "plan", "/api/confirm": "confirm", "/api/keyless": "keyless",
               "/api/remove/dry-run": "remove_dry_run", "/api/remove/confirm": "remove_confirm",
              "/api/shell/parse": "shell_parse"}      # 0.7.0: parsing only, never a subprocess
# 0.8.0: the Chat tab; the session id travels only in these POST bodies and the confirm reply
CHAT_ROUTES = {"/api/chat/plan": "plan", "/api/chat/confirm": "confirm", "/api/chat/send": "send",
               "/api/chat/stop": "stop", ATTACH_PATH: "attach", "/api/chat/detach": "detach"}    # 0.14.0: attach, detach
MOD_ROUTES = {"/api/modify/dry-run": "dry_run", "/api/modify/apply": "apply", "/api/edit-search/run": "search_run",
              "/api/edit-search/apply": "search_apply", "/api/directions/dry-run": "directions_dry_run",
              "/api/directions/confirm": "directions_confirm"}


class PortInUse(OSError):
    """The port cannot be bound on 127.0.0.1 (one-line error, exit 1)."""


def for_page(obj, keys=()):
    """Every string relayed to the page: literal keys replaced, control characters made visible (line by line, so
    multi-line output stays readable)."""
    if isinstance(obj, str):
        for k in keys:
            if k and len(k) >= 8:
                obj = obj.replace(k, "***")
        return "\n".join(endpoint.escape_control(part) for part in obj.split("\n"))
    if isinstance(obj, dict):
        return {for_page(str(k), keys): for_page(v, keys) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [for_page(v, keys) for v in obj]
    return obj


def to_json(obj, keys=()) -> bytes:
    text = json.dumps(for_page(obj, keys), ensure_ascii=True)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").encode("ascii")


def versions(tree: list) -> dict:
    """0.5.0 (review M4): the versions the header and the Advanced start page show, in process: the core from
    `plugin_api.core_version`, mll-gui's own, and each plugin from its `command_tree` heading "<name> <version>"
    (no plugin import, no core change; plugins without commands have no heading and are absent)."""
    core = getattr(plugin_api, "core_version", None)
    plugins = {}
    for g in tree:
        name, _, ver = str(g.get("group", "")).rpartition(" ")
        if name and ver and name != "Core" and re.fullmatch(r"[0-9][0-9A-Za-z.+-]*", ver):
            plugins[name] = ver
    return {"core": core() if core else None, "mll-gui": __version__, "plugins": plugins}


class App:
    """State shared by the request threads: the gui command's lens (reads only), the runner, the command tree, the
    flows and their tokens."""

    def __init__(self, lens, *, runner: Runner | None = None, tree: list | None = None, port: int = 0,
                 no_splash: bool = False):
        self.lens = lens
        self.no_splash = bool(no_splash)                # 0.9.0: `mll gui --no-splash` (the two splash files served empty)
        self.lock = threading.Lock()                  # one lock around every catalogue read
        self.reads = Reads(lens, self.lock)
        if runner is None:
            env = dict(os.environ)
            env["MODELLENS_DB"] = os.path.abspath(str(lens.store.path))    # the catalogue `mll gui` was started on
            runner = Runner(env=env, cwd=os.getcwd())
        self.runner = runner
        self.tree = tree if tree is not None else command_tree()
        self.forms = introspect.forms(self.tree)
        self.flows = Flows(self.runner, self.reads, self.tree)
        self.chat = ChatFlows(self.runner, self.reads)             # 0.8.0
        self.port = port
        self.capturing = {p: threading.Lock() for p in CAPTURE_GETS}
        self.wb = Workbench(self.reads, lambda: self.runner.keys)
        self.modflows = ModFlows(self.runner, self.wb, lens, self.tree, self.lock)
        self.analysis = Analysis(self.wb, prefix=self.runner.prefix, env=self.runner.env, cwd=self.runner.cwd,
                                 keys=lambda: self.runner.keys,
                                 modify_loaded=lambda: modaccess.ext_of(self.lens) is not None)

    # ---- 0.2.0 reads
    def gates(self, model_id: str) -> dict:
        if self.wb.updated_at(model_id) is None:
            raise NotInCatalogue("not in this catalogue")
        ra, why = modaccess.accessor(self.lens, self.tree)
        if ra is None:
            return {"available": False, "reason": why, "gates": []}
        try:
            with self.lock:
                gates = ra.gates(model_id)
        except Exception:  # noqa: BLE001 — a broken accessor degrades
            return {"available": False, "reason": "mll-modify's read accessor failed", "gates": []}
        return {"available": True, "reason": None, "model_id": model_id, "gates": gates}

    def modifiers(self, model_id: str) -> dict:
        """The modifiers that apply to a model, with their params_spec, through the accessor (n4); degrades."""
        if self.wb.updated_at(model_id) is None:
            raise NotInCatalogue("not in this catalogue")
        ra, why = modaccess.accessor(self.lens, self.tree)
        if ra is None:
            return {"available": False, "reason": why, "modifiers": []}
        try:
            with self.lock:
                items = ra.modifiers_for(model_id)
        except Exception:  # noqa: BLE001
            return {"available": False, "reason": "mll-modify's read accessor failed", "modifiers": []}
        return {"available": True, "reason": None, "model_id": model_id,
                "modifiers": [m for m in items if not str(m.get("name", "")).startswith("_")]}

    def modify_status(self) -> dict:
        with self.lock:
            return modaccess.status(self.lens, self.tree)

    @property
    def keys(self) -> list:
        return self.runner.keys

    # ---- GET views
    def start(self) -> dict:
        cap = self.runner.capture(["doctor"])
        return {"version": __version__, "doctor": clean_text(cap.out + cap.err, self.keys),
                "key_set": self.flows.key_set, "warning": O3_WARNING.format(port=self.port)}

    def status(self) -> dict:
        """0.7.0: the two slots, in process (no subprocess, no command line): the run slot's job and the
        analysis slot's run."""
        job = self.runner.current
        run = None
        if job is not None:
            state = "running" if not job.done else ("stopped" if job.stopped() else
                                                    "ok" if job.returncode == 0 else "failed")
            run = {"id": job.id, "path": list(job.path), "state": state, "started": job.started_at}
        cur = self.analysis.current
        analysis = None
        if cur is not None:
            analysis = {"kind": cur.key[0], "state": "done" if cur.done else "running"}
        return {"run": run, "analysis": analysis}

    def endpoints(self) -> dict:
        eps, err = self.flows._endpoints()
        return {"endpoints": [{"name": e.get("name"), "location": clean_location(e.get("base_url")),
                               "base_url": clean_location(e.get("base_url")), "style": e.get("api_style"),
                               "auth": e.get("auth"), "region": e.get("region"), "origin": e.get("origin")}
                              for e in eps], "error": err}

    def lists(self) -> dict:
        """0.2.4 (review M2): every pick-list in one read, in-process, no subprocess.
        A value that `scrub` (with the key in use) would change is dropped, never masked; non-strings, blanks, control
        characters and values over MAX_LIST_VALUE are dropped too; order kept, duplicates removed."""
        stored = self.reads.list_values()
        kv = known_values() if known_values is not None else {}
        raw = {"providers": stored["providers"], "suites": kv.get("suites", []),
               "families": [*stored["families"], *kv.get("families", [])],
               "route_pref": kv.get("route_pref", []), "formats": kv.get("formats", []),
               "guardrail_levels": ["0", "1", "2"],    # 0.12.0: the refine-only list is gone
               "free_sources": kv.get("free_sources", []), "free_providers": self.reads.free_providers()}
        keys = list(self.keys)
        out = {}
        for name, vals in raw.items():
            seen, kept = set(), []
            for v in vals if isinstance(vals, (list, tuple)) else []:
                if not isinstance(v, str) or not v.strip() or len(v) > MAX_LIST_VALUE or v in seen:
                    continue
                if scrub(v, keys) != v or escape_control(v) != v or any(k and k in v for k in keys):
                    continue
                seen.add(v)
                kept.append(v)
            out[name] = kept
        return out

    def packs(self) -> dict:
        if introspect.find(self.tree, ["pack", "list"]) is None:
            return {"packs": [], "error": "no pack plugin is loaded"}
        cap = self.runner.capture(["pack", "list", "--json"])
        try:
            rows = json.loads(cap.out) if cap.code == 0 else None
        except ValueError:
            rows = None
        if not isinstance(rows, list):
            return {"packs": [], "error": clean_text(cap.err, self.keys) or f"exit {cap.code}"}
        return {"packs": [str(r.get("id")) for r in rows if isinstance(r, dict) and r.get("id") and not
                          str(r.get("id")).startswith("(")], "error": None}


class Handler(BaseHTTPRequestHandler):
    server_version = "mll-gui"
    sys_version = ""
    protocol_version = "HTTP/1.0"

    @property
    def app(self) -> App:
        return self.server.app

    def log_message(self, format, *args):      # nothing received is logged
        return

    # ---- responses
    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(status)
        for k, v in {**HEADERS, **(extra or {})}.items():
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj, extra: dict | None = None) -> None:
        self._send(status, to_json(obj, self.app.keys), "application/json", extra)

    def send_error(self, code, message=None, explain=None):
        """http.server's own errors (bad request line, …) with the same headers and an escaped page."""
        self.close_connection = True
        text = html.escape(str(message or self.responses.get(code, ("error",))[0]))
        page = f"<!doctype html><title>{code}</title><p>{code}: {text}</p>".encode()
        try:
            self._send(code, page, "text/html; charset=utf-8")
        except OSError:
            pass

    def _error(self, status: int, message: str, extra: dict | None = None) -> None:
        if urlsplit(self.path).path.startswith("/api/"):
            self._json(status, {"error": message}, extra)
        else:
            page = f"<!doctype html><title>{status}</title><p>{html.escape(message)}</p>".encode()
            self._send(status, page, "text/html; charset=utf-8", extra)

    # ---- checks
    def _host_ok(self) -> str | None:
        host = self.headers.get("Host")
        allowed = (f"127.0.0.1:{self.app.port}", f"localhost:{self.app.port}")
        return host if host in allowed else None

    def _guard(self) -> str | None:
        host = self._host_ok()
        if host is None:
            self._error(403, "forbidden: Host must be 127.0.0.1:<port> or localhost:<port>")
        return host

    def _same_site(self, host: str) -> bool:
        """F2: an /api/ GET from another site is refused: a foreign (or opaque) Origin, or a Sec-Fetch-Site other
        than same-origin/none. A same-origin fetch sends neither or matching values."""
        origin = self.headers.get("Origin")
        if origin is not None and origin != f"http://{host}":
            return False
        site = self.headers.get("Sec-Fetch-Site")
        return site is None or site.strip().lower() in SAME_SITE

    def _internal_error(self) -> None:
        """F11: an unexpected exception: 500 with a generic message; nothing printed (no traceback)."""
        self.close_connection = True
        try:
            self._json(500, {"error": "internal error"})
        except Exception:  # noqa: BLE001 — the client may be gone; still print nothing
            pass

    # ---- methods
    def do_GET(self):
        try:
            self._get()
        except Exception:  # noqa: BLE001
            self._internal_error()

    def do_POST(self):
        try:
            self._post()
        except Exception:  # noqa: BLE001
            self._internal_error()

    def _capture_get(self, path: str, view):
        lock = self.app.capturing[path]
        if not lock.acquire(blocking=False):
            raise Refusal(429, "already running for this page: wait for it")
        try:
            return self._json(200, view())
        finally:
            lock.release()

    def _get(self):
        host = self._guard()
        if host is None:
            return
        u = urlsplit(self.path)
        path = u.path
        if path in POST_ROUTES or path in MOD_ROUTES or path in CHAT_ROUTES or path == "/api/analysis" or \
                (path.startswith("/api/jobs/") and path.endswith("/stop")):
            return self._error(405, "runs only by POST", {"Allow": "POST"})
        if path in FILES:
            name, ctype = FILES[path]
            if self.app.no_splash and path in SPLASH_FILES:
                return self._send(200, b"", ctype)
            return self._send(200, (STATIC / name).read_bytes(), ctype)
        if path.startswith("/api/") and not self._same_site(host):
            return self._error(403, "forbidden: cross-site request")
        if path.startswith(AUDIO_PREFIX):                  # 0.14.0
            return self._audio(path[len(AUDIO_PREFIX):])
        try:
            if path == "/api/start":
                return self._capture_get(path, self.app.start)
            if path == "/api/tree":
                return self._json(200, {"groups": self.app.forms, "versions": versions(self.app.tree)})
            if path == "/api/reads/models":
                return self._json(200, {"models": self.app.reads.models()})
            if path == "/api/reads/endpoints":
                return self._capture_get(path, self.app.endpoints)
            if path == "/api/reads/packs":
                return self._capture_get(path, self.app.packs)
            if path == "/api/reads/lists":
                return self._json(200, self.app.lists())
            if path == "/api/status":
                return self._json(200, self.app.status())
            if path.startswith("/api/keyless/"):
                return self._json(200, self.app.flows.keyless_status(path[len("/api/keyless/"):]))
            if path.startswith("/api/jobs/"):
                return self._job(path[len("/api/jobs/"):], parse_qs(u.query))
            hit = self._workbench_get(path, parse_qs(u.query))
            if hit is not None:
                return self._json(200, hit)
        except Refusal as r:
            return self._json(r.status, r.payload())
        except NotInCatalogue as exc:
            return self._json(404, {"error": str(exc)})
        except AnalysisError as exc:
            return self._json(exc.status, {"error": exc.error, **exc.extra})
        return self._error(404, f"not found: {path}")

    def _audio(self, token: str):
        """An audio reply of the open chat session by its token: 200 whole, or 206 for one range (review M2: Safari's
        player asks for ranges); several ranges or an unsatisfiable one = 416. A header in another unit is ignored."""
        a = self.app.chat.audio_file(token)
        if a is None:
            return self._error(404, "no such audio (unknown token or the session ended)")
        try:
            with open(a["path"], "rb") as f:
                data = f.read(a["bytes"] + 1)
        except OSError:
            return self._error(404, "no such audio (unknown token or the session ended)")
        if len(data) != a["bytes"]:
            return self._error(404, "no such audio (the file changed)")
        n = len(data)
        hs = {"Accept-Ranges": "bytes", "Content-Disposition": f'inline; filename="{a["name"]}"'}
        rng = self.headers.get("Range")
        if rng is None or not rng.strip().lower().startswith("bytes="):
            return self._send(200, data, "audio/wav", hs)
        m = RANGE_RE.match(rng.strip())
        lo = hi = None
        if m and (m[1] or m[2]):
            if m[1]:
                lo = int(m[1])
                hi = min(int(m[2]), n - 1) if m[2] else n - 1
            elif int(m[2]) > 0:
                lo, hi = max(0, n - int(m[2])), n - 1
        if lo is None or lo >= n or hi < lo:
            return self._send(416, b"", "audio/wav", {**hs, "Content-Range": f"bytes */{n}"})
        return self._send(206, data[lo:hi + 1], "audio/wav", {**hs, "Content-Range": f"bytes {lo}-{hi}/{n}"})

    @staticmethod
    def _one(q: dict, name: str):
        vals = q.get(name)
        return vals[-1] if vals else None

    def _id(self, value: str, what: str = "model_id") -> str:
        if not ID_RE.match(value or ""):
            raise Refusal(400, f"{what} must be 12 lowercase hex characters")
        return value

    def _workbench_get(self, path: str, q: dict):
        """0.2.0 read routes; None when the path is not one of them."""
        app, one = self.app, self._one
        try:
            if path == "/api/catalogue":
                return app.wb.catalogue()
            if path == "/api/modify/status":
                return app.modify_status()
            if path == "/api/resolve":
                return app.wb.resolve_count(one(q, "prefix") or "")
            m = NO_MODEL_ANALYSIS.match(path)
            if m:
                return app.analysis.get(m[1], None, None, q) if m[1] in NO_MODEL else None
            m = WB_ANALYSIS.match(path)
            if m:
                mid = self._id(m[1])
                other = one(q, "other_model_id")
                if other is not None:
                    self._id(other, "other_model_id")
                return app.analysis.get(m[2], mid, other, q)
            m = WB_MODEL.match(path)
            if m:
                mid, sub = self._id(m[1]), m[2]
                if sub is None:
                    return app.wb.model(mid)
                if sub == "evidence":
                    return app.wb.evidence(mid, one(q, "offset"), one(q, "limit"))
                if sub == "history":
                    return app.wb.history(mid, one(q, "a"), one(q, "b"))
                if sub == "evals":
                    return app.wb.evals(mid)
                if sub == "jobs":
                    return app.wb.jobs(mid)
                if sub == "gates":
                    return app.gates(mid)
                if sub == "modifiers":
                    return app.modifiers(mid)
                return None
            m = WB_OTHER.match(path)
            if m:
                oid = self._id(m[2], "eval_id" if m[1] == "evals" else "job_id")
                if m[1] == "evals":
                    return app.wb.eval(oid, one(q, "offset"), one(q, "limit"))
                return app.wb.job(oid, one(q, "offset"), one(q, "limit"))
        except ValueError as exc:
            raise Refusal(400, str(exc)) from None
        return None

    def _job(self, job_id: str, q: dict):
        def num(name, default, hi=None, cast=int):
            vals = q.get(name)
            if not vals:
                return default
            try:
                v = cast(vals[-1])
            except ValueError:
                raise Refusal(400, f"{name} must be a number") from None
            if v < 0 or (hi is not None and v > hi) or v != v:
                raise Refusal(400, f"{name} out of range")
            return v
        since = num("since", 0)
        wait = num("wait", 0, MAX_WAIT, float)
        job = self.app.runner.get(job_id)
        if job is None:
            raise Refusal(404, "unknown job")
        return self._json(200, job.wait(since, wait) if wait > 0 else job.snapshot(since))

    def _post(self):
        host = self._guard()
        if host is None:
            return
        if self.headers.get("Origin") != f"http://{host}":
            return self._error(403, "forbidden: Origin must be this page's origin")
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return self._error(415, "Content-Type must be application/json")
        if self.headers.get("Transfer-Encoding"):
            return self._error(400, "Transfer-Encoding is not supported")
        try:
            n = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return self._error(400, "bad Content-Length")
        if n < 0:
            return self._error(400, "bad Content-Length")
        cap = ATTACH_BODY_MAX if urlsplit(self.path).path == ATTACH_PATH else MAX_BODY
        if n > cap:
            self.close_connection = True
            return self._error(413, f"body larger than {cap} bytes")
        raw = self.rfile.read(n)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):    # R3: nested too deep is unreadable, not a 500
            return self._error(400, "the body must be JSON")
        if not isinstance(body, dict):
            return self._error(400, "the body must be a JSON object")
        path = urlsplit(self.path).path
        try:
            if path == "/api/analysis":
                try:
                    return self._json(200, self.app.analysis.start(body))
                except AnalysisError as exc:
                    return self._json(exc.status, {"error": exc.error, **exc.extra})
            if path in POST_ROUTES:
                return self._json(200, getattr(self.app.flows, POST_ROUTES[path])(body))
            if path in MOD_ROUTES:
                return self._json(200, getattr(self.app.modflows, MOD_ROUTES[path])(body))
            if path in CHAT_ROUTES:
                return self._json(200, getattr(self.app.chat, CHAT_ROUTES[path])(body))
            if path.startswith("/api/jobs/") and path.endswith("/stop"):
                job_id = path[len("/api/jobs/"):-len("/stop")]
                job = self.app.runner.get(job_id)
                if job is None:
                    raise Refusal(404, "unknown job")
                running = not job.done
                if running:
                    threading.Thread(target=self.app.runner.stop, args=(job_id,), daemon=True).start()
                return self._json(200, {"stopping": running})
        except Refusal as r:
            return self._json(r.status, r.payload())
        return self._error(404, f"not found: {path}")

    def _not_allowed(self):
        if self._guard() is None:
            return
        self._error(405, "method not allowed", {"Allow": "GET, POST"})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_HEAD = do_CONNECT = _not_allowed


class Server(ThreadingHTTPServer):
    allow_reuse_address = False         # never share 127.0.0.1:P with a wildcard listener
    daemon_threads = True

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)        # no getfqdn (no name lookup)
        self.server_name, self.server_port = self.server_address[:2]


def make_server(app: App, port: int) -> Server:
    try:
        srv = Server(("127.0.0.1", port), Handler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise PortInUse(f"port {port} on 127.0.0.1 is in use") from None
        raise PortInUse(f"cannot listen on 127.0.0.1:{port}: {exc.strerror or exc}") from None
    srv.app = app
    app.port = srv.server_address[1]
    return srv


class Stopper:
    """Wakes the main thread: a self-pipe that SIGINT writes to through `signal.set_wakeup_fd`, while the Python-level
    handler only sets a flag (DEVELOPMENT: no store access, no lock, no buffered output in the handler)."""

    def __init__(self):
        self.r, self.w = os.pipe()
        os.set_blocking(self.w, False)
        self.flag = False

    def request(self) -> None:
        self.flag = True
        try:
            os.write(self.w, b"x")
        except BlockingIOError:
            pass

    def wait(self) -> None:
        while not self.flag:
            os.read(self.r, 1)              # blocks until a signal or request() writes a byte

    def close(self) -> None:
        for fd in (self.r, self.w):
            try:
                os.close(fd)
            except OSError:
                pass


def run(lens, port: int, open_browser: bool, *, out=None, stopper: Stopper | None = None, no_splash: bool = False) -> int:
    """`mll gui`: serve until Ctrl-C, then stop the server and the running job's group; exit 130."""
    import click
    say = out or (lambda line: (click.echo(line), sys.stdout.flush()))
    app = App(lens, no_splash=no_splash)
    srv = make_server(app, port)
    stopper = stopper or Stopper()
    main = threading.current_thread() is threading.main_thread()
    old_handler = old_fd = None
    if main:
        def on_sigint(signum, frame):
            stopper.flag = True            # flag only; the wakeup fd wakes the main thread
        old_handler = signal.signal(signal.SIGINT, on_sigint)
        old_fd = signal.set_wakeup_fd(stopper.w)
    url = f"http://127.0.0.1:{app.port}/"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    try:
        t.start()
        say(f"mll gui: {url} (Ctrl-C stops it)")
        say(O3_WARNING.format(port=app.port))
        if open_browser:
            webbrowser.open(url)
        stopper.wait()
    finally:
        srv.shutdown()
        srv.server_close()
        app.runner.stop_all()
        app.analysis.stop_all()
        app.flows.close()                   # 0.7.0 (review M3): the last owner of any targets file left
        app.chat.close()                    # 0.8.0: the open chat session and its file
        if main:
            signal.set_wakeup_fd(old_fd if old_fd is not None else -1)
            signal.signal(signal.SIGINT, old_handler if old_handler is not None else signal.SIG_DFL)
        stopper.close()
    return 130
