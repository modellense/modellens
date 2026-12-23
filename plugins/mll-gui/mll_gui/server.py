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
import secrets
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

from . import O3_WARNING, __version__, color_ok, introspect, o3_console
from .flows import Flows, Refusal
from .fsbrowse import FsBrowser, FsRefused
from .jobs import Runner, clean_text
from . import modaccess, skinpacks
from .analysis import NO_MODEL, Analysis, AnalysisError
from .chatflows import ChatFlows
from .modflows import ModFlows
from .importflows import ImportFlows
from .promptflows import PromptFlows
from .skintable import SkinTable, TableRefused
from .proxyflows import DELAYS as PROXY_DELAYS, MAX_WAIT as PROXY_MAX_WAIT, ProxyFlows
from .reads import ID_RE, NotInCatalogue, Reads, Workbench, clean_location, endpoint_key, norm_url, saved_endpoint_rows

known_values = getattr(plugin_api, "known_values", None)          # core 0.30.1 (review M3: the floor is 0.30.1)
escape_control = endpoint.escape_control

STATIC = Path(__file__).resolve().parent / "static"
# 0.2.0: an explicit allow-list of the static files (flat folder, no directory serving)
SCRIPTS = ("core.js", "serverwatch.js", "sorttable.js", "router.js", "keys.js", "header.js", "runbutton.js", "catalogue.js", "drawer.js", "widgets.js", "intensity.js", "dupes.js", "tab_overview.js", "tab_evidence.js",
           "tab_history.js", "tab_weights.js", "tab_evals.js", "tab_modify.js", "tab_chat.js",
           "compare.js", "advanced.js", "stepbutton.js", "free.js", "discover.js", "specialcat.js", "hostgroups.js", "watchlist.js", "opaque.js", "monogram.js", "history.js", "shell.js",
           "skins.js", "probe3d.js", "newanalysis.js", "settings.js", "wizard.js", "prompts.js", "proxy.js", "monitor.js", "palette.js", "contextmenu.js", "map.js", "world.js", "endpoints.js", "skinhost.js", "workspace.js")
# 0.55.0: skinhost.js (the app skins: their frame, its bridge and the dock); 0.53.0: settings.js (the Settings panel); 0.52.0: skins.js (how New analysis looks: the registry and the switch), probe3d.js (the 3D probe skin), both before newanalysis.js; sorttable.js (the click-to-sort table headers); 0.48.0: hostgroups.js (the host group filter and labels); 0.38.0: opaque.js (Discover → Unreadable models); 0.34.0: serverwatch.js (the "GUI stopped" screen, right after core.js); 0.30.0: world.js (the generated Natural Earth outlines, before endpoints.js which draws them); 0.29.0: monitor.js (the Monitor view: Proxy, Drift & triage); 0.24.0: discover.js (was special.js: the Discover view); 0.23.0: header.js (the Options menu, the local-only badge); 0.20.0: proxy.js (the Proxy view); 0.19.0: wizard.js (the guided probe), prompts.js (the Prompt sets view); 0.17.0: widgets.js (switches, sliders, folder browser), dupes.js (catalogue duplicates); 0.15.0: endpoints.js (host details); 0.4.0: free.js; 0.6.0: palette.js; 0.7.0: monogram..newanalysis; 0.8.0: tab_chat; 0.10.0: special.js, watchlist.js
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
         "/probe3d.css": ("probe3d.css", "text/css; charset=utf-8"),     # 0.52.0: the 3D probe skin, every rule under .p3*
         "/skinhost.css": ("skinhost.css", "text/css; charset=utf-8"),   # 0.55.0: the frame around an app skin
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
CAPTURE_GETS = ("/api/start", "/api/reads/endpoints", "/api/reads/packs",
                "/api/prompts", "/api/prompts/set")      # 0.19.0: `mll prompts list|show --json`
