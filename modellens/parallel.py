# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.35.0: the per-host parallel engine shared by drift sweeps (v0.34.0, factored out of
`drift._run_parallel` unchanged in behaviour) and multi-target probes.

One daemon worker thread per host at a time (at most `parallel`), each in its own copy of the command's context; a
worker sends to one host only, one request at a time, paced by its own `drift.HostPacer`; workers only measure (the
caller's `measure`), this thread finishes (stores) each result as it arrives (`finish`) and emits rows in input order.
A refusal or breach (`aborts`) in any worker stops every worker before its next request and is raised here; Ctrl-C's
flag (`state["interrupted"]`) stops new items; a second Ctrl-C (KeyboardInterrupt here) stops at once."""
from __future__ import annotations

import contextvars
import os
import queue
import random as _random
import select
import threading
from typing import Any, Callable

from .detectors import endpoint as ep


class Counted:
    """v0.35.1 (C2): a transport that counts the requests it sent (a SweepStopped from a cut pacing wait sent nothing);
    the transport is looked up at call time (`ep.requests_transport` when None), `pre_send` passed through."""

    def __init__(self, transport):
        self.transport, self.sent = transport, 0
        self.pre_send = getattr(transport, "pre_send", None)
        self.wait = getattr(transport, "wait", None)        # v0.43.0: the Retry-After wait hook, passed through

    def __call__(self, method, url, headers, body, **kw):
        try:
            out = (self.transport or ep.requests_transport)(method, url, headers, body, **kw)
        except SweepStopped:
            raise
        except BaseException:
            self.sent += 1
            raise
        self.sent += 1
        return out


class SweepStopped(BaseException):
    """v0.34.0: raised by a worker's transport once the run is stopping (a breach, a refusal or a second
    Ctrl-C elsewhere); a BaseException so that no `except Exception` in a stage takes it for a failed request."""


def interrupt(state: dict) -> None:
    """v0.34.0: what the first Ctrl-C does in a parallel run: the flag, and wake any worker waiting on --jitter.
    Called from the flag-only SIGINT handler: no lock at all (an Event's lock could already be held by the interrupted
    main thread), only one byte written to the run's wake pipe (DEVELOPMENT)."""
    state["interrupted"] = True
    fd = state.get("_wake_fd")
    if fd is not None:
        try:
            os.write(fd, b"x")
        except OSError:
            pass


def host_label(location: str) -> str:
    from .drift import HostPacer
    scheme, host, port = HostPacer.host_key(location)
    default = {"http": 80, "https": 443}.get(scheme)
    return ep.escape_control(host if port in (None, default) else f"{host}:{port}")[:60]


class Worker:
    """What `measure` gets besides the item: the worker's own random source, whether it has measured anything yet
    (`first`), a wait that the first Ctrl-C cuts short, and whether the run is stopping."""

    def __init__(self, seed: int, wake_r: int, stop: threading.Event, state: dict):
        self.rng, self.first = _random.Random(seed), True
        self._wake_r, self._stop, self._state = wake_r, stop, state
        self.sent = 0                              # v0.35.1 (C2): requests the current item sent (reset per item)

    def wait(self, seconds: float) -> bool:
        """True when the wait was cut short (the wake pipe: Ctrl-C's flag, a stop, the run's end). v0.35.1 (C3): also
        the pacer's sleep, which then raises SweepStopped instead of sending without its full gap."""
        ready, _, _ = select.select([self._wake_r], [], [], seconds)
        return bool(ready)

    def stopping(self) -> bool:
        return bool(self._state.get("interrupted")) or self._stop.is_set()


