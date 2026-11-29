# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.8.0 (plan v0.36.0 §4): the Chat tab's server side.

Consent (G2, REV M1): Start = `mll chat ID --plan-only --json` with the tab's settings → a one-time token → confirm
re-plans (refused when the essentials changed) and opens a **server-side session**: an id from
`secrets.token_urlsafe(32)`, returned only in the confirm reply and accepted only in POST bodies, bound to one model
ID, the settings and the confirmed essentials. Before every send the profile is re-read in process and the
essentials recomputed; a difference ends the session (409, no subprocess). A session ends at max requests used, 15
minutes idle, 60 minutes total, Stop, a new session, or the server's stop; one session at a time.

Send (G3, REV M2): the message goes to a 0600 O_EXCL file in the runner's private folder, never on a command line;
the child runs in the job slot (`mll chat ID --message-file F --history S --json --max-requests <remaining>`, stdin
/dev/null as every child), so the core's default log records the turn. The server keeps the session file S (0600,
removed when the session ends) from each run's `--json` document. Residual risk (an extension of owner O3): while a
session is open, a local process that obtains its id can send prompts with the GUI's key until it ends."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone

from modellens.plugin_api import endpoint

from . import argv, docfile
from .flows import Refusal, Tokens, cost_text, essentials, parse_plan
from .jobs import Busy, clean_text

ID_RE = re.compile(r"^[0-9a-f]{12}$")
SID_RE = re.compile(r"^[0-9a-f]{12}$")
IDLE_TTL = 15 * 60
TOTAL_TTL = 60 * 60
TEXT_MAX = 60 * 1024          # the core's --message-file limit (bytes, UTF-8)
SYSTEM_MAX = 32 * 1024
MAX_TOKENS = (1, 32768, 1024)
MAX_REQUESTS = (1, 1000, 50)
FAILED_TURN = 4               # an unanswered turn is charged its worst case (temperature retry + two thinking retries)
SETTINGS = ("system", "max_tokens", "temperature", "max_requests")
CHAT_PATH = ["chat"]


def _int(v, name: str, lo: int, hi: int, default: int) -> int:
    if v is None or v == "":
        return default
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise Refusal(400, f"{name} must be a whole number from {lo} to {hi}")
    return v


