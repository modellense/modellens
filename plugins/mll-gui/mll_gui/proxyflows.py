# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.20.0 (plan): the Proxy view's server side.

Reads go in process through mll-proxy's read accessor (`proxyaccess`, never an `mll_proxy` import), under one
`proxy_lock`, and every value leaves through an allow-list: never `key_alias`, `chain` or `args_hash`; every store string
and every dict key is scrubbed (with the key in use; a value `scrub` changes becomes "(masked)"), control-escaped and cut.

Start is preview → one-time token → confirm: `mll proxy run … --events --stop-on-stdin-eof` in a slot of its own
(`proxy_runner`, a second `jobs.Runner` with a kept-open stdin pipe, delays 15 s / 5 s). Its stdout lines tell the base URL
(the first line matching BASE_RE) and the sessions it served (EVENT_RE). The live wait blocks only while that run serves the
session asked for, on the job's own Condition (no polling, no lock held while waiting).

Remove is dry run → typed count → confirm: always the dry run's explicit session names (never `--all`), never a session the
GUI-owned run serves, `--force` only from the page's explicit switch."""
from __future__ import annotations

import json
import math
import re
import threading
import time
from urllib.parse import urlsplit

from modellens.plugin_api import endpoint, scrub

from . import argv as argv_mod
from . import proxyaccess
from .flows import Refusal, Tokens
from .jobs import Busy, Runner, clean_text, meaning
from .reads import clean_location

MASKED = "(masked)"
MAX_WAIT = 25
START_WAIT = 15.0
DELAYS = (15.0, 5.0)              # review m5: SIGINT gets time to end the sessions before SIGTERM
MAX_NAMES = 200
MAX_TOOLS = 64
URL_MAX = 4096
ENDPOINT_NAME = re.compile(r"[a-z][a-z0-9-]{1,63}")
SP = proxyaccess.SESSION_PATTERN
EVENT_RE = re.compile(r"^mll proxy: event ([0-9]{1,18}) session (" + SP + r"|-)$")
BASE_RE = re.compile(r"^mll proxy: (http://127\.0\.0\.1:([0-9]{1,5})(?:/v1)?) -> (\S{1,4096}) \(session (" + SP
                     + r"); Ctrl-C stops it\)$")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
O3_TEXT = ("single-user machine only: while the proxy runs, any local process that can reach its 127.0.0.1 port can send "
           "requests through it to the upstream with its own key. mll never adds a key; the proxy stops when you press "
           "Stop or when the GUI stops.")
BASE_RULE = ("The proxy prints its base URL when it starts: http://127.0.0.1:<port>/v1 for OpenAI style, "
             "http://127.0.0.1:<port> for Anthropic style. Give it to the agent (OPENAI_BASE_URL or ANTHROPIC_BASE_URL); "
             "the agent keeps its own key.")
STR_CAPS = {"ts": 40, "method": 16, "outcome": 40, "reason": 200, "path": 200, "model": 120, "reply_model": 120,
            "reply_provider": 120, "notes": 200}
NUM_FIELDS = ("id", "ms", "first_byte_ms", "status", "input_tokens", "output_tokens", "cache_read_tokens",
              "cache_write_tokens", "tool_calls")
BOOL_FIELDS = ("stream", "include_usage", "usage_reported")


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and math.isfinite(v):
        return v
    return None


def _is_loopback(host: str) -> bool:
    h = (host or "").rstrip(".").lower()
    return h in LOCAL_HOSTS or h.endswith(".localhost") or h.startswith("127.")


class ProxyRun:
    """The GUI-owned `mll proxy run`: what its stdout said (base URL, session, sessions served)."""

    def __init__(self, values: dict, cmdline: str):
        self.values = dict(values)
        self.cmdline = cmdline
        self.session = values.get("session") or None
        self.served: set = set()
        self.events = 0
        self.base_url: str | None = None
        self.upstream_shown: str | None = None
        self.job = None

    def hook(self, stream: str, text: str) -> None:
        """Called by Job.feed under the job's Condition, before the waiters wake (review m4: the first matching line)."""
        if stream != "out":
            return
        m = EVENT_RE.match(text)
        if m:
            self.events += 1
            if m[2] != "-":
                self.served.add(m[2])
            return
        if self.base_url is None:
            m = BASE_RE.match(text)
            if m:
                self.base_url, self.upstream_shown, self.session = m[1], m[3], m[4]
                self.served.add(m[4])


