# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.36.0: `mll chat`, a conversation with the selected model.

Nothing goes into the catalogue, profiles, history or a ledger. A transcript is written by default to
`$MODELLENS_HOME/chat/history_<UTC YYYYMMDD>_<MODEL_ID>.log` (folder 0700, file 0600, appended, raw full text: the
owner's choice, never scrubbed); `--outfile FILE` writes there instead, `--no-log` writes none.

Every request's input (system + earlier turns + the new text) is bounded by `max_input_bytes`, measured as the UTF-8
length of the JSON-serialised system + messages (per-message framing counts). The plan's one
stage carries a placeholder of exactly that many ASCII bytes (never user text: `PlannedStage.prompts` keeps its
contract), so a cost plugin's per-request input bound is a true upper bound.

v0.39.0: `--attach FILE` (the first message), `--attach-kinds` (what `/attach` may queue in the
loop), `--audio-out [--voice] [--out-dir]`. An attachment goes with its own turn only; the kept history and a
`--history` replay carry a note line instead (`media.note`). The input ceiling counts the JSON as sent (base64
included). Nothing of a file's bytes reaches the log, the screen or the store.
"""
from __future__ import annotations

import json
import os
import re
import secrets as _secrets
import stat as st
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_TOKENS_DEFAULT, MAX_TOKENS_MAX = 1024, 32768
MAX_REQUESTS_DEFAULT, MAX_REQUESTS_MAX = 50, 1000
MAX_INPUT_DEFAULT, MAX_INPUT_MIN, MAX_INPUT_MAX = 65536, 1024, 8 * 1024 * 1024   # v0.39.0 (C5): 8 MiB for files
MESSAGE_FILE_MAX = 60 * 1024          # --message-file: the GUI's way to pass a prompt, never on argv
HISTORY_MAX_TURNS = 1000              # user + assistant messages read from --history
HISTORY_FILE_MAX = 64 * 1024 * 1024   # a log line carries more than its text; the input ceiling is checked after
STDIN_MAX = 4 * 1024 * 1024 + 1        # v0.39.0: decoupled from MAX_INPUT_MAX
ROLES = ("system", "user", "assistant", "error")
SESSION_RE = re.compile(r"[0-9a-f]{12}")
MODEL_ID_RE = re.compile(r"[0-9a-f]{12}")
STAGE = "chat"
NO_CHAT_REPLY = "no chat reply recorded for this profile; run `mll probe` first"
LOCAL_NEEDS_HF = "local chat needs a Hugging Face model folder (config.json + weights)"
# v0.52.1: an error turn's line. Every http(s):// run of a provider message becomes its host (+ "/…" when
# anything followed), so no link or query token is echoed; linear (two adjacent classes, no nesting; 8 MiB timing test)
URL_RUN_RE = re.compile(r"https?://([^\s/?#\"'<>]*)([^\s\"'<>]*)", re.IGNORECASE)
RATE_LIMIT_RE = re.compile(r"rate[ -]?limit", re.IGNORECASE)
ERROR_CUT = 200
NEEDS_KEY_HINT = "probe its URL with MODELLENS_API_KEY set to use one"


class ChatRefused(Exception):
    """The command cannot run (exit 1): an unsupported profile, a refused log path, a turn over the input ceiling."""


class ChatUsage(Exception):
    """A usage error (exit 2): a malformed --history or --message-file."""


def new_session() -> str:
    return _secrets.token_hex(6)


def _utf8(text: str) -> bytes:
    return text.encode("utf-8", "surrogatepass")


def input_bytes(system: str | None, messages: list[dict], attachments=(), style: str = "openai") -> int:
    """The measure `--max-input-bytes` bounds: the UTF-8 length of the JSON-serialised system + messages. v0.39.0
    (C5): with `attachments` the last message is counted as the content parts it is sent as (base64 included)."""
    msgs = [{"role": m["role"], "content": m["content"]} for m in messages]
    if attachments:
        from . import media
        msgs[-1] = {"role": msgs[-1]["role"], "content": media.parts(msgs[-1]["content"], attachments, style)}
    doc: dict[str, Any] = {"messages": msgs}
    if system:
        doc = {"system": system, **doc}
    return len(_utf8(json.dumps(doc, ensure_ascii=False, separators=(",", ":"))))


def placeholder(max_input: int) -> str:
    """The plan's stand-in for every request's input: exactly `max_input` ASCII bytes (no user text)."""
    return "x" * int(max_input)


# ---------------------------------------------------------------- inputs
def read_message_file(path: str) -> str:
    try:
        with open(path, "rb") as f:
            data = f.read(MESSAGE_FILE_MAX + 1)
    except OSError as exc:
        raise ChatUsage(f"--message-file: cannot read it: {exc.strerror or exc}") from None
    if len(data) > MESSAGE_FILE_MAX:
        raise ChatUsage(f"--message-file: over {MESSAGE_FILE_MAX} bytes")
    if b"\x00" in data:
        raise ChatUsage("--message-file: contains a NUL byte")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ChatUsage("--message-file: not UTF-8") from None


@dataclass
class History:
    session: str | None = None
    system: str | None = None
    messages: list[dict] = field(default_factory=list)


def read_history(path: str, max_input: int) -> History:
    """`--history FILE` (C7): the user/assistant/system lines of one session (a user line followed by an error line,
    or by nothing, is a dropped turn). Raises ChatUsage when the file is malformed, mixes sessions, has more than
    HISTORY_MAX_TURNS messages or is over the input ceiling."""
    try:
        with open(path, "rb") as f:
            data = f.read(HISTORY_FILE_MAX + 1)
    except OSError as exc:
        raise ChatUsage(f"--history: cannot read it: {exc.strerror or exc}") from None
    if len(data) > HISTORY_FILE_MAX:
        raise ChatUsage(f"--history: over {HISTORY_FILE_MAX} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ChatUsage("--history: not UTF-8") from None
    h = History()
    pending: str | None = None
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            e = json.loads(line)
        except ValueError:
            raise ChatUsage(f"--history line {n}: not JSON") from None
        if not isinstance(e, dict) or e.get("role") not in ROLES or not isinstance(e.get("text"), str) \
                or not isinstance(e.get("session"), str) or not SESSION_RE.fullmatch(e["session"]):
            raise ChatUsage(f"--history line {n}: not a chat log line (role, text, session)")
        if h.session is None:
            h.session = e["session"]
        elif e["session"] != h.session:
            raise ChatUsage(f"--history line {n}: a second session ({e['session']}); one session per file")
        role = e["role"]
        if role == "system":
            if pending is not None:
                raise ChatUsage(f"--history line {n}: a system line inside a turn")
            h.system = e["text"] or None
        elif role == "user":
            pending = e["text"]          # a user line not followed by a reply is a dropped turn
            if "media" in e:             # v0.39.0 (C4, C10): an attachment is never resent, a note line instead
                from .media import with_notes
                if not isinstance(e["media"], list) or not all(isinstance(x, dict) for x in e["media"]):
                    raise ChatUsage(f"--history line {n}: `media` is not a list of objects")
                pending = with_notes(pending, e["media"])
        elif role == "error":
            pending = None
        else:
            if pending is None:
                raise ChatUsage(f"--history line {n}: an assistant line without its user line")
            h.messages += [{"role": "user", "content": pending}, {"role": "assistant", "content": e["text"]}]
            pending = None
        if len(h.messages) > HISTORY_MAX_TURNS:
            raise ChatUsage(f"--history: more than {HISTORY_MAX_TURNS} messages")
    return h


# ---------------------------------------------------------------- the log (C6)
def home_path() -> Path:
    """`$MODELLENS_HOME`, else ~/.modellens; never created here."""
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser()


def chat_dir() -> Path:
    return home_path() / "chat"


def default_log_path(model_id: str, now: datetime | None = None) -> Path:
    if not MODEL_ID_RE.fullmatch(model_id):         # a file name built from it: exact profile IDs only
        raise ChatRefused("the default chat log needs an exact 12-hex MODEL_ID")
    now = now or datetime.now(timezone.utc)
    return chat_dir() / f"history_{now.strftime('%Y%m%d')}_{model_id}.log"


def _file_id(p) -> tuple | None:
    try:
        s = os.stat(p)
    except OSError:
        return None
    return s.st_dev, s.st_ino


def _ancestor_ids(folder: Path, *, resolve: bool) -> set:
    """(st_dev, st_ino) of `folder` and every folder above it that exists: as written (each prefix followed) or
    resolved (realpath). Identity, not names: a case variant on APFS or a symlinked prefix names the same folder."""
    p = Path(os.path.realpath(folder) if resolve else os.path.abspath(folder))
    return {i for q in (p, *p.parents) if (i := _file_id(q)) is not None}


class ChatLog:
    """Appends one JSON object per line. Checks (as `cli.write_export` where they apply): never a symlinked final
    component, never a directory or other non-regular file, never the open catalogue or its sidecars (file identity),
    created 0600 with O_EXCL, else appended to a regular file that is 0600; the chat folder is created 0700 only when
    the first entry is written and refused if it is a symlink; an --outfile inside the home is refused outside
    `chat/`."""

    def __init__(self, path: Path, *, default: bool, db_path: str | None = None):
        self.path, self.default, self.db_path = Path(path), default, db_path
        self.written = 0

    @classmethod
    def for_run(cls, model_id: str, outfile: str | None, no_log: bool, db_path: str | None) -> "ChatLog | None":
        if no_log:
            return None
        if outfile is not None:
            return cls(Path(outfile), default=False, db_path=db_path)
        return cls(default_log_path(model_id), default=True, db_path=db_path)

    def _shown(self) -> str:
        from .detectors.endpoint import escape_control
        return escape_control(str(self.path))

    def check(self) -> None:
        """Every check that does not create anything (before the plan, and again before each write)."""
        from .cli import _is_catalogue
        shown = self._shown()
        if not self.path.name or str(self.path).endswith(os.sep):
            raise ChatRefused(f"chat log {shown} is not a file name; nothing written")
        if _is_catalogue(self.path, self.db_path):
            raise ChatRefused(f"chat log {shown} is the open catalogue database (or one of its files); nothing written")
        home = home_path()
        cdir = chat_dir()
        try:
            cinfo = os.lstat(cdir)
        except FileNotFoundError:
            cinfo = None
        except OSError as exc:
            raise ChatRefused(f"cannot check {cdir}: {exc.strerror}") from None
        chat_bad = None
        if cinfo is not None and st.S_ISLNK(cinfo.st_mode):
            chat_bad = f"the chat folder {cdir} is a symlink; nothing written"
        elif cinfo is not None and not st.S_ISDIR(cinfo.st_mode):
            chat_bad = f"the chat folder {cdir} is not a folder; nothing written"
        if self.default and chat_bad:
            raise ChatRefused(chat_bad)
        if not self.default:
            # by file identity (APFS is case-insensitive; symlinks either way), never strings
            seen = _ancestor_ids(self.path.parent, resolve=False) | _ancestor_ids(self.path.parent, resolve=True)
            home_id = _file_id(home)
            if home_id is not None and home_id in seen:
                if chat_bad:
                    raise ChatRefused(chat_bad)
                chat_id = _file_id(cdir)
                if chat_id is None or chat_id not in _ancestor_ids(self.path.parent, resolve=True):
                    raise ChatRefused(f"--outfile {shown} is inside the ModelLens home but not in its chat/ folder; "
                                      "nothing written")
        try:
            info = os.lstat(self.path)
        except FileNotFoundError:
            if not self.default and not self.path.parent.is_dir():
                raise ChatRefused(f"folder {self.path.parent} does not exist; nothing written") from None
            return
        except OSError as exc:
            raise ChatRefused(f"cannot check {shown}: {exc.strerror}") from None
        if st.S_ISLNK(info.st_mode):
            raise ChatRefused(f"chat log {shown} is a symlink; nothing written")
        if st.S_ISDIR(info.st_mode):
            raise ChatRefused(f"chat log {shown} is a directory; nothing written")
        if not st.S_ISREG(info.st_mode):
            raise ChatRefused(f"chat log {shown} is not a regular file; nothing written")
        if st.S_IMODE(info.st_mode) != 0o600:
            raise ChatRefused(f"chat log {shown} exists with mode {oct(st.S_IMODE(info.st_mode))}, not 0600; "
                              "nothing written")

    def write(self, entries: list[dict]) -> None:
        self.check()
        if self.default:
            home = home_path()
            home.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                os.mkdir(chat_dir(), 0o700)
            except FileExistsError:
                pass
            self.check()                     # the folder again, now that it exists (a symlink is refused)
            info = os.lstat(chat_dir())      # an existing folder wider than 0700 is tightened
            if st.S_ISDIR(info.st_mode) and st.S_IMODE(info.st_mode) & 0o077:
                os.chmod(chat_dir(), 0o700, follow_symlinks=False)
        flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self.path, flags | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            fd = os.open(self.path, flags)
            info = os.fstat(fd)
            if not st.S_ISREG(info.st_mode) or st.S_IMODE(info.st_mode) != 0o600:
                os.close(fd)
                raise ChatRefused(f"chat log {self._shown()} is not a 0600 regular file; nothing written")
        try:
            data = b"".join(_utf8(json.dumps(e, ensure_ascii=False)) + b"\n" for e in entries)
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
        finally:
            os.close(fd)
        self.written += len(entries)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ---------------------------------------------------------------- error lines (v0.52.1)
def reduce_urls(text: str) -> str:
    """Every http(s):// run reduced to its host (user info dropped, port kept), "/…" when a path/query followed."""
    def one(m: re.Match) -> str:
        return m.group(1).rsplit("@", 1)[-1] + ("/…" if m.group(2) else "")
    return URL_RUN_RE.sub(one, text)


def error_line(status: int, raw: Any, headers: Any, host: str, key_sent: bool, keys) -> str:
    """The screen (and log) line of a failed chat reply. Order: scrub whole → reduce URLs → escape →
    cut. A 429, or a 4xx/5xx whose message says "rate limit", is a rate limit (+ a valid Retry-After); a 401/403 says
    whether the key was refused or none was sent (`key_sent` = the client's own key after K1); otherwise `HTTP N`."""
    from .detectors import endpoint as ep
    from .secrets import scrub
    msg = scrub(ep.error_message(raw) or "", list(keys))
    rate = status == 429 or (status >= 400 and RATE_LIMIT_RE.search(msg) is not None)
    msg = ep.escape_control(reduce_urls(msg))[:ERROR_CUT]
    h = ep.escape_control(scrub(str(host or ""), list(keys)))[:120]
    if rate:
        head = f"Rate limited by {h} (HTTP {status}): try again later"
        secs = ep.retry_after_seconds(headers)
        if secs is not None:
            head += f" (Retry-After: {int(round(secs))} s)"
    elif status in (401, 403):
        head = (f"{h} refused the key (HTTP {status})" if key_sent else
                f"{h} needs a key (HTTP {status}): {NEEDS_KEY_HINT}")
    else:
        head = f"HTTP {status}"
    return head + (f": {msg}" if msg else "")


# ---------------------------------------------------------------- engines
@dataclass
class Reply:
    ok: bool
    text: str = ""
    finish_reason: str | None = None
    status: int | None = None
    error: str = ""
    audio: bytes | None = field(default=None, repr=False)     # v0.39.0 (C6): a decoded wav reply


class EndpointEngine:
    kind = "endpoint"

    def __init__(self, client, max_tokens: int, temperature: float | None, voice: str | None = None):
        self.client, self.max_tokens, self.temperature, self.voice = client, max_tokens, temperature, voice

    def reply(self, system: str | None, messages: list[dict], attachments=()) -> Reply:
        from . import media
        from .detectors import endpoint as ep
        r = self.client.converse(messages, system=system, max_tokens=self.max_tokens, temperature=self.temperature,
                                 attachments=attachments, audio_voice=self.voice)
        if (r.status >= 400 and not r.blocked) or 300 <= r.status < 400:
            from urllib.parse import urlsplit       # scrub whole (the key in use), escape, then cut
            keys = [self.client.api_key, os.environ.get("MODELLENS_API_KEY")]
            try:
                host = urlsplit(self.client.base_url).hostname or ""
            except ValueError:
                host = ""
            return Reply(False, status=r.status, error=error_line(r.status, r.raw, r.headers, host,
                                                                  bool(self.client.api_key), keys))
        if ep.truncated(r.raw):                     # v0.39.0: a cut reply is an error turn, never empty text
            cap = media.AUDIO_TRANSPORT_MAX if self.voice is not None else ep.MAX_LISTING_BYTES
            return Reply(False, status=r.status, error=f"HTTP {r.status}: the reply is over the {cap}-byte read cap; "
                                                       "not read")
        text, audio_raw = r.text or "", None
        if self.voice is not None:
            audio, transcript = media.reply_audio(r.raw)
            if audio is not None:
                try:
                    audio_raw = media.decode_audio(audio)
                except ValueError as exc:
                    return Reply(False, status=r.status, error=f"HTTP {r.status}: audio reply not usable: {exc}")
                text = transcript if transcript is not None else text
        return Reply(True, text, "content_filter" if r.blocked else r.finish_reason, r.status, audio=audio_raw)


class LocalEngine:
    kind = "local"

    def __init__(self, model_path: str, max_tokens: int, temperature: float | None):
        self.model_path, self.max_tokens, self.temperature = model_path, max_tokens, temperature

    def reply(self, system: str | None, messages: list[dict]) -> Reply:
        from . import procs
        msgs = ([{"role": "system", "content": system}] if system else []) + [
            {"role": m["role"], "content": m["content"]} for m in messages]
        try:
            res = procs.run_worker("hf_generate", {
                "model_path": self.model_path, "messages": msgs, "max_new_tokens": self.max_tokens,
                "temperature": float(self.temperature or 0.0)}, procs.Context())
        except Exception as exc:  # noqa: BLE001 — the worker's failure is one line, never a traceback
            return Reply(False, error=f"local generation failed: {type(exc).__name__}: {str(exc)[:200]}")
        gens = res.get("generations") or []
        if not gens:
            return Reply(False, error="local generation returned nothing")
        return Reply(True, str(gens[0].get("text") or ""), gens[0].get("finish_reason"))


# ---------------------------------------------------------------- the session
@dataclass
class Turn:
    kind: str                     # ok | error | too_big | cap
    text: str = ""
    finish_reason: str | None = None
    status: int | None = None
    media: list = field(default_factory=list)     # v0.39.0 (C6): the reply's media ({kind, type, bytes, sha256, saved})
    save_error: str | None = None                 # an --out-dir write that failed (the reply is still shown)


class ChatSession:
    """One conversation: the history sent with every turn, the log, the request cap. Never touches the store."""

    def __init__(self, model_id: str, engine, *, system: str | None, max_input: int, max_requests: int,
                 log: ChatLog | None, history: History | None = None, plan=None, key: str | None = None,
                 style: str = "openai", declared=(), out_dir: str | None = None, db_path: str | None = None):
        self.model_id, self.engine, self.max_input, self.max_requests = model_id, engine, max_input, max_requests
        self.log, self.plan, self.key = log, plan, key
        # v0.39.0: the kinds `/attach` may queue (C1), the files queued for the next message, where audio goes (C6)
        self.style, self.declared, self.out_dir, self.db_path = style, tuple(declared), out_dir, db_path
        self.queue: list = []
        self.notes: list[str] = []
        history = history or History()
        self.session = history.session or new_session()
        self.system = system if system is not None else history.system
        self.messages: list[dict] = list(history.messages)
        # a system line is logged once per session: when the session starts here, or when it differs from the file's
        self._system_logged = bool(history.messages) and self.system == history.system
        self.log_errors: list[str] = []

    @property
    def client(self):
        return getattr(self.engine, "client", None)

    @property
    def requests(self) -> int:
        c = self.client
        return c.http_requests if c is not None else 0

    def capped(self) -> bool:
        c = self.client
        return c is not None and c.budget_used >= self.max_requests

    def reset(self) -> None:
        self.session = new_session()
        self.messages = []
        self._system_logged = False
        self.queue = []

    def size(self, text: str, attachments=()) -> int:
        return input_bytes(self.system, self.messages + [{"role": "user", "content": text}], attachments, self.style)

    def fits(self, text: str, attachments=()) -> bool:
        return self.size(text, attachments) <= self.max_input

    def too_big(self, text: str, attachments=()) -> str:
        need = self.size(text, attachments)
        most = f" (the most is {MAX_INPUT_MAX})" if need > MAX_INPUT_MAX else ""
        return (f"this turn is {need} bytes with the conversation so far, over --max-input-bytes {self.max_input}; "
                f"nothing was sent (it needs --max-input-bytes {need}{most})")

    def attach(self, path: str) -> str:
        """`/attach FILE` (C1): queue one file for the next message, read and checked now; only a kind the
        session declared (`--attach-kinds` or an `--attach` file). Raises ChatRefused or media.MediaUsage."""
        from . import media
        if len(self.queue) >= media.MAX_ATTACH:
            raise ChatRefused(f"at most {media.MAX_ATTACH} attachments per message; not queued")
        a = media.read(path, db_path=self.db_path)
        if a.kind not in self.declared:
            raise ChatRefused(f"{a.kind} attachments were not declared for this session (start it with --attach-kinds "
                              f"{a.kind}); not queued, nothing sent")
        self.queue.append(a)
        return f"queued {a.name} ({a.type}, {a.size} bytes) for the next message"

    def _entry(self, role: str, text: str, **extra) -> dict:
        e = {"ts": _now(), "session": self.session, "model_id": self.model_id, "role": role, "text": text}
        e.update({k: v for k, v in extra.items() if v is not None})
        return e

    def _log(self, entries: list[dict]) -> None:
        if self.log is None:
            return
        if self.system and not self._system_logged:
            entries = [self._entry("system", self.system)] + entries
        try:
            self.log.write(entries)
            self._system_logged = self._system_logged or bool(self.system)
        except (ChatRefused, OSError) as exc:
            msg = str(exc) if isinstance(exc, ChatRefused) else f"cannot write the chat log: {exc.strerror or exc}"
            self.log_errors.append(msg)

    def turn(self, text: str, attachments=()) -> Turn:
        """One user turn. KeyboardInterrupt propagates: a cut turn is neither logged nor kept. v0.39.0: the
        attachments go with this turn only; the kept history gets their note lines (C4)."""
        from . import media
        from .detectors.endpoint import RequestBudget
        atts = list(attachments)
        if not self.fits(text, atts):
            return Turn("too_big", self.too_big(text, atts))
        if self.capped():
            return Turn("cap", f"request cap reached ({self.max_requests} requests); nothing more is sent")
        msgs = self.messages + [{"role": "user", "content": text}]
        sent = [a.entry() for a in atts]
        try:
            r = self.engine.reply(self.system, msgs, atts) if atts else self.engine.reply(self.system, msgs)
        except RequestBudget:
            return Turn("cap", f"request cap reached ({self.max_requests} requests); this turn was not answered")
        user = self._entry("user", text, media=sent or None)
        if not r.ok:
            self._log([user, self._entry("error", r.error, status=r.status)])
            return Turn("error", r.error, status=r.status)
        out, save_error = [], None
        if getattr(r, "audio", None) is not None:   # C6: reported; written only to --out-dir
            import hashlib
            e = {"kind": "audio", "type": "audio/wav", "bytes": len(r.audio),
                 "sha256": hashlib.sha256(r.audio).hexdigest(), "saved": None}
            if self.out_dir is not None:
                e["saved"], save_error = self._save(r.audio)
            out.append(e)
        self.messages = msgs[:-1] + [{"role": "user", "content": media.with_notes(text, sent)},
                                     {"role": "assistant", "content": r.text}]
        logged = [{k: v for k, v in e.items() if k != "saved" or v is not None} for e in out]
        self._log([user, self._entry("assistant", r.text, finish_reason=r.finish_reason, media=logged or None)])
        return Turn("ok", r.text, r.finish_reason, r.status, media=out, save_error=save_error)

    def _save(self, raw: bytes) -> tuple[str | None, str | None]:
        """(file name, None) or (None, the error line): `<UTC time>_<sha256 16 hex>.wav` in --out-dir, through
        `cli.write_export` (0600, no clobber, never the catalogue)."""
        from . import media
        from .cli import ExportRefused, write_export
        name = media.out_name(raw)
        try:
            check_out_dir(self.out_dir)
            write_export(os.path.join(self.out_dir, name), raw, False, self.db_path)
        except (ExportRefused, ChatRefused) as exc:
            return None, "audio not saved: " + str(exc).replace("; use --overwrite to replace it", "")
        return name, None

    def shown(self, text: str) -> str:
        """C8: a reply for the terminal: scrubbed (the key in use, canaries, key shapes), control characters escaped,
        newlines kept."""
        from .detectors.endpoint import escape_control
        from .secrets import scrub
        clean = scrub(text, [self.key, os.environ.get("MODELLENS_API_KEY")])
        return "\n".join(escape_control(line) for line in clean.split("\n"))


# ---------------------------------------------------------------- support check and preparation (C3, C4)
def _temperature_known(p) -> bool | None:
    sc = p.fields.get("deployment.sampling_control")
    if not sc:
        return None
    if str(sc.value).startswith("temperature not accepted"):
        return False
    return {"temperature accepted": True}.get(sc.value)


def check_out_dir(path: str) -> None:
    """C6: `--out-dir` exists, is a folder, its final component is not a symlink, and it is not inside the ModelLens
    home (file identity). ChatRefused (exit 1) otherwise."""
    from . import media
    from .detectors.endpoint import escape_control
    shown = escape_control(str(path))
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise ChatRefused(f"--out-dir {shown} does not exist; nothing sent") from None
    except OSError as exc:
        raise ChatRefused(f"--out-dir {shown}: cannot check it: {exc.strerror}; nothing sent") from None
    if st.S_ISLNK(info.st_mode):
        raise ChatRefused(f"--out-dir {shown} is a symlink; nothing sent")
    if not st.S_ISDIR(info.st_mode):
        raise ChatRefused(f"--out-dir {shown} is not a folder; nothing sent")
    if media.inside(path, home_path()):
        raise ChatRefused(f"--out-dir {shown} is inside the ModelLens home; nothing sent")


def check_media(p, modalities) -> list[str]:
    """C7: per planned modality, before the plan. A measured `deployment.media_support` (a user's value
    outranks it) decides: refused = ChatRefused naming the date, the reason and how to measure again; supported =
    allowed. Without one, a listing naming at least one modality on the same side and not this one refuses; anything
    else is allowed with one note. Returns the notes."""
    import shlex

    from . import media
    from .detectors.endpoint import escape_control
    from .refine import user_corrected
    measured, caps = media.stored(p), media.listing_caps(p)
    # v0.44.3 (H3): the location shell-quoted, --model only with a hint, the profile's own ID
    hint = p.target.model_hint
    where = escape_control(shlex.quote(p.target.location) + (f" --model {shlex.quote(hint)}" if hint else ""))
    by_user = media.FIELD in user_corrected(p)
    notes = []
    for mod in modalities:
        name = media.MODALITY_NAME[mod]
        again = f"`mll probe {where} --media {name}`"
        m = measured.get(name) or {}
        if m.get("status") == "refused":
            when = escape_control(str(m.get("date") or "undated"))[:40]
            why = escape_control(str(m.get("reason") or "no reason kept"))[:media.REASON_MAX]
            if by_user:                      # H3: the user's own value: no measurement would change it
                raise ChatRefused(f"{name}: refused (set by you; change it with `mll refine {p.id} --unset "
                                  f"{media.FIELD}`); nothing sent")
            raise ChatRefused(f"{name}: refused by this endpoint (measured {when}: {why}); measure again with {again}, "
                              f"or correct it with `mll refine {p.id} --set {media.FIELD}=...`; nothing sent")
        if m.get("status") == "supported":
            continue
        side = mod.split(":")[0] + ":"
        same = [c for c in caps if c.startswith(side)]
        if same and mod not in caps:
            raise ChatRefused(f"{name}: the listing does not offer it (it names {escape_control(', '.join(same))}); "
                              f"measure it with {again} (a measurement outranks the listing); nothing sent")
        offered = "; the listing offers it" if mod in caps else ""
        notes.append(f"note: {name} is not measured for this profile{offered}; sending (measure it with {again})")
    return notes


def check_support(p) -> str:
    """C3: "endpoint" or "local", or ChatRefused naming the reason (before any plan)."""
    from . import deps
    kind = p.target.kind
    if kind == "endpoint":
        if p.fields.get("deployment.sampling_control") is None:
            raise ChatRefused(NO_CHAT_REPLY)
        if not p.target.model_hint:
            raise ChatRefused("this endpoint profile names no model; probe it with --model first")
        return "endpoint"
    if kind == "file":
        loc = Path(p.target.location)
        if not (loc.is_dir() and (loc / "config.json").exists()):
            what = "a GGUF file" if loc.suffix.lower() == ".gguf" else "a checkpoint or other file" if loc.is_file() \
                else "not a model folder"
            raise ChatRefused(f"{LOCAL_NEEDS_HF}; this profile is {what}")
        if deps.python() == sys.executable and (miss := deps.missing("torch", "transformers")):
            raise ChatRefused(f"local chat needs {', '.join(miss)} (pip install torch transformers, or set "
                              "MODELLENS_PYTHON to an environment that has them)")
        return "local"
    raise ChatRefused(f"chat works on endpoint profiles and local Hugging Face model folders, not on {kind} profiles")


def prepare(lens, pid: str, *, system: str | None = None, max_tokens: int = MAX_TOKENS_DEFAULT,
            temperature: float | None = None, max_requests: int = MAX_REQUESTS_DEFAULT,
            max_input: int = MAX_INPUT_DEFAULT, no_key: bool = False, route_pref: list[str] | None = None,
            need_key: bool = False,
            history: History | None = None, log: ChatLog | None = None, transport=None,
            progress=None, attachments=(), attach_kinds=(), audio_voice: str | None = None,
            out_dir: str | None = None, db_path: str | None = None) -> ChatSession:
    """Everything before the first request: the support check, the route preference, the client, the plan. The
    caller opens `hooks.command("chat", session.plan)` around the whole session (local: plan None).

    v0.39.0: `attachments` (the first message's files, already read), `attach_kinds` (what `/attach` may queue),
    `audio_voice` (--audio-out), `out_dir`: checked here (C1, C6, C7) and planned on the stage (C11)."""
    from . import hooks, media, routing
    from .detectors import endpoint as ep
    from .service import _plan_pref
    p = lens.get(pid)
    ep.check_stored_location(p)            # v0.43.3 (review M2): before any note names the location, and the plan
    req = routing.parse(route_pref)
    modalities = media.planned(attach_kinds, attachments, audio_voice is not None)
    if (modalities or out_dir is not None) and p.target.kind != "endpoint":
        raise ChatRefused("images and audio need an endpoint profile; local chat takes text only; nothing sent")
    kind = check_support(p)
    if kind != "endpoint" and req is not None:
        raise routing.RoutePrefError("--route-pref is for endpoint profiles")
    if history is not None and input_bytes(system if system is not None else history.system,
                                           history.messages) > max_input:
        raise ChatUsage(f"--history is over --max-input-bytes {max_input}; nothing was sent")
    if log is not None:
        log.check()
    if kind == "local":
        engine = LocalEngine(p.target.location, max_tokens, temperature)
        return ChatSession(p.id, engine, system=system, max_input=max_input, max_requests=max_requests, log=log,
                           history=history)
    style = p.target.api_style or "openai"
    from . import families
    if families.is_family(style) and (modalities or out_dir is not None):     # v0.48.0 (D2): text only
        raise ChatUsage(str(families.refuse(style, "media (--attach, --attach-kinds, --audio-out, --out-dir)")))
    if style == "anthropic" and set(modalities) & {"input:audio", media.AUDIO_OUT}:
        raise ChatRefused("Anthropic style takes images only: audio input and --audio-out are OpenAI style; "
                          "nothing sent")
    if out_dir is not None:
        check_out_dir(out_dir)
    notes = check_media(p, modalities)
    resolved = routing.resolve(req, p, style) if req is not None else None
    # v0.60.0: the key bound to the profile's origin only; never for keyless-only, `auth: none` or
    # imported-only profiles (`keys.pick_stored`)
    from . import keys
    picked = None if no_key else keys.pick_stored(p, explicit=True, auth_key=need_key)
    if need_key and picked is None:
        raise ChatUsage(keys.why_not(p.target.location) + "; nothing was sent")
    key = picked.key if picked else None
    headroom = ep.THINKING_HEADROOM if style in families.THINKING_STYLES else 0      # v0.48.0 (R1g)
    stages = [hooks.stage(STAGE, 1, max_requests, [placeholder(max_input)], max_tokens + headroom,
                          media=modalities)]
    plan = hooks.make_plan(STAGE, p.target.location, style, p.target.model_hint, key, stages,
                           listed_price=lens._listed_price(p.target.location, p.target.model_hint), profile=p,
                           no_key=no_key, route_pref=_plan_pref(resolved))
    client = ep.client_for(p.target.location, p.target.model_hint, style, key, transport or ep.requests_transport,
                           profile=p, route_pref=resolved, temperature_ok=_temperature_known(p), progress=progress)
    client.request_limit = max_requests
    engine = EndpointEngine(client, max_tokens, temperature, audio_voice)
    sess = ChatSession(p.id, engine, system=system, max_input=max_input, max_requests=max_requests, log=log,
                       history=history, plan=plan, key=key, style=style,
                       declared=tuple(attach_kinds) + tuple(a.kind for a in attachments), out_dir=out_dir,
                       db_path=db_path)
    sess.queue, sess.notes = list(attachments), notes
    return sess
