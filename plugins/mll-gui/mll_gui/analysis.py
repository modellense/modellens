# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The analysis slot. Subprocess reads for the workbench:
`inspect`, `diff` (two models or against the parent), `modifiers`, `drift --history` and (0.4.0) `free list`. One analysis subprocess at a
time, next to the run slot (a running job does not block reading); a second start while one runs is refused (429,
naming what runs). Started only by POST, argv from fixed templates on stored model IDs. stdout goes to a private file
capped at DOC_MAX, stderr is kept line-wise (scrubbed) as progress; the process group is stopped on timeout
(ANALYSIS_TIMEOUT, SIGINT → SIGTERM → SIGKILL, waiting on the process, never a sleep). Each result is parsed once and
cached by (kind, argv, each model's updated_at), at most CACHE_ENTRIES entries and CACHE_BYTES of document bytes; a
changed profile makes it stale; `refresh` runs it again. Large lists are served in pages. Like any `mll` command the
subprocess does mll's start-up housekeeping (schema on a new DB, stale jobs marked interrupted, mll-modify's sweep)."""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone

from . import argv as argv_mod
from . import docfile
from .jobs import Job, pump

ANALYSIS_TIMEOUT = 300
CACHE_ENTRIES = 16
CACHE_BYTES = 128 * 1024 * 1024
DELAYS = (5.0, 5.0)
KILL_WAIT = 5.0
MAX_PAGE = 1000
SUMMARY_LIST = 50                     # lists longer than this are summarised as {list, total} and served in pages
SORT_KEYS = ("name", "numel", "layer", "kind", "dtype", "tensor", "relative_change", "fro_norm", "abs_max",
             "spectral_norm", "stable_rank", "severity", "ts")
KINDS = {"inspect": "file", "diff-parent": "file", "diff": "file", "modifiers": None, "drift-history": "endpoint",
         "free-list": None, "watchlist": None, "triage": None}
# 0.4.0: kinds that take no model ID (one fixed argv, no options). Their result has no
# model stamp: it is re-read only on an explicit refresh (the view's Refresh, and after an Update job ends).
# 0.10.0 (review m6): `watchlist` is stamped with the catalogue's version (count, newest updated_at,
# provider links), so its cached document holds exactly while no profile changed
# 0.29.0: `triage` (Monitor → Drift & triage) reads stored profiles only: stamped with the catalogue version alone
NO_MODEL = {"free-list": ["free", "list", "--all", "--json"], "watchlist": ["watchlist", "--json"], "triage": ["triage", "--json"]}
CATALOGUE_STAMPED = ("watchlist", "triage")
CATALOGUE_STAMP = "catalogue"


FREE_STAMP = "free"


def stamps_for(kind: str, wb) -> tuple:
    """The stamps a NO_MODEL kind's cache entry is compared with: none, or the catalogue's version. 0.11.0: `watchlist` also carries `plugin_api.watchlist_stamp` (stat of free.sqlite, its -wal and the overlay;
    in-process, nothing opened), so `free update` or an overlay edit makes the cached document stale; a core without
    it stamps the catalogue only. 0.29.0: `triage` carries the catalogue stamp alone (it reads no free store)."""
    if kind == "triage":
        return ((CATALOGUE_STAMP, wb.catalogue()["version"]),)
    if kind in CATALOGUE_STAMPED:
        import modellens.plugin_api as plugin_api
        stamp = getattr(plugin_api, "watchlist_stamp", None)
        out = ((CATALOGUE_STAMP, wb.catalogue()["version"]),)
        return out + ((FREE_STAMP, stamp()),) if stamp is not None else out
    return ()


class AnalysisError(Exception):
    def __init__(self, status: int, error: str, **extra):
        super().__init__(error)
        self.status, self.error, self.extra = status, error, extra


def _int_opt(options: dict, name: str, lo: int, hi: int):
    v = options.get(name)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise AnalysisError(400, f"options.{name}: an integer {lo}..{hi}")
    return v


def _flag_opt(options: dict, name: str) -> bool:
    v = options.get(name, False)
    if not isinstance(v, bool):
        raise AnalysisError(400, f"options.{name}: true or false")
    return v


def build_argv(kind: str, model_id: str, other: str | None, options: dict) -> list[str]:
    """The fixed templates; nothing from the client but the checked IDs and options."""
    allowed = {"inspect": {"no_spectral", "top", "all"}, "drift-history": {"limit"}}.get(kind, set())
    extra = sorted(str(k)[:40] for k in options if k not in allowed)
    if extra:
        raise AnalysisError(400, f"unknown option(s) for {kind}: {', '.join(extra)}")
    if kind in NO_MODEL:
        return list(NO_MODEL[kind])
    if kind == "inspect":
        a = ["inspect", "--json"]
        if _flag_opt(options, "no_spectral"):
            a.append("--no-spectral")
        top = _int_opt(options, "top", 1, 10000)
        if top is not None:
            a.append(f"--top={top}")
        if _flag_opt(options, "all"):
            a.append("--all")
        return [*a, "--", model_id]
    if kind == "diff-parent":
        return ["diff", "--parent", "--json", "--", model_id]
    if kind == "diff":
        return ["diff", "--json", "--", model_id, other]
    if kind == "modifiers":
        return ["modifiers", "--json", "--", model_id]
    a = ["drift", "--history", "--json"]
    lim = _int_opt(options, "limit", 1, 10000)
    if lim is not None:
        a.append(f"--limit={lim}")
    return [*a, "--", model_id]


class Run:
    def __init__(self, key, argv, stamps, log: Job):
        self.key, self.argv, self.stamps, self.log = key, argv, stamps, log
        self.proc: subprocess.Popen | None = None
        self.done = False
        self.signals: list[str] = []
        self.stop_requested = False


class Analysis:
    def __init__(self, wb, *, prefix=None, env=None, cwd=None, keys=lambda: [], timeout: float = ANALYSIS_TIMEOUT,
                 doc_max: int = docfile.DOC_MAX, modify_loaded=lambda: True):
        self.wb = wb
        self.prefix = list(prefix) if prefix is not None else list(argv_mod.PREFIX)
        self.env, self.cwd, self.keys = env, cwd, keys
        self.timeout, self.doc_max = timeout, doc_max
        self.delays = DELAYS
        self.cache_entries, self.cache_bytes = CACHE_ENTRIES, CACHE_BYTES
        self.cache: OrderedDict = OrderedDict()            # key -> entry
        self.modify_loaded = modify_loaded
        self.current: Run | None = None
        self.cond = threading.Condition()
        self.tmpdir = docfile.private_dir()

    # ---- checks
    def _kind_ok(self, kind, model_id, other):
        if kind not in KINDS:
            raise AnalysisError(400, f"kind must be one of {', '.join(sorted(KINDS))}")
        if kind in NO_MODEL:                    # 0.4.0 (M9): its own branch, never a model ID
            if model_id is not None or other is not None:
                raise AnalysisError(400, f"{kind} takes no model ID")
            return stamps_for(kind, self.wb)
        from .reads import ID_RE
        for mid in (model_id, other):
            if mid is not None and not (isinstance(mid, str) and ID_RE.match(mid)):
                raise AnalysisError(400, "model IDs must be 12 lowercase hex characters")
        if kind == "diff" and other is None:
            raise AnalysisError(400, "diff needs other_model_id")
        if kind != "diff" and other is not None:
            raise AnalysisError(400, f"{kind} takes one model")
        if other is not None and other == model_id:
            raise AnalysisError(400, "pick two different models")
        stamps = []
        for mid in (model_id, other):
            if mid is None:
                continue
            p = self.wb.profile(mid)
            if p is None:
                raise AnalysisError(404, "not in this catalogue")
            need = KINDS[kind]
            if need is not None and p.target.kind != need:
                raise AnalysisError(409, f"{kind} needs a {need} model")
            stamps.append((mid, p.updated_at))
        if kind == "modifiers" and not self.modify_loaded():
            raise AnalysisError(409, "mll-modify is not loaded")
        return tuple(stamps)

    # ---- start (POST)
    def start(self, body: dict) -> dict:
        for k in body:
            if k not in ("kind", "model_id", "other_model_id", "options", "refresh"):
                raise AnalysisError(400, f"unexpected field: {str(k)[:40]}")
        kind, model_id, other = body.get("kind"), body.get("model_id"), body.get("other_model_id")
        options = body.get("options") or {}
        refresh = body.get("refresh", False)
        if not isinstance(options, dict) or not isinstance(refresh, bool):
            raise AnalysisError(400, "options must be an object and refresh true or false")
        stamps = self._kind_ok(kind, model_id, other)
        argv = build_argv(kind, model_id, other, options)
        key = (kind, model_id, other)
        with self.cond:
            entry = self.cache.get(key)
            if not refresh and entry is not None and entry["argv"] == argv and entry["stamps"] == stamps \
                    and entry.get("error") is None:
                self.cache.move_to_end(key)
                return {"state": "done", "cached": True, "kind": kind, "model_id": model_id}
            if self.current is not None and not self.current.done:
                k, m, _ = self.current.key
                raise AnalysisError(429, "an analysis is running: wait for it",
                                    busy=f"{k} for {m}" if m is not None else k)
            log = Job(argv, [kind], "analysis", keys=self.keys())
            run = Run(key, argv, stamps, log)
            self.current = run
        try:
            self._launch(run)
        except OSError as exc:
            self._finish(run, None, None, f"could not start: {exc}", 0)
        return {"state": "running", "cached": False, "kind": kind, "model_id": model_id}

    def _launch(self, run: Run) -> None:
        path, fd = docfile.open_private(self.tmpdir)
        try:
            proc = subprocess.Popen([*self.prefix, *run.argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=self.env, cwd=self.cwd, shell=False,
                                    start_new_session=True)
        except OSError:
            os.close(fd)
            docfile.remove(path)
            raise
        run.proc = proc
        state = {"over": False, "n": 0}

        def over():
            state["over"] = True
            threading.Thread(target=self._stop_group, args=(run,), daemon=True).start()

        def copy():
            state["n"], _ = docfile.copy_capped(proc.stdout, fd, self.doc_max, over)
        readers = [threading.Thread(target=copy, daemon=True),
                   threading.Thread(target=pump, args=(proc.stderr, run.log, "err"), daemon=True)]
        for t in readers:
            t.start()

        def waiter():
            timed_out = False
            try:
                proc.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                self._stop_group(run)
                proc.wait()
            for t in readers:
                t.join()
            proc.stdout.close()
            proc.stderr.close()
            if timed_out:
                docfile.remove(path)
                self._finish(run, proc.returncode, None, f"timed out after {self.timeout:g} s", 0)
            elif state["over"]:
                docfile.remove(path)
                self._finish(run, proc.returncode, None, f"the document is larger than {self.doc_max} bytes", 0)
            elif proc.returncode != 0:
                docfile.remove(path)
                self._finish(run, proc.returncode, None, f"exit {proc.returncode}", 0)
            else:
                doc, err, size = docfile.read_doc(path, self.keys())
                self._finish(run, 0, doc, err, size)
        threading.Thread(target=waiter, daemon=True).start()

    def _stop_group(self, run: Run) -> None:
        proc = run.proc
        if proc is None:
            return
        for sig, delay in ((signal.SIGINT, self.delays[0]), (signal.SIGTERM, self.delays[1]),
                           (signal.SIGKILL, KILL_WAIT)):
            if proc.poll() is not None:
                return
            run.signals.append(signal.Signals(sig).name)
            try:
                os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                return
            try:
                proc.wait(timeout=delay)
                return
            except subprocess.TimeoutExpired:
                continue

    def _finish(self, run: Run, code, doc, error, size) -> None:
        # stamps as of the end: a command may write to the profile it reads (inspect attaches forensics)
        if run.key[0] in NO_MODEL:
            stamps = stamps_for(run.key[0], self.wb)
        else:
            stamps = tuple((mid, self.wb.updated_at(mid)) for mid, _ in run.stamps)
        run.stamps = stamps
        stderr = "\n".join(ln["t"] for ln in run.log.snapshot(0)["lines"])
        entry = {"argv": run.argv, "stamps": run.stamps, "doc": doc, "error": error, "size": size, "exit": code,
                 "stderr": stderr, "as_of": datetime.now(timezone.utc).isoformat(), "signals": list(run.signals),
                 "cmdline": argv_mod.cmdline(run.argv)}
        run.log.finish(code)
        with self.cond:
            self.cache[run.key] = entry
            self.cache.move_to_end(run.key)
            self._evict(run.key)
            run.done = True
            self.cond.notify_all()

    def _evict(self, keep) -> None:
        def total():
            return sum(e["size"] for e in self.cache.values())
        while len(self.cache) > self.cache_entries or (total() > self.cache_bytes and len(self.cache) > 1):
            oldest = next(iter(self.cache))
            if oldest == keep:
                break
            del self.cache[oldest]

    # ---- read (GET)
    def running(self) -> bool:
        with self.cond:
            return self.current is not None and not self.current.done

    def get(self, kind: str, model_id: str, other: str | None, q: dict) -> dict:
        if kind not in KINDS:
            raise AnalysisError(404, f"no analysis {kind[:40]}")
        one = lambda n: (q.get(n) or [None])[-1]          # noqa: E731
        wait = one("wait")
        try:
            wait = float(wait) if wait is not None else 0.0
        except ValueError:
            raise AnalysisError(400, "wait must be a number") from None
        if not 0 <= wait <= 30:
            raise AnalysisError(400, "wait out of range")
        key = (kind, model_id, other)
        idle = one("idle") == "1"          # core 0.60.0: wait for the slot to be free (any kind)
        deadline = time.monotonic() + wait
        with self.cond:
            while self.current is not None and (idle or self.current.key == key) and not self.current.done:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.cond.wait(left)
            run = self.current if self.current is not None and self.current.key == key else None
            if run is not None and not run.done:
                snap = run.log.snapshot(0)
                return {"state": "running", "kind": kind, "model_id": model_id, "cmdline": argv_mod.cmdline(run.argv),
                        "progress": [ln["t"] for ln in snap["lines"]][-20:]}
            entry = self.cache.get(key)
        if entry is None:
            return {"state": "none", "kind": kind, "model_id": model_id}
        base = {"kind": kind, "model_id": model_id, "other_model_id": other, "as_of": entry["as_of"],
                "cmdline": entry["cmdline"], "stderr": entry["stderr"]}
        if entry["error"] is not None:
            return {"state": "error", "error": entry["error"], "exit": entry["exit"], **base}
        stamps = []
        for mid in (model_id, other):
            if mid is not None:
                stamps.append((mid, self.wb.updated_at(mid)))
        now = stamps_for(kind, self.wb) if kind in NO_MODEL else tuple(stamps)
        state = "done" if now == entry["stamps"] else "stale"
        out = {"state": state, "summary": summarise(entry["doc"]), **base}
        lst = one("list")
        if lst is not None:
            out["page"] = page(entry["doc"], lst, one("offset"), one("limit"), one("sort"))
        return out

    def stop_all(self) -> None:
        run = self.current
        if run is not None and not run.done:
            self._stop_group(run)
            with self.cond:                     # the waiter records the end; wait for it (Condition, bounded)
                self.cond.wait_for(lambda: run.done, KILL_WAIT * 2)


def summarise(doc):
    if not isinstance(doc, dict):
        return doc if not isinstance(doc, list) or len(doc) <= SUMMARY_LIST else {"list": "", "total": len(doc)}
    out = {}
    for k, v in doc.items():
        out[k] = {"list": k, "total": len(v)} if isinstance(v, list) and len(v) > SUMMARY_LIST else v
    return out


def page(doc, name, offset, limit, sort) -> dict:
    from .reads import page_args
    if not isinstance(doc, dict) or not isinstance(doc.get(name), list):
        raise AnalysisError(400, f"no list {str(name)[:40]} in this result")
    try:
        o, n = page_args(offset, limit, default=200, hi=MAX_PAGE)
    except ValueError as exc:
        raise AnalysisError(400, str(exc)) from None
    items = doc[name]
    if sort:
        desc = sort.startswith("-")
        k = sort.lstrip("-")
        if k not in SORT_KEYS:
            raise AnalysisError(400, f"sort must be one of {', '.join(SORT_KEYS)} (prefix - for descending)")

        def val(x):
            return x.get(k) if isinstance(x, dict) else None

        def sk(x):
            v = val(x)
            return ("number" if isinstance(v, (int, float)) else type(v).__name__, v)
        have = [x for x in items if val(x) is not None]
        try:
            have = sorted(have, key=sk, reverse=desc)
        except TypeError:
            have = sorted(have, key=lambda x: str(sk(x)), reverse=desc)
        items = have + [x for x in items if val(x) is None]      # no value: last both ways, as the page's own tables
    return {"list": name, "total": len(items), "offset": o, "limit": n, "sort": sort, "items": items[o:o + n]}
