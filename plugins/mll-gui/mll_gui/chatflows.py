# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.8.0: the Chat tab's server side.

Consent (G2): Start = `mll chat ID --plan-only --json` with the tab's settings → a one-time token → confirm
re-plans (refused when the essentials changed) and opens a **server-side session**: an id from
`secrets.token_urlsafe(32)`, returned only in the confirm reply and accepted only in POST bodies, bound to one model
ID, the settings and the confirmed essentials. Before every send the profile is re-read in process and the
essentials recomputed; a difference ends the session (409, no subprocess). A session ends at max requests used, 15
minutes idle, 60 minutes total, Stop, a new session, or the server's stop; one session at a time.

Send (G3): the message goes to a 0600 O_EXCL file in the runner's private folder, never on a command line;
the child runs in the job slot (`mll chat ID --message-file F --history S --json --max-requests <remaining>`, stdin
/dev/null as every child), so the core's default log records the turn. The server keeps the session file S (0600,
removed when the session ends) from each run's `--json` document. Residual risk (an extension of): while a
session is open, a local process that obtains its id can send prompts with the GUI's key until it ends.

mll-gui 0.14.0: images and audio. The settings add `attach_kinds`, `audio_out`, `voice` and
`max_input_bytes`, carried by the plan and repeated by every send. Each session owns a 0700 folder
`<docdir>/chat-<32 hex>/` (the session file, `att/` for pending uploads, `audio/` for `--out-dir`), removed whole when
the session ends. A send sizes the turn before any subprocess (review M1); its files go with that turn only and are
deleted after the run. Audio replies are served by a `token_urlsafe(24)` registered only for a checked file while the
session is open (residual risk: a local process that learns an audio token can fetch that audio until the session
ends)."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import stat
import threading
import time
from datetime import datetime, timezone

import modellens.plugin_api as plugin_api
from modellens.plugin_api import endpoint

from . import argv, docfile
from .flows import Refusal, Tokens, cost_text, essentials, needs_confirm, parse_plan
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
SETTINGS = ("system", "max_tokens", "temperature", "max_requests",
            "attach_kinds", "audio_out", "voice", "max_input_bytes")        # 0.14.0: the media settings
CHAT_PATH = ["chat"]
# 0.14.0: the core's limits through plugin_api (one source)
MEDIA_KINDS = plugin_api.MEDIA_KINDS
MEDIA_MAX_FILE = plugin_api.MEDIA_MAX_FILE
MEDIA_MAX_ATTACH = plugin_api.MEDIA_MAX_ATTACH
MAX_INPUT = (1024, 8 * 1024 * 1024)
MAX_INPUT_DEFAULT = 65536                       # without kinds; 8 MiB with kinds
VOICE_RE = re.compile(r"^[a-z0-9_-]{1,32}$")    # the core's rule (media.VOICE_RE)
NAME_MAX = 255
ATT_ID_RE = re.compile(r"^[0-9a-f]{32}$")
AUDIO_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32}$")
SAVED_RE = re.compile(r"^\d{8}T\d{6}Z_[0-9a-f]{16}\.wav$")          # media.out_name's pattern (review m1)
AUDIO_MAX = 32 * 1024 * 1024                    # media.AUDIO_REPLY_MAX: the most one audio reply decodes to
FRAME_MARGIN = 4096                             # JSON framing in the size check (review M1); with files only (m3)
SPENT_NOTE = "session spent: Stop or start a new one; its audio stays until then"
ENTRY_KEYS = ("kind", "type", "bytes", "sha256")    # media.Attachment.entry()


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
    kinds = raw.get("attach_kinds")
    if kinds is None:
        kinds = []
    if not isinstance(kinds, list) or not all(isinstance(k, str) and k in MEDIA_KINDS for k in kinds) or \
            len(set(kinds)) != len(kinds):
        raise Refusal(400, f"attach_kinds must be a list of distinct kinds from: {', '.join(MEDIA_KINDS)}")
    audio_out = raw.get("audio_out")
    if audio_out is None:
        audio_out = False
    if not isinstance(audio_out, bool):
        raise Refusal(400, "audio_out must be true or false")
    voice = raw.get("voice")
    if voice in (None, ""):
        voice = None
    elif not isinstance(voice, str) or not VOICE_RE.match(voice):
        raise Refusal(400, "voice must be a-z, 0-9, _ or - (at most 32)")
    if voice is not None and not audio_out:
        raise Refusal(400, "voice needs audio_out")
    kinds_t = tuple(k for k in MEDIA_KINDS if k in kinds)
    return {"system": system, "max_tokens": _int(raw.get("max_tokens"), "max_tokens", *MAX_TOKENS),
            "temperature": None if t is None else float(t),
            "max_requests": _int(raw.get("max_requests"), "max_requests", *MAX_REQUESTS),
            "attach_kinds": kinds_t, "audio_out": audio_out, "voice": voice,
            "max_input_bytes": _int(raw.get("max_input_bytes"), "max_input_bytes", *MAX_INPUT,
                                    MAX_INPUT[1] if kinds_t else MAX_INPUT_DEFAULT)}


