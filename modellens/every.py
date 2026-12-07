# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.53.0: `drift --all|--provider NAME --every INTERVAL`, a foreground
loop, and the per-catalogue locks.

The loop keeps no timer of its own: it stores `last_started` of its schedule row (table `drift_schedule`) when a run
starts, so the next run is due at that start + INTERVAL (a wake after a long sleep runs one sweep, never one per missed
slot; a stored start more than INTERVAL in the future, a clock moved back, is due now). Between runs it waits on the
wake pipe for at most WAKE_CHECK seconds at a time and re-reads the wall clock (a monotonic clock stops while macOS
sleeps). Ctrl-C and SIGTERM get one flag-only handler (DEVELOPMENT: the flag and one byte written to the wake
pipe, no lock, no store, no buffered output): exit 130 / 143.

Locks: `<realpath of the DB>.sweep.lock` held by every real drift sweep for its run, `<realpath>.every-<key hash>.lock`
for the life of a `--every` process; `fcntl.flock(LOCK_EX | LOCK_NB)` on a 0600 file opened with O_NOFOLLOW; never
deleted (a deleted lock file breaks flock); none for `:memory:`. Plan-only takes neither (the CLI never calls them)."""
from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import re
import select
import signal
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

MIN_EVERY, MAX_EVERY = 15 * 60, 7 * 86400
WAKE_CHECK = 30.0
UNITS = {"m": 60, "h": 3600, "d": 86400}
EVERY_RE = re.compile(r"([1-9][0-9]{0,5})([mhd])")
BOUNDS_TEXT = "INTERVAL is <n>m, <n>h or <n>d, from 15m to 7d (e.g. 6h)"
SHELL_REFUSAL = "drift --every runs until Ctrl-C: start it from a terminal"
LOCK_HELD = "another sweep is running on this catalogue"
EVERY_HELD = "a drift --every for this catalogue is already running"
LOCK_UNSUPPORTED = "cannot lock this catalogue (network share?)"
CLOCK_WARNING = "warning: MODELLENS_CLOCK_FILE is set (tests and trials only): the loop reads its time from that file"


def parse_every(text) -> int:
    """Seconds of a `--every` INTERVAL; ValueError naming the bounds."""
    m = EVERY_RE.fullmatch(text) if isinstance(text, str) else None
    if m is None:
        raise ValueError(BOUNDS_TEXT)
    secs = int(m[1]) * UNITS[m[2]]
    if not MIN_EVERY <= secs <= MAX_EVERY:
        raise ValueError(BOUNDS_TEXT)
    return secs


def shown(seconds: int) -> str:
    """The interval as the largest whole unit (21600 → 6h, 5400 → 90m)."""
    for unit in ("d", "h", "m"):
        if seconds % UNITS[unit] == 0:
            return f"{seconds // UNITS[unit]}{unit}"
    return f"{seconds}s"


def schedule_key(provider: str | None) -> str:
    return "all" if provider is None else f"provider:{provider.casefold()}"


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text) -> float | None:
    if not isinstance(text, str):
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def human(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def due(row: dict | None, every_s: int, now: float) -> float:
    """When the next run is due: no row (or no readable start) = now; a start more than INTERVAL in the future = now."""
    start = parse_iso((row or {}).get("last_started"))
    if start is None or start - now > every_s:
        return now
    return start + every_s


def next_run_text(row: dict | None, every_s: int, now: float) -> str:
    d = due(row, every_s, now)
    return "due now" if d <= now else human(d)


# ---------------------------------------------------------------- the clock (m7: an injected one for tests and trials)

def _clock_file() -> Path | None:
    raw = os.environ.get("MODELLENS_CLOCK_FILE")
    if not raw:
        return None
    home = os.environ.get("MODELLENS_HOME")
    real = os.path.realpath(raw)
    if not home or not real.startswith(os.path.realpath(home) + os.sep):
        raise ValueError("MODELLENS_CLOCK_FILE must name a file inside $MODELLENS_HOME (tests and trials only)")
    return Path(real)


def make_clock():
    """The wall clock (`time.time`), or the clock file's number when MODELLENS_CLOCK_FILE is set (refused unless the
    file is inside $MODELLENS_HOME). Tests replace this function."""
    path = _clock_file()
    if path is None:
        return time.time

    def read() -> float:
        try:
            return float(path.read_text().strip())
        except (OSError, ValueError):
            return time.time()
    return read


def wake_check() -> float:
    """WAKE_CHECK, or MODELLENS_WAKE_CHECK (0.05-30 s) when a clock file is set (tests and trials only)."""
    if not os.environ.get("MODELLENS_CLOCK_FILE"):
        return WAKE_CHECK
    try:
        v = float(os.environ.get("MODELLENS_WAKE_CHECK", ""))
    except ValueError:
        return WAKE_CHECK
    return v if 0.05 <= v <= WAKE_CHECK else WAKE_CHECK


def make_waiter(wake_r: int, state: dict):
    """A wait of at most `seconds` that the wake pipe cuts short (the handler's byte), the bytes drained. Tests replace
    this function."""
    def wait(seconds: float) -> None:
        try:
            ready, _, _ = select.select([wake_r], [], [], max(0.0, seconds))
        except InterruptedError:
            return
        if ready:
            try:
                os.read(wake_r, 64)
            except OSError:
                pass
    return wait


@contextlib.contextmanager
def signals(state: dict):
    """Flag-only SIGINT and SIGTERM handlers for the life of the loop (main thread only): `state["signal"]`, the current
    run's flag (`state["run"]`, as the sweep's first Ctrl-C does; SIGTERM during a jitter or pacing wait raises
    KeyboardInterrupt as a second Ctrl-C does), a SIGKILL to a delivering command's process group, one byte to the wake
    pipe. Yields with `state["_wake_r"]`."""
    r, w = os.pipe()
    os.set_blocking(w, False)
    state["_wake_r"] = r
    if threading.current_thread() is not threading.main_thread():
        try:
            yield state
        finally:
            os.close(r)
            os.close(w)
        return

    def handler(signum, frame):
        state["signal"] = signum
        pg = state.get("child_pgid")
        if pg:
            try:
                os.killpg(pg, signal.SIGKILL)
            except OSError:
                pass
        try:
            os.write(w, b"x")
        except OSError:
            pass
        rs = state.get("run")
        if rs is not None:
            if rs.get("waiting"):
                rs["interrupted"] = True
                raise KeyboardInterrupt
            rs["interrupted"] = True
            fd = rs.get("_wake_fd")
            if fd is not None:
                try:
                    os.write(fd, b"x")
                except OSError:
                    pass
    old = {s: signal.signal(s, handler) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield state
    finally:
        for s, h in old.items():
            signal.signal(s, h if h is not None else signal.SIG_DFL)
        os.close(r)
        os.close(w)


def exit_for(state: dict) -> int | None:
    sig = state.get("signal")
    if sig is None:
        return None
    return 143 if sig == signal.SIGTERM else 130


def run_loop(*, store, key: str, every_s: int, attempt, clock, waiter, say, state: dict,
             wake_check_s: float = WAKE_CHECK) -> int:
    """The loop (S1.2-S1.5, M2): due → `schedule_started` (before the attempt: a refused, locked or failed attempt is a
    started run, next try at +INTERVAL) → `attempt()` (its exit; it records and delivers the alert) → `schedule_finished`;
    not due → one `next run` line and waits of at most `wake_check_s`. Ends only on a signal (130/143) or when the
    schedule row cannot be read or written (one `Error:` line, exit 1)."""
    import sqlite3
    announced = None
    while True:
        code = exit_for(state)
        if code is not None:
            return code
        now = clock()
        try:
            row = store.schedule(key)
        except sqlite3.Error as exc:
            say(f"Error: the catalogue cannot be read ({type(exc).__name__}); drift --every stopped")
            return 1
        when = due(row, every_s, now)
        if now < when:
            if announced != when:
                say(f"drift --every {shown(every_s)}: next run {human(when)} (Ctrl-C stops)")
                announced = when
            waiter(min(wake_check_s, when - now))
            continue
        try:
            store.schedule_started(key, every_s, iso(now))
        except sqlite3.Error as exc:
            say(f"Error: the catalogue cannot be written ({type(exc).__name__}); drift --every stopped")
            return 1
        code = attempt()
        stop = exit_for(state)
        if stop is not None:
            return stop
        if code in (130, 143):
            return code
        try:
            store.schedule_finished(key, iso(clock()), code)
        except sqlite3.Error as exc:
            say(f"Error: the catalogue cannot be written ({type(exc).__name__}); drift --every stopped")
            return 1


# ---------------------------------------------------------------- locks (S2, m1)

class LockHeld(Exception):
    pass


class LockUnsupported(Exception):
    pass


def _base(db_path) -> str | None:
    if not db_path or str(db_path) == ":memory:" or str(db_path).startswith("file:"):
        return None
    return os.path.realpath(str(db_path))


def lock_paths(db_path, key: str = "all") -> tuple[str, str] | None:
    base = _base(db_path)
    if base is None:
        return None
    return base + ".sweep.lock", base + f".every-{hashlib.sha256(key.encode()).hexdigest()[:12]}.lock"


@contextlib.contextmanager
def _flock(path: str | None):
    import fcntl
    if path is None:
        yield
        return
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError as exc:
        raise LockUnsupported(LOCK_UNSUPPORTED) from exc
    try:
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LockHeld(path) from None
        except OSError as exc:
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                raise LockHeld(path) from None
            raise LockUnsupported(LOCK_UNSUPPORTED) from None
        yield
    finally:
        os.close(fd)                            # closing the descriptor releases the lock; the file stays


def sweep_lock(db_path):
    """The per-catalogue sweep lock (one real sweep at a time); LockHeld / LockUnsupported."""
    paths = lock_paths(db_path)
    return _flock(paths[0] if paths else None)


def every_lock(db_path, key: str):
    """The lock of one `--every` schedule on one catalogue, for the life of the process."""
    paths = lock_paths(db_path, key)
    return _flock(paths[1] if paths else None)