def settings_of(raw) -> dict:
    """The tab's settings, checked: system (text, no NUL), max_tokens, temperature (None = not sent), max_requests."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise Refusal(400, "settings must be an object")
    extra = sorted(str(k)[:40] for k in raw if k not in SETTINGS)
    if extra:
        raise Refusal(400, f"unexpected setting(s): {', '.join(extra)}")
    system = raw.get("system")
    if system in (None, ""):
        system = None
    elif not isinstance(system, str) or "\x00" in system or len(system.encode("utf-8", "replace")) > SYSTEM_MAX:
        raise Refusal(400, f"system must be text of at most {SYSTEM_MAX} bytes without NUL")
    t = raw.get("temperature")
    if t in (None, ""):
        t = None
    elif isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) or not 0 <= t <= 2:
        raise Refusal(400, "temperature must be a number from 0 to 2 (or empty: not sent)")
    return {"system": system, "max_tokens": _int(raw.get("max_tokens"), "max_tokens", *MAX_TOKENS),
            "temperature": None if t is None else float(t),
            "max_requests": _int(raw.get("max_requests"), "max_requests", *MAX_REQUESTS)}


def _num(x) -> str:
    return repr(x) if isinstance(x, float) else str(x)


def run_args(model_id: str, s: dict, *, max_requests: int, extra: list) -> list:
    """Fixed argv templates: options as --opt=value, the model ID after `--`; the system prompt never on argv (it
    travels in the session file)."""
    a = ["chat", f"--max-tokens={s['max_tokens']}", f"--max-requests={max_requests}", *extra]
    if s["temperature"] is not None:
        a.append(f"--temperature={_num(s['temperature'])}")
    return [*a, "--", model_id]


def profile_essentials(p, key: str | None) -> dict | None:
    """What a send must still match (REV M1), from the stored profile in process: kind, location, served model, style,
    auth header, stored route preference, credential origin, key fingerprint, whether a chat reply is recorded."""
    if p is None:
        return None
    t = p.target
    out = {"kind": t.kind, "location": t.location, "model": t.model_hint, "style": t.api_style}
    if t.kind == "endpoint":
        style = t.api_style or "openai"
        out.update(auth_header=endpoint.effective_auth_header(style, None, p),
                   route_pref=p.get("deployment.route_pref_used"),
                   credentials=endpoint.credential_origin(t.location, style, key, profile=p),
                   key=hashlib.sha256(key.encode()).hexdigest() if key else None,
                   chat_reply=p.get("deployment.sampling_control") is not None)
    return out


class Session:
    def __init__(self, sid_token: str, model_id: str, settings: dict, plan_ess: dict, prof_ess: dict, path: str,
                 chat_session: str | None):
        self.token, self.model_id, self.settings = sid_token, model_id, settings
        self.plan_ess, self.prof_ess, self.path = plan_ess, prof_ess, path
        self.chat_session = chat_session            # the core's 12-hex session id (after the first reply)
        self.created = self.last = time.monotonic()
        self.used = 0
        self.turns = 0
        self.ended: str | None = None

    @property
    def remaining(self) -> int:
        return max(0, self.settings["max_requests"] - self.used)

    def expired(self, now: float) -> str | None:
        if now - self.created > TOTAL_TTL:
            return "the session is older than 60 minutes"
        if now - self.last > IDLE_TTL:
            return "the session was idle for 15 minutes"
        if self.remaining <= 0:
            return f"the session used its {self.settings['max_requests']} requests"
        return None


class ChatFlows:
    def __init__(self, runner, reads):
        self.runner, self.reads = runner, reads
        self.plans = Tokens()
        self.session: Session | None = None
        self.lock = threading.Lock()
        self.clock = time.monotonic

    # ---- shared
    @staticmethod
    def _only(body: dict, allowed: set) -> None:
        extra = sorted(str(k) for k in body if k not in allowed)
        if extra:
            raise Refusal(400, f"unexpected field(s): {', '.join(x[:40] for x in extra)}")

    def _profile(self, pid: str):
        with self.reads.lock:
            return self.reads.store.get(pid)

    def _model(self, value):
        if not isinstance(value, str) or not ID_RE.match(value):
            raise Refusal(400, "model_id must be an exact 12-hex MODEL_ID")
        p = self._profile(value)
        if p is None:
            raise Refusal(404, "not in this catalogue")
        if p.target.kind not in ("endpoint", "file"):
            raise Refusal(409, "chat works on endpoint and file profiles")
        return p

    def _stderr(self, cap) -> str:
        return clean_text(cap.err, self.runner.keys)

    def _plan(self, model_id: str, s: dict):
        args = run_args(model_id, s, max_requests=s["max_requests"], extra=["--plan-only", "--json"])
        cap = self.runner.capture(args)
        return parse_plan(cap.out), cap, args

    # ---- plan → confirm
    def plan(self, body: dict) -> dict:
        self._only(body, {"model_id", "settings"})
        p = self._model(body.get("model_id"))
        s = settings_of(body.get("settings"))
        doc, cap, args = self._plan(p.id, s)
        if doc is None:
            raise Refusal(422, "the plan could not be read; nothing was run", exit=cap.code,
                          stdout=clean_text(cap.out, self.runner.keys), stderr=self._stderr(cap))
        common = {"plan": doc, "cmdline": argv.cmdline(args), "cost": cost_text(doc), "stderr": self._stderr(cap)}
        if cap.code != 0:
            if doc.get("refused"):
                raise Refusal(409, "refused at plan time; nothing was sent", refused=doc["refused"], exit=cap.code,
                              **common)
            raise Refusal(422, "the plan could not be read; nothing was run", exit=cap.code, **common)
        tok = self.plans.issue({"model_id": p.id, "settings": s, "doc": doc,
                                "prof": profile_essentials(p, self.runner.key)})
        return {"token": tok, **common}

    def confirm(self, body: dict) -> dict:
        self._only(body, {"token"})
        tok = body.get("token")
        if not isinstance(tok, str):
            raise Refusal(400, "token must be text")
        entry = self.plans.peek(tok)
        if entry is None:
            raise Refusal(409, "token unknown, used or expired: plan again")
        doc, cap, _ = self._plan(entry["model_id"], entry["settings"])
        if doc is None or cap.code != 0:
            self.plans.drop(tok)
            raise Refusal(409, "the plan could not be made again; review it again", exit=cap.code,
                          stderr=self._stderr(cap), **({"plan": doc} if doc else {}))
        prof = profile_essentials(self._profile(entry["model_id"]), self.runner.key)
        if essentials(doc) != essentials(entry["doc"]) or prof != entry["prof"]:
            self.plans.drop(tok)
            raise Refusal(409, "the plan changed; review it again", plan=doc, cost=cost_text(doc))
        if self.plans.take(tok) is None:
            raise Refusal(409, "token unknown, used or expired: plan again")
        s = entry["settings"]
        path = os.path.join(self.runner.docdir(), f"chat-{secrets.token_hex(16)}.log")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        chat_session = None
        try:
            if s["system"]:                      # the system prompt travels in the session file, never on argv
                chat_session = secrets.token_hex(6)
                os.write(fd, self._line(chat_session, entry["model_id"], "system", s["system"]))
        finally:
            os.close(fd)
        new = Session(secrets.token_urlsafe(32), entry["model_id"], s, essentials(doc), prof, path, chat_session)
        with self.lock:
            old, self.session = self.session, new
        if old is not None:
            self._end(old, "a new session started")
        return {"session": new.token, "model_id": new.model_id, "remaining": new.remaining,
                "idle_seconds": IDLE_TTL, "total_seconds": TOTAL_TTL}

    # ---- sessions
    @staticmethod
    def _line(chat_session: str, model_id: str, role: str, text: str, **extra) -> bytes:
        e = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "session": chat_session,
             "model_id": model_id, "role": role, "text": text}
        e.update({k: v for k, v in extra.items() if v is not None})
        return (json.dumps(e, ensure_ascii=False) + "\n").encode("utf-8", "surrogatepass")

    def _end(self, sess: Session, why: str) -> None:
        with self.lock:
            if sess.ended is None:
                sess.ended = why
            if self.session is sess:
                self.session = None
        docfile.remove(sess.path)

    def _session(self, token) -> Session:
        """The open session named by `token`, or 403 (a send without a valid session)."""
        with self.lock:
            sess = self.session
        if sess is None or not isinstance(token, str) or \
                not secrets.compare_digest(token.encode(), sess.token.encode()):
            raise Refusal(403, "no open chat session with this id: start a session (plan → confirm)")
        return sess

    def stop(self, body: dict) -> dict:
        self._only(body, {"session"})
        sess = self._session(body.get("session"))
        self._end(sess, "stopped")
        return {"ended": True}

    def close(self) -> None:
        """The server's stop."""
        self.plans.clear()
        with self.lock:
            sess = self.session
        if sess is not None:
            self._end(sess, "the GUI stopped")

    @staticmethod
    def _text(v) -> str:
        if not isinstance(v, str) or not v.strip():
            raise Refusal(400, "text must be a non-empty message")
        if "\x00" in v:
            raise Refusal(400, "text must not contain NUL")
        if len(v.encode("utf-8", "replace")) > TEXT_MAX:
            raise Refusal(400, f"text must be at most {TEXT_MAX} bytes")
        return v

    def send(self, body: dict) -> dict:
        self._only(body, {"session", "text"})
        sess = self._session(body.get("session"))
        text = self._text(body.get("text"))
        why = sess.expired(self.clock())
        if why:
            self._end(sess, why)
            raise Refusal(409, f"{why}; the session ended (start a new one)", ended=why)
        now_ess = profile_essentials(self._profile(sess.model_id), self.runner.key)
        if now_ess != sess.prof_ess:
            why = "the profile changed since the confirm (location, model, style, auth, route or key)"
            self._end(sess, why)
            raise Refusal(409, f"{why}; the session ended (plan again)", ended=why)
        if self.runner.busy():
            raise Refusal(409, "a job is running (stop it or wait for it)")
        mpath = os.path.join(self.runner.docdir(), f"chat-msg-{secrets.token_hex(16)}.txt")
        fd = os.open(mpath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            data = text.encode("utf-8", "surrogatepass")
            view = memoryview(data)
            while view:
                n = os.write(fd, view)
                if n <= 0:
                    raise OSError("short write")
                view = view[n:]
        except OSError:
            os.close(fd)
            docfile.remove(mpath)
            raise Refusal(500, "the message could not be written") from None
        os.close(fd)
        remaining = sess.remaining
        args = run_args(sess.model_id, sess.settings, max_requests=remaining,
                        extra=[f"--message-file={mpath}", f"--history={sess.path}", "--json"])
        sess.last = self.clock()

        def done(job):
            docfile.remove(mpath)
            self._after(sess, job, text, remaining)
        try:
            job = self.runner.start(args, CHAT_PATH, "chat", doc=True, before_done=done)
        except Busy as exc:
            docfile.remove(mpath)
            raise Refusal(409, str(exc)) from None
        return {"job": job.id, "cmdline": job.cmdline}

    def _after(self, sess: Session, job, text: str, remaining: int) -> None:
        r = job.result
        ok = job.returncode == 0 and isinstance(r, dict) and isinstance(r.get("reply"), str) and \
            isinstance(r.get("session"), str) and SID_RE.match(r["session"])
        with self.lock:
            live = self.session is sess and sess.ended is None
            if ok:
                n = r.get("requests")
                sess.used += n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else 1
                sess.turns += 1
            else:
                sess.used += min(FAILED_TURN, remaining)
            sess.last = self.clock()
        if ok and live and sess.chat_session not in (None, r["session"]):
            job.extra["chat_error"] = "the reply named another chat session: start a new session"
            self._end(sess, "the reply named another chat session")
        elif ok and live:
            sess.chat_session = sess.chat_session or r["session"]
            try:
                with open(sess.path, "ab") as f:
                    f.write(self._line(r["session"], sess.model_id, "user", text))
                    f.write(self._line(r["session"], sess.model_id, "assistant", r["reply"],
                                       finish_reason=r.get("finish_reason")))
            except OSError:
                job.extra["chat_error"] = "the session file could not be written: start a new session"
                self._end(sess, "the session file could not be written")
        ended = sess.ended
        if live and ended is None and sess.remaining <= 0:
            self._end(sess, f"the session used its {sess.settings['max_requests']} requests")
            ended = sess.ended
        job.extra["chat"] = {"remaining": sess.remaining, "ended": ended, "turns": sess.turns}
