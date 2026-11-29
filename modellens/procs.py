# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Subprocess helpers shared by the core (evaluate's local runner) and plugins: progress/cancel
context, streaming a command's output into a job log, and running worker tasks in MODELLENS_PYTHON."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

PROGRESS_RE = re.compile(r"^MODELLENS_PROGRESS\s+([0-9.]+)\s*(.*)$")


class Cancelled(Exception):
    pass


class Context:
    """Passed to apply(): progress reporting, logging, cancellation, store access."""

    def __init__(self, progress: Callable[[float, str], None] | None = None,
                 log: Callable[[str], None] | None = None,
                 cancelled: Callable[[], bool] | None = None, lens=None):
        self._progress = progress or (lambda f, m: None)
        self._log = log or (lambda m: None)
        self._cancelled = cancelled or (lambda: False)
        self.lens = lens  # ModelLens, for modifiers that look up other profiles

    def progress(self, fraction: float, message: str = "") -> None:
        self._progress(max(0.0, min(1.0, fraction)), message)

    def add_progress_listener(self, fn: Callable[[float, str], None]) -> None:
        """Also send every progress update to fn (e.g. a CLI progress line)."""
        inner = self._progress
        self._progress = lambda f, m: (inner(f, m), fn(f, m))

    def log(self, message: str) -> None:
        self._log(message)

    def check(self) -> None:
        if self._cancelled():
            raise Cancelled("cancelled by user")


def run_streaming(cmd: list[str], ctx: Context, parse: Callable[[str], float | None] | None = None,
                  cwd: str | None = None, env: dict | None = None, timeout: float | None = None) -> list[str]:
    """Run a command, streaming its output into the job log.

    Lines `MODELLENS_PROGRESS <0..1> <msg>` (from our workers) update progress;
    `parse` can map other tools' lines to a fraction. Cancels by killing the process.
    """
    ctx.log("$ " + " ".join(cmd))
    import os
    import signal
    posix = os.name == "posix"
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            cwd=cwd, env=env, bufsize=1, start_new_session=posix)

    def kill_all():  # the whole process group, so a grandchild cannot keep the pipe open (v0.7.0 R3)
        try:
            if posix:
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except (ProcessLookupError, PermissionError):
            pass
    tail: list[str] = []
    stop = threading.Event()

    timed_out = threading.Event()
    deadline = time.monotonic() + timeout if timeout else None

    def watchdog():
        while not stop.wait(1.0):
            if deadline and time.monotonic() > deadline:
                timed_out.set()
                kill_all()
                return
            try:
                ctx.check()
            except Cancelled:
                kill_all()
                return

    t = threading.Thread(target=watchdog, daemon=True)
    t.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            m = PROGRESS_RE.match(line)
            if m:
                ctx.progress(float(m.group(1)), m.group(2))
                continue
            ctx.log(line)
            tail = (tail + [line])[-40:]
            if parse and (f := parse(line)) is not None:
                ctx.progress(f, line[:120])
        code = proc.wait()
    except BaseException:
        # KeyboardInterrupt (Ctrl-C), an exception from a progress/log callback, ...: the worker runs in its
        # own session and never sees the terminal's SIGINT, so kill it here and reap it (v0.9.0)
        kill_all()
        try:
            proc.wait(timeout=10)
        except BaseException:  # noqa: BLE001 — a second Ctrl-C while reaping must not leave the pipe open
            pass
        if proc.stdout is not None:
            proc.stdout.close()
        raise
    finally:
        stop.set()
    ctx.check()  # raise Cancelled if that is why it ended
    if timed_out.is_set():
        raise RuntimeError(f"{Path(cmd[0]).name} timed out after {timeout:.0f} s and was stopped "
                           "(raise MODELLENS_WORKER_TIMEOUT for slow machines or large models)")
    if code != 0:
        raise RuntimeError(f"{Path(cmd[0]).name} exited with code {code}:\n" + "\n".join(tail[-15:]))
    return tail


def run_worker(task: str, config: dict, ctx: Context, timeout: float | None = None,
               module: str = "modellens.workers") -> dict:
    """Run `python -m <module> <task>` in a separate Python (MODELLENS_PYTHON); killed after `timeout` s.
    The worker sees modellens and the module's own top-level package, nothing else from this env."""
    from . import deps
    with tempfile.TemporaryDirectory() as td:
        cfg = Path(td) / "config.json"
        result = Path(td) / "result.json"
        cfg.write_text(json.dumps({**config, "_result_path": str(result)}))
        run_streaming([deps.python(), "-m", module, task, str(cfg)], ctx,
                      env=_worker_env(Path(td), ("modellens", module.split(".")[0])), timeout=timeout)
        return json.loads(result.read_text()) if result.exists() else {}


def _worker_env(scratch: Path, packages: tuple[str, ...] = ("modellens",)) -> dict:
    """Expose exactly the named packages to the worker interpreter (v0.8.0 review #4).

    Putting a package's parent on PYTHONPATH would also expose every library installed next to it (e.g.
    a uv tool env's numpy), shadowing the versions in the environment MODELLENS_PYTHON points at. Each
    package is located with importlib, not by its position relative to this file.
    """
    import importlib.util
    import os
    env = dict(os.environ)
    shim = scratch / "pkgpath"
    shim.mkdir(exist_ok=True)
    for name in dict.fromkeys(packages):
        spec = importlib.util.find_spec(name)
        if spec is None or not spec.submodule_search_locations:
            raise RuntimeError(f"worker package {name!r} is not importable")
        pkg = Path(list(spec.submodule_search_locations)[0]).resolve()
        link = shim / name
        if link.exists():
            continue
        try:
            link.symlink_to(pkg, target_is_directory=True)
        except OSError:  # no symlinks (e.g. Windows without dev mode): copy the pure-Python package
            shutil.copytree(pkg, link, ignore=shutil.ignore_patterns("__pycache__"))
    env["PYTHONPATH"] = str(shim) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env
