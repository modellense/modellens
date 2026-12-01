# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Running `mll …` subprocesses.

One job slot: a confirmed run, a keyless check or a plain command. Captures (plan-only, dry runs, reads) run outside
the slot with a timeout. A job's child runs in its own session (`start_new_session`), stdin from /dev/null; Stop
signals the whole process group: SIGINT, then SIGTERM, then SIGKILL, each after a configurable delay, waiting on the
job's Condition (never a sleep). Output is read line-wise; each whole line is scrubbed with the env key
(`plugin_api.scrub`), its URL user info masked and its control characters made visible before it is buffered."""
from __future__ import annotations

import json
import os
import re
import secrets
import signal
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import NamedTuple

from modellens.plugin_api import endpoint, scrub

from . import argv as argv_mod
from . import docfile

MAX_BUFFER = 2 * 1024 * 1024
MAX_LINE = 64 * 1024
CAPTURE_TIMEOUT = 60
DELAYS = (5.0, 5.0)
KILL_WAIT = 5.0
USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s@?#]*@")
SHAPE_STARTS = ("sk-", "hf_", "ghp_", "github_pat_")
PREFIX_MIN = 4
MIN_KEY = 8


class Busy(RuntimeError):
    """The job slot is taken."""


class Captured(NamedTuple):
    code: int | None          # None: timed out
    out: str                  # raw stdout (parse first, then clean for display)
    err: str                  # raw stderr


def mask_userinfo(text: str) -> str:
    """URL user info masked (`***@`); 0.18.1 (core, review M3): each `://` URL's query and fragment too
    (`?…`, `#…`), so command lines (`argv.cmdline`: plans, job records, History, Copy) and `clean_text` lines (the
    shell's recall line, console output) never hold them."""
    return mask_url_params(USERINFO.sub(lambda m: m[1] + "***@", text))


def mask_url_params(text: str) -> str:
    """Each `://` URL's query and fragment replaced by `?…`/`#…`: the core shell's `strip_url_params`, copied (mll-gui
    imports only plugin_api; a test pins the two equal). Quote-aware; linear, no regex."""
    out, last, k, n, quote = [], 0, 0, len(text), None
    while k < n:
        c = text[k]
        if text.startswith("://", k):
            # 0.43.5 (backlog 161): the URL runs to the end of its shell word (unquoted whitespace), through quotes and
            # escapes (`\"` inside double quotes, `'"'"'` from shlex.quote); the kept part's open quote is closed again
            e, wq, cut, cut_q, mark = k + 3, quote, -1, None, ""
            while e < n:
                ch = text[e]
                if wq is None and ch.isspace():
                    break
                if cut == -1 and ch in "?#":
                    cut, cut_q, mark = e, wq, ch
                if wq:
                    if ch == wq:
                        wq = None
                    elif ch == "\\" and wq == '"':
                        e += 1
                elif ch in "'\"":
                    wq = ch
                elif ch == "\\":
                    e += 1
                e += 1
            e = min(e, n)
            if cut == -1:
                out.append(text[last:e])
            else:
                out.append(text[last:cut] + ("?…" if mark == "?" else "") + ("#…" if "#" in text[cut:e] else "")
                           + (cut_q or ""))
            last = k = e
            quote = None
            continue
        if quote:
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"':
                k += 1
        elif c in "'\"":
            quote = c
        elif c == "\\":
            k += 1
        k += 1
    out.append(text[last:])
    return "".join(out)


def mask_cut_tail(text: str, keys) -> str:
    """A line cut at the length limit: a trailing prefix (≥ 4 characters) of a literal key, or a trailing token that
    starts like a key shape, is masked (what is left of a key the cut split)."""
    for k in keys:
        if not k or len(k) < MIN_KEY:
            continue
        for n in range(min(len(k) - 1, len(text)), PREFIX_MIN - 1, -1):
            if text.endswith(k[:n]):
                return text[:-n] + "***"
    tail = re.search(r"(\S+)$", text)
    if tail and (tail[1].lower().startswith(SHAPE_STARTS) or tail[1].lower().startswith("bearer")):
        return text[:tail.start(1)] + "***"
    return text


def clean_line(text: str, keys) -> str:
    """One whole line for display: scrubbed, user info masked, control characters visible."""
    return endpoint.escape_control(mask_userinfo(scrub(text, list(keys))))


def clean_text(text: str, keys) -> str:
    return "\n".join(clean_line(ln, keys) for ln in (text or "").splitlines())


def meaning(path: list, code: int | None, lines, stopped: bool = False) -> str:
    """The documented exit codes only; everything else is "exit N". 0.4.2 (G5): a job Stop was pressed for that
    ended with a non-zero code (130, a signal, or the 1 a stopped run returns) is "stopped"; exit 0 stays "ok"."""
    cmd = " ".join(path or [])
    if code is None:
        return "running"
    if stopped and code != 0:
        return "stopped"
    if code < 0:
        try:
            return f"stopped by signal {signal.Signals(-code).name}"
        except ValueError:
            return f"stopped by signal {-code}"
    if code == 2:
        return "usage error"
    if cmd == "drift":
        return {0: "no drift", 3: "drift", 4: "the model id is no longer served",
                1: "error (also when nothing could be compared)"}.get(code, f"exit {code}")
    if cmd == "probe":
        if code == 4:
            return "not served"
        if code == 1:
            for t in lines or ():
                m = re.search(r"HTTP (\d{3}); what it learned before is stored as profile ([0-9a-f]{12})", t or "")
                if m:
                    return f"stopped by HTTP 401/403; what it learned is stored as profile {m[2]}"
    if cmd == "remove":
        return {0: "ok", 1: "nothing removed, or stopped (see the output)", 130: "interrupted"}.get(code,
                                                                                                    f"exit {code}")
    return "ok" if code == 0 else f"exit {code}"


class Job:
    def __init__(self, args: list, path: list, kind: str, *, keys=(), max_buffer: int = MAX_BUFFER, doc: bool = False,
                 before_done=None, on_line=None):
        self.id = secrets.token_urlsafe(9)
        self.args, self.path, self.kind = list(args), list(path), kind
        self.cmdline = argv_mod.cmdline(self.args)
        self.keys = [k for k in keys if k]
        self.max_buffer = max_buffer
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.t0 = time.monotonic()
        self.ended: float | None = None
        self.returncode: int | None = None
        self.signals: list[str] = []
        self.lines: deque = deque()
        self.first_seq = 0
        self.next_seq = 0
        self.size = 0
        self.done = False
        self.pgid: int | None = None
        self.stop_requested = False            # F9: Stop pressed (maybe before the process group exists)
        self.stop_pending = False              # F9: that Stop gave up waiting; the launch stops the job itself
        self.cond = threading.Condition()
        self.on_exit = None
        # 0.2.0: a job run for its JSON document; stdout goes to a private file, read at exit
        self.doc = doc
        self.doc_path: str | None = None
        self.doc_text: str | None = None        # set by the launcher (or a test's recorder) before finish()
        self.doc_error: str | None = None
        self.result = None
        self.extra: dict = {}                   # what the flow adds when the job ends (token, refusal, …)
        self.before_done = before_done          # called with the job after the document is read, before `done`
        # 0.20.0: called with (stream, cleaned text) for every line, under `cond`, before the
        # waiters wake (the Proxy view learns the base URL and the sessions served from it); it never raises out
        self.on_line = on_line
        self.stdin = None                       # 0.20.0: the kept-open stdin pipe of a `stdin_pipe` runner's child

    def feed(self, stream: str, text: str) -> None:
        t = clean_line(text, self.keys)
        n = len(t.encode("utf-8", "replace"))
        with self.cond:
            self.lines.append({"n": self.next_seq, "s": stream, "t": t})
            self.next_seq += 1
            if self.on_line is not None:
                try:
                    self.on_line(stream, t)
                except Exception:  # noqa: BLE001 — a flow's bookkeeping never breaks the reader
                    pass
            self.size += n
            while self.size > self.max_buffer and self.lines:      # trim whole lines, oldest first (M6)
                old = self.lines.popleft()
                self.size -= len(old["t"].encode("utf-8", "replace"))
                self.first_seq = old["n"] + 1
            self.cond.notify_all()

    def last_error(self) -> str:
        """R2: the reason a failed run gave: the last stderr line starting `Error:`, else the last
        non-empty stderr line; a carriage-return redraw counts by its last state. Lines are already scrubbed."""
        with self.cond:
            texts = [[x for x in ln["t"].split("\\r") if x.strip()] for ln in self.lines if ln["s"] == "err"]
        texts = [t[-1].strip() for t in texts if t]     # the drawer's rule: CR is shown escaped, last state wins
        for t in reversed(texts):
            if t.startswith("Error:"):
                return t
        return texts[-1] if texts else ""

    def stopped(self) -> bool:
        """0.4.2 (G5): Stop was pressed and the process ended with a non-zero code (exit 0 after Stop is a success)."""
        return bool(self.stop_requested) and self.returncode not in (0, None)

    def end_text(self, what: str) -> str:
        """0.4.2 (G5): "<what> stopped" for a stopped job, else "<what> failed (exit N)"."""
        return f"{what} stopped" if self.stopped() else f"{what} failed (exit {self.returncode})"

    def failure(self, text: str) -> str:
        """The error a flow shows for a failed run: the document's problem, else `text` plus the last error line."""
        if self.doc_error:
            return self.doc_error
        line = self.last_error()
        return f"{text}: {line}" if line else text

    def finish(self, code: int | None) -> None:
        with self.cond:
            if self.done:
                return
            self.returncode = code
            self.ended = time.monotonic()
        if self.doc and self.result is None and self.doc_error is None:
            if code != 0 and not (self.doc_text or "").strip():
                self.doc_text = None            # R2: a failed run with no document; the flow reports the exit
            elif self.doc_text is None:
                self.doc_error = self.doc_error or "no document was written"
            else:
                try:
                    self.result = json.loads(scrub(self.doc_text, self.keys))
                except ValueError:
                    self.doc_error = "the document could not be read (not JSON)"
                self.doc_text = None
        if self.before_done is not None:
            try:
                self.before_done(self)
            except Exception as exc:  # noqa: BLE001 — a flow's bookkeeping never leaves a job unfinished
                self.extra["error"] = f"internal error after the run: {type(exc).__name__}"
        with self.cond:
            self.done = True
            self.cond.notify_all()
        if self.on_exit is not None:
            self.on_exit(self)

    def snapshot(self, since: int = 0) -> dict:
        with self.cond:
            lines = [ln for ln in self.lines if ln["n"] >= since]
            texts = [ln["t"] for ln in self.lines]
            return {"job": self.id, "kind": self.kind, "cmdline": self.cmdline, "lines": [dict(x) for x in lines],
                    "next": self.next_seq, "dropped": since < self.first_seq, "done": self.done,
                    "exit": self.returncode, "meaning": meaning(self.path, self.returncode if self.done else None,
                                                                texts, self.stop_requested),
                    "stopped": self.done and self.stopped(),
                    "duration": round((self.ended or time.monotonic()) - self.t0, 3), "signals": list(self.signals),
                    **({"result": self.result, "doc_error": self.doc_error, **self.extra} if self.done and
                       (self.doc or self.extra) else {})}

    def wait(self, since: int, timeout: float) -> dict:
        """Revision m8: block until there is output at or after `since`, or the job ended, or `timeout` passed."""
        with self.cond:
            self.cond.wait_for(lambda: self.next_seq > since or self.done, timeout)
        return self.snapshot(since)

    def wait_until(self, pred, timeout: float) -> bool:
        with self.cond:
            return self.cond.wait_for(lambda: pred(self), timeout)


def pump(pipe, job: Job, stream: str, max_line: int = MAX_LINE) -> None:
    """Read `pipe` line-wise into `job`. A line longer than `max_line` bytes is cut: the held part is
    cleaned whole, its cut tail masked, and the rest of that line is dropped."""
    while True:
        chunk = pipe.readline(max_line)
        if not chunk:
            return
        if chunk.endswith(b"\n") or len(chunk) < max_line:
            job.feed(stream, chunk.rstrip(b"\r\n").decode("utf-8", "replace") if chunk.endswith(b"\n")
                     else chunk.decode("utf-8", "replace"))
            continue
        text = scrub(chunk.decode("utf-8", "replace"), job.keys)
        job.feed(stream, mask_cut_tail(text, job.keys) + f" [line cut at {max_line} bytes]")
        while True:                                         # drop the rest of the over-long line
            rest = pipe.readline(max_line)
            if not rest or rest.endswith(b"\n"):
                break


class Runner:
    def __init__(self, *, env: dict | None = None, cwd: str | None = None, key: str | None = None,
                 prefix: list | None = None, delays: tuple = DELAYS, capture_timeout: float = CAPTURE_TIMEOUT,
                 max_buffer: int = MAX_BUFFER, max_line: int = MAX_LINE, stdin_pipe: bool = False):
        base = dict(os.environ if env is None else env)
        base.update({"MODELLENS_NO_SHELL": "1", "MODELLENS_PROGRESS_LEVEL": "normal"})
        self.env = base
        self.cwd = cwd
        self.key = key if key is not None else base.get("MODELLENS_API_KEY") or None
        self.prefix = list(prefix) if prefix is not None else list(argv_mod.PREFIX)
        self.delays = tuple(delays)
        self.capture_timeout = capture_timeout
        self.max_buffer, self.max_line = max_buffer, max_line
        self.jobs: dict[str, Job] = {}
        self.current: Job | None = None
        self._lock = threading.Lock()
        self.doc_max = docfile.DOC_MAX
        self._docdir: str | None = None
        # 0.20.0: the child's stdin is a pipe the GUI keeps open and never writes; when the GUI process
        # ends, however it ends, the pipe closes and `mll proxy run --stop-on-stdin-eof` stops by itself
        self.stdin_pipe = bool(stdin_pipe)

    @property
    def keys(self) -> list:
        return [self.key] if self.key else []

    # ---- captures (outside the slot)
    def capture(self, args: list) -> Captured:
        try:
            r = subprocess.run([*self.prefix, *args], stdin=subprocess.DEVNULL, capture_output=True, env=self.env,
                               cwd=self.cwd, timeout=self.capture_timeout, shell=False, start_new_session=True)
        except subprocess.TimeoutExpired:
            return Captured(None, "", f"timed out after {self.capture_timeout:g} s")
        except OSError as exc:
            return Captured(None, "", f"could not start: {exc}")
        dec = lambda b: (b or b"").decode("utf-8", "replace")       # noqa: E731
        return Captured(r.returncode, dec(r.stdout), dec(r.stderr))

    # ---- the job slot
    def busy(self) -> bool:
        with self._lock:
            return self.current is not None and not self.current.done

    def start(self, args: list, path: list, kind: str = "run", *, doc: bool = False, before_done=None,
              on_line=None) -> Job:
        with self._lock:
            if self.current is not None and not self.current.done:
                raise Busy("a job is running (stop it or wait for it)")
            job = Job(args, path, kind, keys=self.keys, max_buffer=self.max_buffer, doc=doc, before_done=before_done,
                      on_line=on_line)
            self.current = job
            self.jobs[job.id] = job
            while len(self.jobs) > 32:                     # keep the newest jobs' output
                oldest = next(iter(self.jobs))
                if self.jobs[oldest] is job:
                    break
                del self.jobs[oldest]
        try:
            self._launch(job)
        except OSError as exc:
            job.feed("err", f"could not start: {exc}")
            job.finish(127)
        return job

    def _launch(self, job: Job) -> None:
        fd = None
        if job.doc:                             # 0.2.0 (M1): stdout to a private file, capped
            job.doc_path, fd = docfile.open_private(self.docdir())
        try:
            proc = subprocess.Popen([*self.prefix, *job.args],
                                    stdin=subprocess.PIPE if self.stdin_pipe else subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=self.env, cwd=self.cwd, shell=False,
                                    start_new_session=True)
        except OSError:
            if fd is not None:
                os.close(fd)
                docfile.remove(job.doc_path)
            raise
        job.stdin = proc.stdin                  # 0.20.0: None unless stdin_pipe; never written, closed at exit
        with job.cond:                          # F9: a Stop waiting for the group wakes up
            job.pgid = proc.pid
            pending = job.stop_pending
            job.cond.notify_all()
        if pending:
            threading.Thread(target=self.stop, args=(job.id,), daemon=True).start()
        over = {"v": False}
        if job.doc:
            def on_over():
                over["v"] = True
                job.feed("err", f"the document is larger than {self.doc_max} bytes: stopped")
                threading.Thread(target=self.stop, args=(job.id,), daemon=True).start()
            out_reader = threading.Thread(target=docfile.copy_capped, args=(proc.stdout, fd, self.doc_max, on_over),
                                          daemon=True)
        else:
            out_reader = threading.Thread(target=pump, args=(proc.stdout, job, "out", self.max_line), daemon=True)
        readers = [out_reader,
                   threading.Thread(target=pump, args=(proc.stderr, job, "err", self.max_line), daemon=True)]
        for t in readers:
            t.start()

        def waiter():
            code = proc.wait()
            for t in readers:                  # EOF on both pipes: every process holding them has gone
                t.join()
            proc.stdout.close()
            proc.stderr.close()
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if job.doc:
                if over["v"]:
                    docfile.remove(job.doc_path)
                    job.doc_error = f"the document is larger than {self.doc_max} bytes"
                else:
                    try:
                        with open(job.doc_path, "rb") as f:
                            job.doc_text = f.read().decode("utf-8", "replace")
                    except OSError:
                        job.doc_error = "the document could not be read"
                    finally:
                        docfile.remove(job.doc_path)
            job.finish(code)
        threading.Thread(target=waiter, daemon=True).start()

    def docdir(self) -> str:
        if self._docdir is None:
            self._docdir = docfile.private_dir()
        return self._docdir

    def get(self, job_id) -> Job | None:
        return self.jobs.get(job_id) if isinstance(job_id, str) else None

    def _signal_group(self, job: Job, sig: int) -> bool:
        if job.pgid is None:
            return False
        try:
            os.killpg(job.pgid, sig)
            return True
        except (ProcessLookupError, PermissionError):
            return False

    def stop(self, job_id) -> bool:
        """Revision m7: SIGINT, SIGTERM, SIGKILL to the job's process group, each after the previous one's delay.
        False when there is no such running job."""
        job = self.get(job_id)
        if job is None or job.done:
            return False
        with job.cond:
            job.stop_requested = True
            job.cond.notify_all()
        # F9: a Stop pressed before Popen returned waits (on the Condition) for the group or the job's end
        if not job.wait_until(lambda j: j.pgid is not None or j.done, KILL_WAIT) and job.pgid is None:
            with job.cond:
                job.stop_pending = True        # _launch applies it as soon as the process exists
            return True
        if job.done:
            return True
        for sig, delay in ((signal.SIGINT, self.delays[0]), (signal.SIGTERM, self.delays[1]),
                           (signal.SIGKILL, KILL_WAIT)):
            job.signals.append(signal.Signals(sig).name)
            self._signal_group(job, sig)
            if job.wait_until(lambda j: j.done, delay):
                break
        return True

    def stop_all(self) -> None:
        job = self.current
        if job is not None and not job.done:
            self.stop(job.id)