def run_parallel(n_items: int, *, location_of: Callable[[int], str], weight: Callable[[int], int],
                 measure: Callable[[int, Any, Worker], Any], finish: Callable[[int, Any], Any],
                 not_run: Callable[[int], Any], on_row, state: dict, rng, parallel: int, host_interval: float | None,
                 transport, prog, aborts: tuple, stop_on_interrupt: bool = False) -> list:
    """Items are grouped by `HostPacer.host_key(location_of(i))`, hosts queued busiest first (sum of `weight`).
    `measure(i, transport, worker)` runs on a worker (never the store); raising one of `aborts` stops the run.
    `finish(i, payload)` runs here and returns the row; `not_run(i)` is the row of an item that never finished.
    `stop_on_interrupt` (probes): the first Ctrl-C also stops in-flight items before their next request."""
    from .drift import HostPacer
    by_host: dict[tuple, list[int]] = {}
    for i in range(n_items):
        by_host.setdefault(HostPacer.host_key(location_of(i)), []).append(i)
    hosts = sorted(by_host.values(), key=lambda ix: -sum(weight(i) for i in ix))    # busiest first: the floor
    todo: queue.SimpleQueue = queue.SimpleQueue()
    for ix in hosts:
        todo.put(ix)
    results: queue.SimpleQueue = queue.SimpleQueue()
    stop = threading.Event()
    wake_r, wake_w = os.pipe()                     # readable once woken (never drained): every later wait returns
    os.set_blocking(wake_w, False)
    state["_wake_fd"] = wake_w

    def wake() -> None:
        try:
            os.write(wake_w, b"x")
        except OSError:
            pass
    base = transport or ep.requests_transport

    def stoppable(tr, w: Worker):
        def send(method, url, headers, body, **kw):
            if stop.is_set() or (stop_on_interrupt and state.get("interrupted")):
                raise SweepStopped()
            try:
                out = tr(method, url, headers, body, **kw)
            except SweepStopped:                   # v0.35.1 (C3): a cut pacing wait: nothing was sent
                raise
            except BaseException:
                w.sent += 1
                raise
            w.sent += 1
            return out
        send.pre_send = getattr(tr, "pre_send", None)      # v0.35.0 (M1): pacing waits before the client's timer
        send.wait = w.wait                         # v0.43.0 (review M3): a Retry-After wait the first Ctrl-C cuts
        return send

    def worker(seed: int) -> None:
        try:
            work(seed)
        finally:
            results.put((None, "exit", None))          # always last: the main loop never waits on a gone worker

    def work(seed: int) -> None:
        w = Worker(seed, wake_r, stop, state)
        while not stop.is_set():
            try:
                ix = todo.get_nowait()
            except queue.Empty:
                return
            if hasattr(prog, "set_label"):
                prog.set_label(host_label(location_of(ix[0])))
            pacer = HostPacer(host_interval, sleep=w.wait).wrap(base) if host_interval else base   # v0.35.1 (C3)
            tr = stoppable(pacer, w)
            for i in ix:
                w.sent = 0
                try:
                    payload = measure(i, tr, w)
                except aborts as exc:
                    stop.set()
                    results.put((i, "abort", exc))
                    return
                results.put((i, "done", payload))

    n = min(parallel, len(hosts))
    seeds = [rng.randrange(2 ** 32) for _ in range(n)]
    threads = [threading.Thread(target=contextvars.copy_context().run, args=(worker, seeds[k]), daemon=True,
                                name=f"mll-sweep-{k + 1}") for k in range(n)]
    rows: dict[int, Any] = {}
    nxt, abort = 0, None
    clean = False
    try:
        for t in threads:
            t.start()
        got = exits = 0
        while got < n_items and exits < n:
            i, kind, payload = results.get()
            if kind == "exit":
                exits += 1
                continue
            got += 1
            if kind == "abort":
                abort = abort or payload
                stop.set()
                wake()
                continue
            rows[i] = finish(i, payload)
            while nxt in rows:
                if on_row:
                    on_row(rows[nxt])
                nxt += 1
        clean = True
    finally:
        stop.set()
        state.pop("_wake_fd", None)
        os.close(wake_w)                           # EOF wakes every waiting worker
        if clean:
            for t in threads:
                t.join()
            os.close(wake_r)
    if abort is not None:
        raise abort
    out = []
    for i in range(n_items):
        row = rows.get(i) or not_run(i)
        if i >= nxt and on_row:
            on_row(row)
        out.append(row)
    return out