class ProxyFlows:
    def __init__(self, lens, tree, runner, proxy_runner: Runner, flows, port_of):
        self.lens, self.tree = lens, tree
        self.runner, self.prunner, self.flows = runner, proxy_runner, flows
        self.port_of = port_of
        self.lock = threading.Lock()             # proxy_lock: short read connections only, never held while waiting
        self.start_tokens = Tokens()
        self.remove_tokens = Tokens()
        self.run: ProxyRun | None = None

    # ---------------------------------------------------------------- shared
    def _keys(self) -> list:
        return self.runner.keys

    def _ra(self):
        ra, why = proxyaccess.accessor(self.lens, self.tree)
        if ra is None:
            raise Refusal(404, why, available=False)
        return ra

    def _session_re(self, ra=None):
        return proxyaccess.session_re(ra if ra is not None else proxyaccess.accessor(self.lens, self.tree)[0])

    def _c(self, v, cap: int):
        """One store string for the page: scrubbed (a changed value is "(masked)"), control-escaped, cut."""
        if v is None:
            return None
        if not isinstance(v, str):
            v = str(v)
        keys = self._keys()
        if scrub(v, keys) != v or any(k and k in v for k in keys):
            return MASKED
        out, n = [], 0                   # 0.20.3 (backlog 182): whole escapes only, never `\x1` of `\x1b`
        for ch in v:
            e = endpoint.escape_control(ch)
            if n + len(e) > cap:
                break
            out.append(e)
            n += len(e)
        return "".join(out)

    def _counts(self, d, cap: int) -> dict:
        """Review m2: a count table whose keys are store strings; keys cleaned like values (masked ones merged)."""
        out: dict = {}
        for k, v in (d.items() if isinstance(d, dict) else ()):
            ck = self._c(k, cap)
            out[ck] = out.get(ck, 0) + (_num(v) or 0)
        return out

    def _read(self, call):
        with self.lock:
            doc = call()
        if not isinstance(doc, dict) or "error" in doc:
            why = self._c(doc.get("error"), 60) if isinstance(doc, dict) else "unexpected reply"
            raise Refusal(503, f"the proxy store could not be read ({why})")
        return doc

    def _sid(self, value, ra) -> str:
        if not isinstance(value, str) or not self._session_re(ra).fullmatch(value):
            raise Refusal(400, "session: 1-40 of a-z, 0-9, _ and -, starting with a letter or digit")
        return value

    def _live(self, sid: str):
        """The GUI-owned run's job when it is running and serves `sid` (its own session or one seen in its events)."""
        run = self.run
        if run is None or run.job is None:
            return None
        job = run.job
        with job.cond:
            if job.done:
                return None
            return job if (sid == run.session or sid in run.served) else None

    def _served_now(self) -> set:
        run = self.run
        if run is None or run.job is None:
            return set()
        with run.job.cond:
            return set() if run.job.done else set(run.served) | ({run.session} if run.session else set())

    # ---------------------------------------------------------------- status
    def run_view(self) -> dict | None:
        run = self.run
        if run is None or run.job is None:
            return None
        job = run.job
        with job.cond:
            done, code = job.done, job.returncode
            served = sorted(run.served)
            base, shown, session = run.base_url, run.upstream_shown, run.session
        state = "running" if not done else ("stopped" if job.stopped() else "ok" if code == 0 else "failed")
        return {"job": job.id, "state": state, "base_url": base, "style": run.values.get("style_effective"),
                "upstream": shown or run.values.get("shown"), "session": session, "served": served,
                "events": run.events, "started": job.started_at, "cmdline": run.cmdline,
                "exit": code if done else None,
                "meaning": meaning(job.path, code if done else None, [], job.stop_requested),
                "error": (job.failure("the proxy ended") if state == "failed" else None)}

    def status(self) -> dict:
        st = proxyaccess.status(self.lens, self.tree)
        return {"available": st["ok"], "reason": st["reason"], "loaded": st["loaded"], "version": st["version"],
                "min_version": st["min_version"], "run": self.run_view() if st["ok"] else None, "warning": O3_TEXT,
                "base_url_rule": BASE_RULE}

    # ---------------------------------------------------------------- reads
    def _session_row(self, r: dict, rx, served: set) -> dict | None:
        sid = r.get("id")
        if not isinstance(sid, str) or not rx.fullmatch(sid):
            return None
        return {"id": sid, "style": self._c(r.get("style"), 20), "requests": _num(r.get("requests")),
                "started_at": self._c(r.get("started_at"), 40), "ended_at": self._c(r.get("ended_at"), 40),
                "upstream": self._c(r.get("upstream"), 200), "host_class": self._c(r.get("host_class"), 60),
                "bad_session_headers": _num(r.get("bad_session_headers")), "running_here": sid in served}

    def sessions(self) -> dict:
        ra = self._ra()
        doc = self._read(ra.sessions)
        rx, served = self._session_re(ra), self._served_now()
        rows = [x for x in (self._session_row(r, rx, served) for r in doc.get("sessions") or [] if isinstance(r, dict))
                if x is not None]
        return {"sessions": rows}

    def report(self, sid) -> dict:
        ra = self._ra()
        sid = self._sid(sid, ra)
        doc = self._read(lambda: ra.report(sid, self.lens))
        d = doc.get("report")
        if not isinstance(d, dict):
            raise Refusal(404, "no proxy session of that name (see the sessions list)")
        c, n = self._c, _num
        g = lambda k: d.get(k) if isinstance(d.get(k), dict) else {}      # noqa: E731
        rq, tok, nu, tm, tc, lp, cost = (g(k) for k in ("requests", "tokens", "usage_not_reported", "timing_ms",
                                                         "tool_calls", "loops", "cost"))
        return {"report": {
            "session": sid, "upstream": c(d.get("upstream"), 200), "style": c(d.get("style"), 20),
            "host_class": c(d.get("host_class"), 60), "started_at": c(d.get("started_at"), 40),
            "ended_at": c(d.get("ended_at"), 40), "bad_session_headers": n(d.get("bad_session_headers")),
            "requests": {**{k: n(rq.get(k)) for k in ("total", "ok", "errors", "refused", "streamed")},
                         "refused_reasons": self._counts(rq.get("refused_reasons"), 200)},
            "tokens": {k: n(tok.get(k)) for k in ("input_tokens", "output_tokens", "cache_read_tokens",
                                                   "cache_write_tokens", "cache_hit_share")},
            "usage_not_reported": {k: n(nu.get(k)) for k in ("count", "streamed_without_include_usage")},
            "timing_ms": {k: n(tm.get(k)) for k in ("wall_s", "request_median", "request_p90", "first_byte_median",
                                                     "request_total")},
            "reply_models": self._counts(d.get("reply_models"), 120),
            "reply_model_changed": bool(d.get("reply_model_changed")),
            "tool_calls": {"total": n(tc.get("total")), "repeats": n(tc.get("repeats")),
                           "names": self._counts(tc.get("names"), 80)},
            "loops": {k: n(lp.get(k)) for k in ("count", "requests", "ms")},
            "parse_notes": self._counts(d.get("parse_notes"), 200),
            "chains": n(d.get("chains")),
            "cost": {"usd": n(cost.get("usd")), "priced": n(cost.get("priced")), "unpriced": n(cost.get("unpriced")),
                     "note": c(cost.get("note"), 200)}},
            "live": self._live(sid) is not None}

    def _row(self, r: dict) -> dict:
        out = {k: _num(r.get(k)) for k in NUM_FIELDS}
        out.update({k: self._c(r.get(k), cap) for k, cap in STR_CAPS.items()})
        out.update({k: (None if r.get(k) is None else bool(r.get(k))) for k in BOOL_FIELDS})
        tools = r.get("tools") if isinstance(r.get("tools"), list) else []
        out["tools"] = [{"name": self._c(t.get("name"), 80), "repeat": bool(t.get("repeat"))}
                        for t in tools[:MAX_TOOLS] if isinstance(t, dict)]
        return out

    def requests(self, sid, after: int, wait: float) -> dict:
        ra = self._ra()
        sid = self._sid(sid, ra)

        def read():
            doc = self._read(lambda: ra.requests(sid, after=after))
            rows = [self._row(r) for r in doc.get("rows") or [] if isinstance(r, dict)]
            last = _num(doc.get("last"))
            return rows, (last if isinstance(last, int) else after)

        deadline = time.monotonic() + wait
        while True:
            job = self._live(sid)
            seq = job.next_seq if job is not None else 0          # review m3: taken before the read
            rows, last = read()
            left = deadline - time.monotonic()
            if rows or job is None or left <= 0:
                return {"rows": rows, "last": last, "live": job is not None}
            # wait for the run's next line (an event, or anything: then read again), never holding proxy_lock
            job.wait_until(lambda j: j.next_seq > seq or j.done, left)

    # ---------------------------------------------------------------- start / stop
    def _endpoint(self, name: str) -> dict:
        eps, _err = self.flows._endpoints()
        e = next((e for e in eps if e.get("name") == name), None)
        if e is None:
            raise Refusal(400, "upstream: not a known endpoint name (see Endpoints)")
        return e

    def _own_port(self, url: str) -> bool:
        try:
            u = urlsplit(url)
            port = u.port or (443 if u.scheme == "https" else 80)
            return _is_loopback(u.hostname or "") and port == self.port_of()
        except ValueError:
            return False

    def check_start(self, body: dict) -> dict:
        allowed = ("upstream", "style", "port", "session")
        extra = [k for k in body if k not in allowed]
        if extra:
            shown = sorted(k if isinstance(k, str) and re.fullmatch(r"[a-z_]{1,40}", k) else "(other)" for k in extra)
            raise Refusal(400, f"unexpected field(s): {', '.join(shown)}")
        up = body.get("upstream")
        if not isinstance(up, str) or not up:
            raise Refusal(400, "upstream: a known endpoint name or an http(s) URL is needed")
        if len(up) > URL_MAX:
            raise Refusal(400, f"upstream: longer than {URL_MAX} characters")
        if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in up):
            raise Refusal(400, "upstream: holds a space or a control character")
        keys = self._keys()
        if scrub(up, keys) != up or any(k and k in up for k in keys):
            raise Refusal(400, "upstream: looks like a secret; not used")
        style = body.get("style")
        if style in ("", None):
            style = None
        elif style not in ("openai", "anthropic"):
            raise Refusal(400, "style: openai or anthropic")
        port = body.get("port", 0)
        if port in ("", None):
            port = 0
        if isinstance(port, str) and re.fullmatch(r"[0-9]{1,5}", port):
            port = int(port)
        if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
            raise Refusal(400, "port: a whole number 0-65535 (0 = a free one)")
        if port and port == self.port_of():
            raise Refusal(400, "port: that is the GUI's own port")
        session = body.get("session")
        if session in ("", None):
            session = None
        elif not isinstance(session, str) or not self._session_re().fullmatch(session):
            raise Refusal(400, "session: 1-40 of a-z, 0-9, _ and -, starting with a letter or digit")
        if "://" in up:
            if style is None:
                raise Refusal(400, "style: required for a URL upstream (openai or anthropic)")
            try:
                u = urlsplit(up)
                host = u.hostname or ""
                u.port
            except ValueError:
                raise Refusal(400, "upstream: the URL cannot be read") from None
            if u.scheme not in ("http", "https") or not host:
                raise Refusal(400, "upstream: an http(s) URL is needed")
            if endpoint.url_credential_problem(up) or "@" in up:
                raise Refusal(400, "upstream: a URL with user info, a query or a fragment is refused")
            if u.scheme == "http" and not _is_loopback(host):
                raise Refusal(400, "upstream: http:// only for a loopback upstream; use https://")
            if self._own_port(up):
                raise Refusal(400, "upstream: that is the GUI's own address")
            shown, eff = clean_location(up), style
        else:
            if not ENDPOINT_NAME.fullmatch(up):
                raise Refusal(400, "upstream: a known endpoint name or an http(s) URL is needed")
            e = self._endpoint(up)
            base = str(e.get("base_url") or "")
            if self._own_port(base):
                raise Refusal(400, "upstream: that endpoint is the GUI's own address")
            shown = up
            eff = style or (e.get("api_style") if e.get("api_style") in ("openai", "anthropic") else None)
        return {"upstream": up, "style": style, "port": port, "session": session, "shown": shown,
                "style_effective": eff}

    @staticmethod
    def argv(v: dict) -> list:
        return ["proxy", "run", f"--upstream={v['upstream']}", *([f"--style={v['style']}"] if v["style"] else []),
                f"--port={v['port']}", *([f"--session={v['session']}"] if v["session"] else []),
                "--events", "--stop-on-stdin-eof"]

    def start(self, body: dict) -> dict:
        """The preview: checks, the command line, the warning; a one-time token. Nothing starts."""
        self._ra()
        v = self.check_start(body)
        args = self.argv(v)
        tok = self.start_tokens.issue({"values": {k: v[k] for k in ("upstream", "style", "port", "session")}})
        return {"token": tok, "cmdline": argv_mod.cmdline(args), "warning": O3_TEXT, "base_url_rule": BASE_RULE,
                "upstream": v["shown"], "style": v["style_effective"], "port": v["port"], "session": v["session"],
                "running": self.prunner.busy()}

    def confirm(self, body: dict) -> dict:
        if set(body) - {"token"}:
            raise Refusal(400, "only a token")
        self._ra()
        tok = body.get("token")
        if not isinstance(tok, str):
            raise Refusal(400, "token must be text")
        entry = self.start_tokens.take(tok)
        if entry is None:
            raise Refusal(409, "token unknown, used or expired: preview again")
        if self.prunner.busy():
            self.start_tokens.restore(tok, entry)
            raise Refusal(409, "a proxy started here is running: stop it first (one at a time)")
        v = self.check_start(entry["values"])
        args = self.argv(v)
        run = ProxyRun(v, argv_mod.cmdline(args))
        try:
            job = self.prunner.start(args, ["proxy", "run"], "proxy", on_line=run.hook)
        except Busy:
            raise Refusal(409, "a proxy started here is running: stop it first (one at a time)") from None
        run.job = job
        self.run = run
        job.wait_until(lambda j: run.base_url is not None or j.done, START_WAIT)
        return {"job": job.id, "cmdline": run.cmdline, "run": self.run_view()}

    def stop(self, body: dict) -> dict:
        if body:
            raise Refusal(400, "no fields")
        run = self.run
        if run is None or run.job is None or run.job.done:
            return {"stopping": False}
        threading.Thread(target=self.prunner.stop, args=(run.job.id,), daemon=True).start()
        return {"stopping": True, "job": run.job.id}

    # ---------------------------------------------------------------- remove
    def _names(self, body: dict, ra) -> tuple[list, bool]:
        if set(body) - {"sessions", "all", "force"}:
            raise Refusal(400, "unexpected field(s): give sessions or all, and force")
        force = body.get("force", False)
        if not isinstance(force, bool):
            raise Refusal(400, "force: expected true or false")
        names, all_ = body.get("sessions"), body.get("all", False)
        if not isinstance(all_, bool):
            raise Refusal(400, "all: expected true or false")
        if all_ == bool(names):
            raise Refusal(400, "name one or more sessions, or give all (not both)")
        if all_:
            doc = self._read(ra.sessions)
            rx = self._session_re(ra)
            names = [r["id"] for r in doc.get("sessions") or [] if isinstance(r, dict) and isinstance(r.get("id"), str)
                     and rx.fullmatch(r["id"])]
        else:
            if not isinstance(names, list) or len(names) > MAX_NAMES:
                raise Refusal(400, f"sessions: a list of at most {MAX_NAMES} names")
            for s in names:
                self._sid(s, ra)
            names = list(dict.fromkeys(names))
        return names, force

    def _dry(self, names: list, force: bool) -> tuple[int | None, dict | None, str]:
        args = ["proxy", "remove", "--dry-run", "--json", *(["--force"] if force else []), "--", *names]
        cap = self.runner.capture(args)
        try:
            doc = json.loads(cap.out) if cap.out.strip() else None
        except ValueError:
            doc = None
        return cap.code, doc if isinstance(doc, dict) else None, clean_text(cap.err, self._keys())

    def _info(self, i: dict, rx) -> dict | None:
        sid = i.get("id")
        if not isinstance(sid, str) or not rx.fullmatch(sid):
            return None
        return {"id": sid, "requests": _num(i.get("requests")), "tool_calls": _num(i.get("tool_calls")),
                "started_at": self._c(i.get("started_at"), 40), "ended_at": self._c(i.get("ended_at"), 40),
                "upstream": self._c(i.get("upstream"), 200)}

    def remove_dry_run(self, body: dict) -> dict:
        ra = self._ra()
        names, force = self._names(body, ra)
        rx = self._session_re(ra)
        served = self._served_now()
        held = [{"id": s, "reason": "served by the proxy running here: stop it first"} for s in names if s in served]
        names = [s for s in names if s not in served]
        if not names:
            return {"count": 0, "sessions": [], "held": held, "refused": [], "unknown": [], "token": None}
        code, doc, err = self._dry(names, force)
        if doc is None:
            raise Refusal(422, f"the dry run could not be read ({'timed out' if code is None else f'exit {code}'})",
                          stderr=err)
        rows = [x for x in (self._info(i, rx) for i in doc.get("removed") or [] if isinstance(i, dict)) if x]
        refused = [{"id": r.get("id"), "reason": self._c(r.get("reason"), 200)} for r in doc.get("refused") or []
                   if isinstance(r, dict) and isinstance(r.get("id"), str) and rx.fullmatch(r["id"])]
        unknown = [s for s in doc.get("unknown") or [] if isinstance(s, str) and rx.fullmatch(s)]
        out = {"count": len(rows) if code == 0 else 0, "sessions": rows if code == 0 else [], "held": held,
               "refused": refused, "unknown": unknown, "force": force, "token": None, "stderr": err}
        if code == 0 and rows:
            ids = [r["id"] for r in rows]
            out["token"] = self.remove_tokens.issue({"names": ids, "force": force})
            out["cmdline"] = argv_mod.cmdline(["proxy", "remove", "--yes", "--json", *(["--force"] if force else []),
                                               "--", *ids])
        return out

    def remove_confirm(self, body: dict) -> dict:
        if set(body) - {"token", "typed"}:
            raise Refusal(400, "only a token and the typed count")
        self._ra()
        tok, typed = body.get("token"), body.get("typed")
        entry = self.remove_tokens.peek(tok)
        if entry is None:
            raise Refusal(409, "token unknown, used or expired: run the dry run again")
        n = len(entry["names"])
        if not isinstance(typed, str) or typed.strip() != str(n):
            raise Refusal(400, f"type the number of sessions ({n}) to confirm")
        entry = self.remove_tokens.take(tok)
        if entry is None:
            raise Refusal(409, "token unknown, used or expired: run the dry run again")
        names, force = entry["names"], entry["force"]
        if set(names) & self._served_now():
            raise Refusal(409, "a listed session is now served by the proxy running here: stop it, then dry run again")
        if force and self.prunner.busy():          # a header session it serves next could be open
            raise Refusal(409, "removing open sessions while the proxy here runs is refused: stop it first")
        code, doc, err = self._dry(names, force)
        again = [i.get("id") for i in (doc or {}).get("removed") or [] if isinstance(i, dict)]
        if code != 0 or again != names:
            raise Refusal(409, "the list changed since the dry run: run the dry run again", stderr=err)
        args = ["proxy", "remove", "--yes", "--json", *(["--force"] if force else []), "--", *names]
        try:
            job = self.runner.start(args, ["proxy", "remove"], "run")
        except Busy as exc:
            raise Refusal(409, str(exc)) from None
        return {"job": job.id, "cmdline": job.cmdline, "count": n}

    # ---------------------------------------------------------------- lifecycle
    def close(self) -> None:
        self.start_tokens.clear()
        self.remove_tokens.clear()
        self.prunner.stop_all()