def _num(x) -> str:
    return repr(x) if isinstance(x, float) else str(x)


def run_args(model_id: str, s: dict, *, max_requests: int, extra: list) -> list:
    """Fixed argv templates: options as --opt=value, the model ID after `--`; the system prompt never on argv (it
    travels in the session file). 0.14.0: the media options on every plan and send (the confirmed modalities only)."""
    a = ["chat", f"--max-tokens={s['max_tokens']}", f"--max-requests={max_requests}", *extra]
    if s["temperature"] is not None:
        a.append(f"--temperature={_num(s['temperature'])}")
    a.append(f"--max-input-bytes={s['max_input_bytes']}")
    if s["attach_kinds"]:
        a.append(f"--attach-kinds={','.join(s['attach_kinds'])}")
    if s["audio_out"]:
        a.append("--audio-out")
        if s["voice"]:
            a.append(f"--voice={s['voice']}")
    return [*a, "--", model_id]


def b64_len(n: int) -> int:
    return 4 * ((n + 2) // 3)


def _write_new(path: str, data: bytes) -> None:
    """0600, O_EXCL, short writes looped; removed on failure."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            if n <= 0:
                raise OSError("short write")
            view = view[n:]
    except OSError:
        os.close(fd)
        docfile.remove(path)
        raise
    os.close(fd)


def profile_essentials(p, key: str | None) -> dict | None:
    """What a send must still match, from the stored profile in process: kind, location, served model, style,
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
                 chat_session: str | None, folder: str):
        self.token, self.model_id, self.settings = sid_token, model_id, settings
        self.plan_ess, self.prof_ess, self.path = plan_ess, prof_ess, path
        self.folder = folder                       # 0.14.0: removed whole when the session ends
        self.pending: dict[str, dict] = {}         # 0.14.0: attachment id → {name, kind, type, bytes, sha256, path}
        self.inflight: set[str] = set()            # ids named by a running send (detach 409, review m3)
        self.spent = False                         # out of requests on an audio turn (kept open)
        self.chat_session = chat_session            # the core's 12-hex session id (after the first reply)
        self.created = self.last = time.monotonic()
        self.used = 0
        self.turns = 0
        self.ended: str | None = None

    @property
    def remaining(self) -> int:
        return max(0, self.settings["max_requests"] - self.used)

    def timed_out(self, now: float) -> str | None:
        if now - self.created > TOTAL_TTL:
            return "the session is older than 60 minutes"
        if now - self.last > IDLE_TTL:
            return "the session was idle for 15 minutes"
        return None

    def expired(self, now: float) -> str | None:
        why = self.timed_out(now)
        if why:
            return why
        if self.remaining <= 0:
            return f"the session used its {self.settings['max_requests']} requests"
        return None