SAME_SITE = ("same-origin", "none")
WB_MODEL = re.compile(r"^/api/model/([^/]*)(?:/(evidence|history|evals|jobs|gates|modifiers|host))?$")   # 0.15.0: host
WB_ANALYSIS = re.compile(r"^/api/model/([^/]*)/analysis/([a-z-]{1,40})$")
NO_MODEL_ANALYSIS = re.compile(r"^/api/analysis/([a-z-]{1,40})$")     # 0.4.0 (M9): free-list
WB_OTHER = re.compile(r"^/api/(evals|modjobs)/([^/]*)$")
POST_ROUTES = {"/api/run": "run", "/api/plan": "plan", "/api/confirm": "confirm", "/api/keyless": "keyless",
               "/api/remove/dry-run": "remove_dry_run", "/api/remove/confirm": "remove_confirm",
              "/api/shell/parse": "shell_parse",      # 0.7.0: parsing only, never a subprocess
               "/api/probe-all/plan": "probe_all_plan",           # 0.37.0
               "/api/keys/bind": "keys_bind", "/api/keys/unbind": "keys_unbind",
               "/api/settings/set": "settings_set"}   # 0.53.0; 0.40.0 (core 0.60.0): consent per host
# 0.8.0: the Chat tab; the session id travels only in these POST bodies and the confirm reply
CHAT_ROUTES = {"/api/chat/plan": "plan", "/api/chat/confirm": "confirm", "/api/chat/send": "send",
               "/api/chat/stop": "stop", ATTACH_PATH: "attach", "/api/chat/detach": "detach"}    # 0.14.0: attach, detach
# 0.19.0: the Prompt sets view's writes, each one `mll prompts …` in the run slot
PROMPT_ROUTES = {"/api/prompts/save": "save", "/api/prompts/remove": "remove"}
# 0.20.0: the Proxy view's writes (start is a preview with a token; confirm starts the proxy in its
# own slot; remove is dry run → typed count → confirm in the run slot)
PROXY_ROUTES = {"/api/proxy/start": "start", "/api/proxy/confirm": "confirm", "/api/proxy/stop": "stop",
                "/api/proxy/remove/dry-run": "remove_dry_run", "/api/proxy/remove/confirm": "remove_confirm"}
PROXY_AFTER = re.compile(r"[0-9]{1,18}")
PROXY_WAIT = re.compile(r"[0-9]{1,2}(?:\.[0-9]{1,3})?")
# 0.36.0: New analysis → Import scan (`mll import aimap`): dry run → one-time token → confirm
IMPORT_ROUTES = {"/api/import/dry-run": "dry_run", "/api/import/confirm": "confirm"}
MOD_ROUTES = {"/api/modify/dry-run": "dry_run", "/api/modify/apply": "apply", "/api/edit-search/run": "search_run",
              "/api/edit-search/apply": "search_apply", "/api/directions/dry-run": "directions_dry_run",
              "/api/directions/confirm": "directions_confirm"}


# 0.15.0: a plain endpoint name for /api/endpoint-host (the endpoints.yaml name rule, at most 64; never a URL)
ENDPOINT_NAME = re.compile(r"[a-z][a-z0-9-]{1,63}")
HOST_CACHE_MAX = 256
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def is_local_url(url) -> bool:
    """A loopback base URL (`localhost`, `*.localhost`, 127.0.0.0/8, ::1): a local server has no host details."""
    try:
        h = (urlsplit(str(url or "")).hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    return h in LOCAL_HOSTS or h.endswith(".localhost") or h.startswith("127.")


# 0.17.0 (review M4): the `?url=` rules of /api/endpoint-host
URL_MAX = 2048
URL_REFUSED = ("url: not a URL this view reads (http or https, no user info, query or fragment, at most "
               f"{URL_MAX} characters)")


def url_ok(url, keys=()) -> bool:
    if not isinstance(url, str) or not url or len(url) > URL_MAX:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url) or "?" in url or "#" in url or scrub(url, list(keys)) != url:
        return False
    try:
        u = urlsplit(url)
        host = u.hostname
        u.port
    except ValueError:
        return False
    return u.scheme.lower() in ("http", "https") and bool(host) and "@" not in u.netloc


def is_private_url(url) -> bool:
    """A private or link-local IP literal (10/8, 192.168/16, fc00::/7, …): no registry to ask."""
    import ipaddress
    try:
        h = (urlsplit(str(url or "")).hostname or "")
        return not ipaddress.ip_address(h).is_global
    except ValueError:
        return False


UNREADABLE = "host details cannot be read right now (the store is busy or damaged); try again"   # 0.20.4 (backlog 172)
STATS_NEEDS = "endpoint statistics need modellens 0.47.0 or later"
NOT_BUILT = "the statistics could not be built"           # 0.21.0: never cached


