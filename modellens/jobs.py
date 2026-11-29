# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Background job runner for long modifications (quantize, fine-tune, merge)."""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from .procs import Context

HEARTBEAT_S = 30.0


class JobRunner:
    def __init__(self, store, workers: int | None = None):
        self.store = store
        self.pool = ThreadPoolExecutor(max_workers=workers or int(os.environ.get("MODELLENS_WORKERS", "1")),
                                       thread_name_prefix="modellens-job")
        self._cancel: dict[str, threading.Event] = {}
        self._futures = {}
        self._beat: threading.Thread | None = None
        self._stop_beat = threading.Event()

    def start_heartbeat(self) -> None:
        """One daemon thread per process stamps the jobs it owns, so other processes can tell
        a live job from one whose process died (v0.7.0 R5)."""
        if self._beat and self._beat.is_alive():
            return

        def beat():
            while not self._stop_beat.is_set():
                try:
                    self.store.heartbeat()
                except Exception:  # noqa: BLE001 — a closed DB at exit must not crash anything
                    pass
                self._stop_beat.wait(HEARTBEAT_S)
        self._beat = threading.Thread(target=beat, daemon=True, name="modellens-heartbeat")
        self._beat.start()

    def stop_heartbeat(self, timeout: float = 5.0) -> None:
        """Stop and join the heartbeat thread (v0.9.2 review R1: before the catalog is closed)."""
        self._stop_beat.set()
        if self._beat:
            self._beat.join(timeout)

    def context(self, jid: str, lens) -> Context:
        flag = self._cancel.setdefault(jid, threading.Event())
        last = {"p": -1.0}

        def progress(frac, msg):
            if frac - last["p"] >= 0.005 or frac >= 1.0:  # throttle DB writes
                last["p"] = frac
                self.store.update_job(jid, progress=frac, message=msg)

        return Context(progress=progress, log=lambda m: self.store.update_job(jid, log_line=m),
                       cancelled=flag.is_set, lens=lens)

    def submit(self, jid: str, fn: Callable[[], None]):
        self._cancel.setdefault(jid, threading.Event())
        import contextvars
        fut = self.pool.submit(contextvars.copy_context().run, fn)   # v0.16.0 (review F9): keep the command context
        self._futures[jid] = fut
        fut.add_done_callback(lambda _: self._futures.pop(jid, None))
        return fut

    def cancel(self, jid: str) -> bool:
        job = self.store.get_job(jid)
        if not job or job["status"] not in ("queued", "running"):
            return False
        self._cancel.setdefault(jid, threading.Event()).set()
        fut = self._futures.get(jid)
        if fut and fut.cancel():  # never started
            self.store.update_job(jid, status="cancelled", message="cancelled before start")
        else:
            self.store.update_job(jid, message="cancelling…")
        return True

    def flag_ids(self) -> set[str]:
        """Ids of the jobs this runner holds a cancel flag for (in memory only)."""
        return set(self._cancel)

    def request_cancel(self, jids) -> list[str]:
        """Set the in-memory cancel flags of these jobs; returns those newly flagged. Safe in a signal handler:
        no store access, no store lock (the shell's Ctrl-C, v0.9.0 review #1). The job ends `cancelled` through
        its own cooperative path."""
        out = []
        for jid in jids:
            flag = self._cancel.get(jid)
            if flag is not None and not flag.is_set():
                flag.set()
                out.append(jid)
        return out

    def wait(self, jid: str, timeout: float | None = None):
        fut = self._futures.get(jid)
        if fut:
            fut.result(timeout)