class ChatFlows:
    def __init__(self, runner, reads):
        self.runner, self.reads = runner, reads
        self.plans = Tokens()
        self.session: Session | None = None
        self.audio: dict[str, dict] = {}            # 0.14.0: audio token → {session, path, name, bytes, sha256}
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
        self._only(body, {"model_id", "settings", "skip_plan"})
        skip = body.get("skip_plan", False)
        if not isinstance(skip, bool):
            raise Refusal(400, "skip_plan must be true or false")
        out = self._plan_one(body)
        if not skip:
            return out
        with self.lock:
            open_now = self.session is not None
        if open_now:                             # review m3: its confirm would end the open conversation
            return {**out, "ran": False, "stopped": "a chat session is open: Start chat ends it, so press it yourself"}
        why = needs_confirm(out.get("plan"))     # 0.39.1: core 0.60.0's plan says the run sends the key or can cost
        if why:
            return {**out, "ran": False, "stopped": why}
        try:                                     # 0.26.0: Plan first off: the same confirm, in one call
            done = self.confirm({"token": out["token"]})
        except Refusal as exc:
            kept = out if self.plans.peek(out["token"]) is not None else {k: v for k, v in out.items() if k != "token"}
            return {**kept, "ran": False, "stopped": exc.error}
        return {**out, **done, "ran": True}

    def _plan_one(self, body: dict) -> dict:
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
        folder = os.path.join(self.runner.docdir(), f"chat-{secrets.token_hex(16)}")
        os.mkdir(folder, 0o700)                     # 0.14.0: the session's own folder (file, att/, audio/)
        for sub in ("att", "audio"):
            os.mkdir(os.path.join(folder, sub), 0o700)
        path = os.path.join(folder, "session.log")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        chat_session = None
        try:
            if s["system"]:                      # the system prompt travels in the session file, never on argv
                chat_session = secrets.token_hex(6)
                os.write(fd, self._line(chat_session, entry["model_id"], "system", s["system"]))
        finally:
            os.close(fd)
        new = Session(secrets.token_urlsafe(32), entry["model_id"], s, essentials(doc), prof, path, chat_session,
                      folder)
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
            for tok in [t for t, a in self.audio.items() if a["session"] is sess]:
                del self.audio[tok]
            sess.pending.clear()
        docfile.remove(sess.path)
        shutil.rmtree(sess.folder, ignore_errors=True)      # 0.14.0: pending files and audio go with it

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

    def _check_open(self, sess: Session) -> None:
        """Expired = ended (409). A spent session  is refused (409) but kept, with its audio, until
        Stop, a new session, the expiry or the GUI's stop."""
        now = self.clock()
        why = sess.timed_out(now) if sess.spent else sess.expired(now)
        if why:
            self._end(sess, why)
            raise Refusal(409, f"{why}; the session ended (start a new one)", ended=why)
        if sess.spent:
            raise Refusal(409, SPENT_NOTE, spent=True)

    def _live(self, token) -> Session:
        """The open session named by `token`, ended (409) when it has expired."""
        sess = self._session(token)
        self._check_open(sess)
        return sess

    @staticmethod
    def _pending_input(sess: Session) -> int:
        return sum(b64_len(a["bytes"]) for a in sess.pending.values())

    # ---- 0.14.0 attachments
    def attach(self, body: dict) -> dict:
        self._only(body, {"session", "name", "base64"})
        sess = self._live(body.get("session"))          # the session first (403 without one)
        name = body.get("name")
        if not isinstance(name, str) or not name or len(name) > NAME_MAX or any(c in name for c in "\x00\r\n/"):
            raise Refusal(400, f"name must be a file name of 1 to {NAME_MAX} characters without NUL, CR, LF or /")
        b64 = body.get("base64")
        if not isinstance(b64, str):
            raise Refusal(400, "base64 must be text")
        if len(b64) > b64_len(MEDIA_MAX_FILE):
            raise Refusal(413, f"the file is over {MEDIA_MAX_FILE} bytes")
        try:
            data = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            raise Refusal(400, "base64 is not valid base64") from None
        if len(data) > MEDIA_MAX_FILE:
            raise Refusal(413, f"the file is over {MEDIA_MAX_FILE} bytes")
        kind = plugin_api.media_sniff(data)
        if kind is None:
            raise Refusal(415, "not a supported image/audio file (png, jpeg, webp, gif, wav, mp3, flac, ogg)")
        if kind["kind"] not in sess.settings["attach_kinds"]:
            raise Refusal(409, f"{kind['kind']} was not declared for this session (plan a new one with that kind)")
        with self.lock:
            if self.session is not sess or sess.ended is not None:
                raise Refusal(403, "no open chat session with this id: start a session (plan → confirm)")
            if len(sess.pending) >= MEDIA_MAX_ATTACH:
                raise Refusal(409, f"at most {MEDIA_MAX_ATTACH} files per message; not added")
            att_id = secrets.token_hex(16)
            path = os.path.join(sess.folder, "att", f"att-{secrets.token_hex(8)}{kind['ext']}")
            try:
                _write_new(path, data)
            except OSError:
                raise Refusal(500, "the file could not be written") from None
            entry = {"name": name, "kind": kind["kind"], "type": kind["type"], "bytes": len(data),
                     "sha256": hashlib.sha256(data).hexdigest(), "path": path}
            sess.pending[att_id] = entry
            sess.last = self.clock()
            pending, pend_bytes = len(sess.pending), self._pending_input(sess)
        return {"id": att_id, **{k: entry[k] for k in ("name", "kind", "type", "bytes", "sha256")},
                "pending": pending, "pending_input_bytes": pend_bytes,
                "max_input_bytes": sess.settings["max_input_bytes"]}

    def detach(self, body: dict) -> dict:
        self._only(body, {"session", "id"})
        sess = self._session(body.get("session"))
        att_id = body.get("id")
        if not isinstance(att_id, str) or not ATT_ID_RE.match(att_id):
            raise Refusal(400, "id must be an attachment id")
        with self.lock:
            if att_id in sess.inflight:
                raise Refusal(409, "this file is being sent: wait for the reply")
            entry = sess.pending.pop(att_id, None)
            if entry is None:
                raise Refusal(404, "no such pending file in this session")
            pending, pend_bytes = len(sess.pending), self._pending_input(sess)
        docfile.remove(entry["path"])
        return {"detached": att_id, "pending": pending, "pending_input_bytes": pend_bytes}

    def _turn_size(self, sess: Session, text: str, ids: list) -> int:
        """Review M1: the turn's input as the core counts it, never less: base64 of the files, the text as JSON
        (UTF-8), the session file's bytes (the replayed history, over-counted) and a margin for the JSON framing."""
        try:
            hist = os.path.getsize(sess.path)
        except OSError:
            hist = 0
        files = sum(b64_len(sess.pending[i]["bytes"]) for i in ids)
        margin = FRAME_MARGIN if ids else 0          # m3: the log's line overhead already over-counts text framing
        return files + len(json.dumps(text, ensure_ascii=False).encode("utf-8", "surrogatepass")) + hist + margin

    def send(self, body: dict) -> dict:
        self._only(body, {"session", "text", "attachments"})
        sess = self._session(body.get("session"))
        text = self._text(body.get("text"))
        ids = body.get("attachments")
        if ids is None:
            ids = []
        if not isinstance(ids, list) or len(ids) > MEDIA_MAX_ATTACH or \
                not all(isinstance(i, str) and ATT_ID_RE.match(i) for i in ids) or len(set(ids)) != len(ids):
            raise Refusal(400, f"attachments must be a list of at most {MEDIA_MAX_ATTACH} distinct attachment ids")
        self._check_open(sess)
        now_ess = profile_essentials(self._profile(sess.model_id), self.runner.key)
        if now_ess != sess.prof_ess:
            why = "the profile changed since the confirm (location, model, style, auth, route or key)"
            self._end(sess, why)
            raise Refusal(409, f"{why}; the session ended (plan again)", ended=why)
        if self.runner.busy():
            raise Refusal(409, "a job is running (stop it or wait for it)")
        with self.lock:
            if self.session is not sess or sess.ended is not None:      # m2: a Stop meanwhile
                raise Refusal(403, "no open chat session with this id: start a session (plan → confirm)")
            for i in ids:
                if i in sess.inflight:
                    raise Refusal(409, "a file is already being sent: wait for the reply")
                if i not in sess.pending:
                    raise Refusal(404, "no such pending file in this session (attach it again)")
            need = self._turn_size(sess, text, ids)
            most = sess.settings["max_input_bytes"]
            if need > most:
                raise Refusal(409, f"over max input bytes {most} (needs {need}); nothing was sent, the files are kept",
                              needs=need, max_input_bytes=most)
            sess.inflight.update(ids)
            files = [sess.pending[i] for i in ids]
        mpath = os.path.join(self.runner.docdir(), f"chat-msg-{secrets.token_hex(16)}.txt")
        try:
            _write_new(mpath, text.encode("utf-8", "surrogatepass"))
        except OSError:
            with self.lock:
                sess.inflight.difference_update(ids)
            raise Refusal(500, "the message could not be written") from None
        remaining = sess.remaining
        extra = [f"--message-file={mpath}", f"--history={sess.path}", "--json",
                 *(f"--attach={a['path']}" for a in files)]
        if sess.settings["audio_out"]:
            extra.append(f"--out-dir={os.path.join(sess.folder, 'audio')}")
        args = run_args(sess.model_id, sess.settings, max_requests=remaining, extra=extra)
        sess.last = self.clock()
        entries = [{k: a[k] for k in ENTRY_KEYS} for a in files]

        def done(job):
            docfile.remove(mpath)
            with self.lock:                     # an attachment goes with one turn, whatever the outcome
                for i in ids:
                    sess.inflight.discard(i)
                    a = sess.pending.pop(i, None)
                    if a is not None:
                        docfile.remove(a["path"])
            self._after(sess, job, text, remaining, entries)
        try:
            job = self.runner.start(args, CHAT_PATH, "chat", doc=True, before_done=done)
        except Busy as exc:
            docfile.remove(mpath)
            with self.lock:
                sess.inflight.difference_update(ids)
            raise Refusal(409, str(exc)) from None
        return {"job": job.id, "cmdline": job.cmdline}

    @staticmethod
    def _reply_media(r: dict) -> list[dict]:
        out = []
        for m in r.get("media") or []:
            if isinstance(m, dict) and m.get("kind") == "audio" and isinstance(m.get("bytes"), int) and \
                    isinstance(m.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", m["sha256"]):
                out.append(m)
        return out

    def _audio_file(self, sess: Session, m: dict) -> dict | None:
        """Review m1: a `saved` value names a checked file in the session's audio folder, else None (no token)."""
        name = m.get("saved")
        if not isinstance(name, str) or not SAVED_RE.match(name) or name[17:33] != m["sha256"][:16]:
            return None
        folder = os.path.join(sess.folder, "audio")
        path = os.path.join(folder, name)
        try:
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode) or info.st_size > AUDIO_MAX:
                return None
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as f:
                if not os.path.samestat(os.fstat(f.fileno()), info):
                    return None
                data = f.read(AUDIO_MAX + 1)
        except OSError:
            return None
        got = plugin_api.media_sniff(data)
        if got is None or got["type"] != "audio/wav" or len(data) > AUDIO_MAX or \
                hashlib.sha256(data).hexdigest() != m["sha256"]:
            return None
        return {"path": path, "name": name, "bytes": len(data), "sha256": m["sha256"]}

    def _after(self, sess: Session, job, text: str, remaining: int, entries=()) -> None:
        r = job.result
        # review m2: a document with a reply and session is an answered turn, at exit 1 too (a failed audio save)
        ok = job.returncode in (0, 1) and isinstance(r, dict) and isinstance(r.get("reply"), str) and \
            isinstance(r.get("session"), str) and SID_RE.match(r["session"])
        if ok and job.returncode == 1:
            job.extra["chat_error"] = job.failure("answered, but the run exited 1")
        reply_media = self._reply_media(r) if ok else []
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
                    f.write(self._line(r["session"], sess.model_id, "user", text, media=list(entries) or None))
                    f.write(self._line(r["session"], sess.model_id, "assistant", r["reply"],
                                       finish_reason=r.get("finish_reason"),
                                       media=[{k: m[k] for k in ENTRY_KEYS if k in m} for m in reply_media] or None))
            except OSError:
                job.extra["chat_error"] = "the session file could not be written: start a new session"
                self._end(sess, "the session file could not be written")
        audio = []
        if ok and sess.settings["audio_out"]:
            for m in reply_media:
                f = self._audio_file(sess, m)
                if f is None:
                    continue
                with self.lock:
                    if self.session is not sess or sess.ended is not None:      # a token only while open
                        break
                    tok = secrets.token_urlsafe(24)
                    self.audio[tok] = {"session": sess, **f}
                audio.append({"token": tok, "bytes": f["bytes"], "sha256": f["sha256"], "name": f["name"]})
        ended = sess.ended
        spent = None
        if live and ended is None and sess.remaining <= 0:
            if audio:                           # keep this turn's audio playable until Stop/expiry
                sess.spent = True
                spent = SPENT_NOTE
            else:
                self._end(sess, f"the session used its {sess.settings['max_requests']} requests")
                ended = sess.ended
        job.extra["chat"] = {"remaining": sess.remaining, "ended": ended, "turns": sess.turns, "audio": audio,
                             "spent": spent}

    def audio_file(self, token: str) -> dict | None:
        """GET /api/chat/audio/<token>: the registered file while its session is open, else None (404)."""
        if not isinstance(token, str) or not AUDIO_TOKEN_RE.match(token):
            return None
        with self.lock:
            a = self.audio.get(token)
            if a is None or self.session is not a["session"] or a["session"].ended is not None:
                return None
            a = dict(a)
        why = a["session"].timed_out(self.clock())      # a spent session's audio goes at the expiry too
        if why:
            self._end(a["session"], why)
            return None
        return a