def _host_doc(location):
    """0.20.4 (backlog 172): (document or None, unreadable) through `plugin_api.host_details_status` (core 0.46.1);
    with an older core, `host_details` alone (a read error then still reads as "not looked up")."""
    fn = getattr(plugin_api, "host_details_status", None)
    if fn is None:
        return plugin_api.host_details(location), False
    r = fn(location)
    return r.get("doc"), bool(r.get("unreadable"))

def _service_mismatch(p, doc) -> dict | None:
    """0.28.0 (review M1/m1): W2 for the Overview badge, by the plan warning's own rule (`flows.w2_mismatch`)
    over the stored keyless signatures. The known endpoint is the host-details document's, kept only when its base URL
    equals the profile's location (the exact `rstrip("/")` match of `Flows._resolve_target`): in process, so only after
    host details were fetched. `deployment.service` is only the badge's text."""
    from .flows import rule_service, w2_mismatch
    from .reads import keyless_sigs
    known = doc.get("endpoint") if isinstance(doc, dict) else None
    loc = str(p.target.location or "").rstrip("/")
    if not isinstance(known, dict) or str(known.get("base_url") or "").rstrip("/") != loc or not known.get("name"):
        return None
    sigs = keyless_sigs(p)
    if not w2_mismatch(sigs, p.target.location, known):
        return None
    svc = p.get("deployment.service")
    text = svc if isinstance(svc, str) and svc.strip() else rule_service(sigs[0])
    return {"service": scrub(text)[:120], "endpoint": str(known.get("name"))}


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
    """0.5.0 (review M4): the versions the header and the Status page show, in process: the core from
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
                 no_splash: bool = False, proxy_runner: Runner | None = None, plan_first: bool = True):
        self.lens = lens
        # 0.34.0: one random token per server process, so the page can tell a restarted server from the one it
        # loaded from (a restart loses plan tokens, jobs and chat sessions: the page reloads); not a secret
        self.instance = secrets.token_urlsafe(9)
        self.plan_first = bool(plan_first)              # 0.26.0: the page's starting state only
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
        self.prompts = PromptFlows(self.runner, self.tree)         # 0.19.0
        self.imports = ImportFlows(self.runner, self.tree)         # 0.36.0
        # 0.20.0: the proxy slot, independent of the run and analysis slots; the child's
        # stdin is a kept-open pipe (the proxy stops when the GUI process ends, however it ends)
        if proxy_runner is None:
            proxy_runner = Runner(env=self.runner.env, cwd=self.runner.cwd, key=self.runner.key,
                                  prefix=self.runner.prefix, delays=PROXY_DELAYS, stdin_pipe=True)
        self.proxy_runner = proxy_runner
        self.proxy = ProxyFlows(lens, self.tree, self.runner, self.proxy_runner, self.flows, lambda: self.port)
        self.port = port
        self.capturing = {p: threading.Lock() for p in CAPTURE_GETS}
        # 0.17.0: the folder browser behind /api/fs (in process, never under self.lock)
        self.fs = FsBrowser(plugin_api.mll_home, lens.store.path, lambda: self.runner.keys)
        self.host_lock = threading.Lock()            # 0.15.0: the host-details cache, keyed with plugin_api.host_stamp()
        self.host_cache: dict = {}
        self.wb = Workbench(self.reads, lambda: self.runner.keys)
        self.modflows = ModFlows(self.runner, self.wb, lens, self.tree, self.lock)
        self.skins = skinpacks.SkinPacks(plugin_api.mll_home)      # 0.55.0
        self.skin_table = SkinTable(self.reads, lambda: self.runner.keys)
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
                "key_set": self.flows.key_set, "warning": O3_WARNING.format(port=self.port),
                "plan_first": self.plan_first}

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
        pv = self.proxy.run_view()           # 0.20.0 (review M4): the proxy slot
        proxy = None if pv is None else {"id": pv["job"], "path": ["proxy", "run"], "state": pv["state"],
                                         "started": pv["started"]}
        return {"run": run, "analysis": analysis, "proxy": proxy, "plan_first": self.plan_first}

    def endpoints(self) -> dict:
        eps, err = self.flows._endpoints()
        # 0.15.0 (review m1): `measured` (null when never looked up) and `local` passed on from `endpoints --json`
        rows = [{"name": e.get("name"), "location": clean_location(e.get("base_url")),
                 "base_url": clean_location(e.get("base_url")), "style": e.get("api_style"),
                 "auth": e.get("auth"), "region": e.get("region"), "origin": e.get("origin"),
                 "measured": e.get("measured") if isinstance(e.get("measured"), dict) else None,
                 "listed_countries": [c for c in e.get("listed_countries") or [] if isinstance(c, str)],  # 0.21.0
                 "local": bool(e.get("local"))}
                for e in eps]
        out = {"endpoints": rows, "error": err}
        # 0.35.0 (core 0.54.0): saved profiles per endpoint by `location_key` (capability check; the
        # catalogue's store list() only, read per request like the catalogue itself) and the saved endpoints no listed
        # endpoint names
        try:
            counts, saved = saved_endpoint_rows(self.reads.store, self.reads.lock, eps)
        except Exception:  # noqa: BLE001 — the counts are an extra: never a failed endpoints read
            counts, saved = None, None
        if counts is not None:
            for r, e in zip(rows, eps):
                k = endpoint_key(clean_location(e.get("base_url")))   # 0.41.0: the base's key
                r["location_key"] = k
                r["saved"] = int(counts.get(k, 0)) if k else 0
            out["saved_endpoints"] = saved
        return out

    # ---- 0.15.0 host details: in-process reads through plugin_api, never a subprocess
    def _lookup_running(self) -> bool:
        """Review m2: a host read taken while `endpoints lookup` runs in the run slot is never cached."""
        job = self.runner.current
        return job is not None and not job.done and list(job.path[:2]) == ["endpoints", "lookup"]

    def _host_read(self, key: tuple, read):
        stamp = plugin_api.host_stamp()
        with self.host_lock:
            hit = self.host_cache.get(key)
            if hit is not None and hit[0] == stamp:
                return hit[1]
        reply = read()
        if not self._lookup_running() and not (isinstance(reply, dict) and (reply.get("unreadable") or reply.get("reason") == NOT_BUILT)):
            with self.host_lock:
                if len(self.host_cache) >= HOST_CACHE_MAX:
                    self.host_cache.clear()
                self.host_cache[key] = (stamp, reply)
        return reply

    def model_host(self, model_id: str) -> dict:
        p = self.wb.profile(model_id)
        if p is None:
            raise NotInCatalogue("not in this catalogue")
        t = p.target
        if t.kind != "endpoint":
            return {"available": False, "reason": "file profile", "model_id": model_id}
        loc = clean_location(t.location)

        def read():
            if is_local_url(t.location):
                return {"available": False, "reason": "local server", "model_id": model_id, "location": loc}
            with self.lock:
                doc, unreadable = _host_doc(t.location)
            if unreadable:
                return {"available": False, "reason": UNREADABLE, "unreadable": True, "model_id": model_id, "location": loc}
            if doc is None:
                return {"available": False, "reason": "not looked up", "model_id": model_id, "location": loc}
            reply = {"available": True, "model_id": model_id, "location": loc, "doc": doc}
            mismatch = _service_mismatch(p, doc)
            if mismatch is not None:             # 0.28.0 (review M1/m1): the one added key
                reply["service_mismatch"] = mismatch
            return reply
        return self._host_read(("model", model_id, p.updated_at), read)

    def endpoint_host(self, name, url=None) -> dict:
        """0.15.0 `name=` (a plain endpoint name); 0.17.0 (review M4) `url=` (exactly one of them)."""
        if url is not None:
            if name is not None:
                raise Refusal(400, "give name or url, not both")
            return self.url_host(url)
        if not isinstance(name, str) or not ENDPOINT_NAME.fullmatch(name):
            raise NotInCatalogue("no host details for this name (a plain endpoint name: see Endpoints)")

        def read():
            with self.lock:
                kind = plugin_api.endpoint_kind(name)    # 0.19.2 (G2 part 3): a known name answers 200 with a reason
                if kind is None:
                    return None
                if kind == "local":
                    return {"available": False, "name": name, "reason": "local server"}
                doc, unreadable = _host_doc(name)
            if unreadable:
                return {"available": False, "name": name, "reason": UNREADABLE, "unreadable": True}
            if doc is None:
                return {"available": False, "name": name, "reason": "not looked up"}
            return {"available": True, "name": name, "doc": doc}
        reply = self._host_read(("endpoint", name), read)
        if reply is None:
            raise NotInCatalogue("no host details for this name (not a known endpoint name)")
        return reply

    def endpoint_stats(self) -> dict:
        """0.21.0 (review M5): `mll endpoints stats --json`'s document through
        `plugin_api.endpoint_stats_status` (core 0.47.0), under `reads.lock`, cached by `host_stamp` (never while a
        lookup runs, never an unreadable answer). An older core: `available: false` with the reason."""
        fn = getattr(plugin_api, "endpoint_stats_status", None)
        if fn is None:
            return {"available": False, "reason": STATS_NEEDS}

        def read():
            with self.lock:
                r = fn()
            if r.get("unreadable"):
                return {"available": False, "reason": UNREADABLE, "unreadable": True}
            if not isinstance(r.get("doc"), dict):
                return {"available": False, "reason": NOT_BUILT}
            return {"available": True, "doc": r["doc"]}
        return self._host_read(("stats",), read)

    def url_host(self, url) -> dict:
        """0.17.0 (review M4): a URL typed in the Endpoints view's box. Refused without echoing it: over URL_MAX
        characters, a scheme other than http/https, user info, a query, a fragment, a control character, or a value
        `scrub` changes. A loopback or private host is a local server (no read). Cached by the normalised URL and
        `host_stamp()`; the location comes back through `clean_location`."""
        if not url_ok(url, self.keys):
            raise Refusal(400, URL_REFUSED)
        loc = clean_location(url)
        if is_local_url(url) or is_private_url(url):
            return {"available": False, "reason": "local server", "url": loc}

        key = norm_url(url) or url                   # 0.18.1 (C3): the read and the cache key use the same URL

        def read():
            with self.lock:
                doc, unreadable = _host_doc(key)
            if unreadable:
                return {"available": False, "reason": UNREADABLE, "unreadable": True, "url": loc}
            return None if doc is None else {"available": True, "url": loc, "doc": doc}
        reply = self._host_read(("url", key), read)
        if reply is None:
            raise NotInCatalogue("not looked up: press Look up")
        return reply

    def lists(self) -> dict:
        """0.2.4 (review M2): every pick-list in one read, in-process, no subprocess.
        A value that `scrub` (with the key in use) would change is dropped, never masked; non-strings, blanks, control
        characters and values over MAX_LIST_VALUE are dropped too; order kept, duplicates removed. 0.19.2 (G5): `dropped`
        lists the source names whose list lost a value to `scrub` (or the key in use); the value itself is never sent."""
        stored = self.reads.list_values()
        kv = known_values() if known_values is not None else {}
        raw = {"providers": stored["providers"], "suites": kv.get("suites", []),
               "families": [*stored["families"], *kv.get("families", [])],
               "route_pref": kv.get("route_pref", []), "formats": kv.get("formats", []),
               "guardrail_levels": ["0", "1", "2"],    # 0.12.0: the refine-only list is gone
               "free_sources": kv.get("free_sources", []), "free_providers": self.reads.free_providers(),
               "prompt_sets": self.reads.prompt_sets()}        # 0.19.0: plugin_api.prompt_set_names(), names only
        keys = list(self.keys)
        out, dropped = {}, []
        for name, vals in raw.items():
            seen, kept = set(), []
            for v in vals if isinstance(vals, (list, tuple)) else []:
                if not isinstance(v, str) or not v.strip() or len(v) > MAX_LIST_VALUE or v in seen:
                    continue
                if scrub(v, keys) != v or any(k and k in v for k in keys):
                    if name not in dropped:
                        dropped.append(name)
                    continue
                if escape_control(v) != v:
                    continue
                seen.add(v)
                kept.append(v)
            out[name] = kept
        out["dropped"] = dropped        # 0.19.2 (G5): the source names `scrub` shortened, never a value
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
    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None, omit: tuple = ()) -> None:
        self.send_response(status)
        for k, v in {**HEADERS, **(extra or {})}.items():
            if k not in omit:                    # 0.55.0: X-Frame-Options, on the skin document alone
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
        if path in POST_ROUTES or path in MOD_ROUTES or path in CHAT_ROUTES or path in PROMPT_ROUTES or \
                path in PROXY_ROUTES or path in IMPORT_ROUTES or path == "/api/analysis" or \
                (path.startswith("/api/jobs/") and path.endswith("/stop")):
            return self._error(405, "runs only by POST", {"Allow": "POST"})
        if path in FILES:
            name, ctype = FILES[path]
            if self.app.no_splash and path in SPLASH_FILES:
                return self._send(200, b"", ctype)
            # 0.55.0: mll's page may frame a skin and nothing else, so a skin cannot navigate itself elsewhere
            extra = {"Content-Security-Policy": f"{CSP}; frame-src http://{host}/skin/"} if name == "index.html" else None
            return self._send(200, (STATIC / name).read_bytes(), ctype, extra)
        if path.startswith("/skin/"):                      # 0.55.0: checked skins, for the sandboxed frame only
            hit = skinpacks.answer(self.app.skins, path, f"http://{host}")
            if hit is None:
                return self._error(404, "not found: no such skin file")
            body, ctype, extra, omit = hit
            return self._send(200, body, ctype, extra, omit)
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
            if path == "/api/prompts":                     # 0.19.0: `mll prompts list --json`
                return self._capture_get(path, self.app.prompts.list)
            if path == "/api/prompts/set":                 # 0.19.0: `mll prompts show NAME --json`
                q = parse_qs(u.query, keep_blank_values=True)
                if set(q) - {"name"} or len(q.get("name") or []) != 1:
                    raise Refusal(400, "one name only")
                return self._capture_get(path, lambda: self.app.prompts.show(q["name"][0]))
            if path == "/api/reads/opaque":                # 0.38.0 (core): in process, stored values only
                if u.query:
                    raise Refusal(400, "no parameters")
                return self._json(200, self.app.wb.opaque())
            if path == "/api/reads/lists":
                return self._json(200, self.app.lists())
            if path == "/api/ping":                        # 0.34.0: in process, no lock, no subprocess
                return self._json(200, {"ok": True, "version": __version__, "instance": self.app.instance})
            if path == "/api/status":
                return self._json(200, self.app.status())
            if path == "/api/skins":                       # 0.55.0: the app skins found, checked now
                if u.query:
                    raise Refusal(400, "no parameters")
                return self._json(200, self.app.skins.list())
            if path == "/api/skin-table":                  # 0.55.0
                q = parse_qs(u.query, keep_blank_values=True)
                if set(q) != {"fields"} or len(q["fields"]) != 1:
                    raise Refusal(400, "one fields parameter")
                try:
                    return self._json(200, self.app.skin_table.get(q["fields"][0]))
                except TableRefused as exc:
                    raise Refusal(400, str(exc)) from None
            if path == "/api/fs":                          # 0.17.0: one folder's direct entries
                return self._fs(parse_qs(u.query, keep_blank_values=True))   # 0.18.1 (C4): an empty path is refused
            if path.startswith("/api/proxy/"):              # 0.20.0: the Proxy view's reads
                return self._proxy_get(path, parse_qs(u.query, keep_blank_values=True))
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

    def _fs(self, q: dict):
        """0.17.0: `?path=<abs>` (absent = the user's home folder) and `hidden=1`; parse_qs decodes the query once (m8)."""
        vals = q.get("path") or []
        if len(vals) > 1 or set(q) - {"path", "hidden"}:
            return self._json(400, {"error": "one path only"})
        try:
            return self._json(200, self.app.fs.list(vals[0] if vals else None, self._one(q, "hidden") == "1"))
        except FsRefused as exc:
            return self._json(exc.status, {"error": exc.error})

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
            if path == "/api/endpoint-host":                 # 0.15.0 (review M1): in-process, never a capture
                return app.endpoint_host(one(q, "name"), one(q, "url"))
            if path == "/api/endpoint-stats":                # 0.21.0: in-process, never a capture
                if q:
                    raise Refusal(400, "no parameters")
                return app.endpoint_stats()
            if path == "/api/probe-all":                     # 0.37.0: in-process, never a capture
                if set(q) - {"keyed", "host"} or one(q, "keyed") not in (None, "0", "1"):
                    raise Refusal(400, "parameters: keyed=0|1, host=<origin> (repeated)")
                # 0.40.0 (core 0.60.0): the key per host is the core's (`mll keys`); keyed=0 still runs all anonymous
                return app.flows.probe_all_summary(one(q, "keyed") != "0", app.flows.probe_all_hosts(q.get("host")))
            if path == "/api/settings":                      # 0.53.0 (core 0.67.0): the plugins' declared settings
                if q:
                    raise Refusal(400, "no parameters")
                return app.flows.settings()
            if path == "/api/keys":                          # 0.40.0 (core 0.60.0): names and origins only, never a value
                if q:
                    raise Refusal(400, "no parameters")
                return app.flows.keys_status()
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
                if sub == "host":
                    return app.model_host(mid)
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

    def _proxy_get(self, path: str, q: dict):
        """0.20.0: status, sessions, report?session=S, requests?session=S&after=N&wait=W (W ≤ 25)."""
        px = self.app.proxy
        allowed = {"/api/proxy/status": set(), "/api/proxy/sessions": set(), "/api/proxy/report": {"session"},
                   "/api/proxy/requests": {"session", "after", "wait"}}
        if path not in allowed:
            return self._error(404, f"not found: {path}")
        if set(q) - allowed[path] or any(len(v) != 1 for v in q.values()):
            raise Refusal(400, "unexpected or repeated query parameter")
        if path == "/api/proxy/status":
            return self._json(200, px.status())
        if path == "/api/proxy/sessions":
            return self._json(200, px.sessions())
        sid = (q.get("session") or [None])[0]
        if path == "/api/proxy/report":
            return self._json(200, px.report(sid))
        after = (q.get("after") or ["0"])[0]
        wait = (q.get("wait") or ["0"])[0]
        if not PROXY_AFTER.fullmatch(after):
            raise Refusal(400, "after must be a whole number")
        if not PROXY_WAIT.fullmatch(wait) or float(wait) > PROXY_MAX_WAIT:
            raise Refusal(400, f"wait must be a number of seconds 0-{PROXY_MAX_WAIT}")
        return self._json(200, px.requests(sid, int(after), float(wait)))

    def _job_of(self, job_id):
        """0.20.0 (review M4): a job of the run slot or of the proxy slot (the console streams both)."""
        job = self.app.runner.get(job_id)
        if job is not None:
            return job, self.app.runner
        job = self.app.proxy_runner.get(job_id)
        return (job, self.app.proxy_runner) if job is not None else (None, None)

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
        job, _ = self._job_of(job_id)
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
            if path in PROMPT_ROUTES:
                return self._json(200, getattr(self.app.prompts, PROMPT_ROUTES[path])(body))
            if path in PROXY_ROUTES:
                return self._json(200, getattr(self.app.proxy, PROXY_ROUTES[path])(body))
            if path in IMPORT_ROUTES:
                return self._json(200, getattr(self.app.imports, IMPORT_ROUTES[path])(body))
            if path.startswith("/api/jobs/") and path.endswith("/stop"):
                job_id = path[len("/api/jobs/"):-len("/stop")]
                job, owner = self._job_of(job_id)
                if job is None:
                    raise Refusal(404, "unknown job")
                running = not job.done
                if running:
                    threading.Thread(target=owner.stop, args=(job_id,), daemon=True).start()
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


def plan_first_line(plan_first: bool) -> str | None:
    """0.26.0: the start-up line when the page starts with Plan first off; None when on."""
    return None if plan_first else ("plan first: off (Run now plans and runs in one click; any warning still stops "
                                    "it at the plan)")


def run(lens, port: int, open_browser: bool, *, out=None, stopper: Stopper | None = None, no_splash: bool = False,
        plan_first: bool = True) -> int:
    """`mll gui`: serve until Ctrl-C, then stop the server and the running job's group; exit 130."""
    import click
    say = out or (lambda line: (click.echo(line), sys.stdout.flush()))
    app = App(lens, no_splash=no_splash, plan_first=plan_first)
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
        for line in o3_console(app.port, out is None and color_ok(sys.stdout)):    # multiline
            say(line)
        if plan_first_line(app.plan_first):
            say(plan_first_line(app.plan_first))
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
        app.prompts.close()                 # 0.19.0: a set file whose import has not ended
        app.proxy.close()                   # 0.20.0: the GUI-owned proxy stops with the GUI (SIGINT: sessions ended)
        if main:
            signal.set_wakeup_fd(old_fd if old_fd is not None else -1)
            signal.signal(signal.SIGINT, old_handler if old_handler is not None else signal.SIG_DFL)
        stopper.close()
    return 130
