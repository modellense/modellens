# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.33.1: no test opens or changes a ``modellens.db`` inside the checkout.

Shared by the core ``tests/conftest.py`` and every ``plugins/*/tests/conftest.py`` (loaded by file path under this
unique module name, never as a package import). Three checks:

- in process: ``Store.__init__`` refuses a path that resolves to ``modellens.db`` in the checkout root or any
  ``plugins/*`` folder, and records the attempt (so a swallowed refusal still fails the test);
- per test (autouse fixture) and per session: the state of ``modellens.db{,-wal,-shm,-journal}`` in those folders
  (present or not, size, ``mtime_ns``, inode) must be unchanged, which also catches child processes
  (``python -m modellens.cli``, pty children, mll-gui jobs) that never load this module;
- the ``quiet`` marker (wall-clock tests run alone in the runner's quiet stage, scripts/run_suites.py);
- v0.42.0: ``MODELLENS_RESOLVER_OVERRIDE`` set to ``{}`` (no test resolves a real host name);
- v0.54.0 (S0): a per-test time limit. ``MLL_TEST_TIMEOUT`` seconds (default 300, 0 = off, a bad value =
  the default); past it a watchdog thread writes ``mll test time limit: <nodeid> took more than T s`` and every
  thread's stack to a copy of fd 2 taken at configure time (so output capture never hides it), then ends the process
  with ``os._exit(1)``. Armed only in the process that configured pytest (an xdist worker ends alone and xdist reports
  the test as failed). Child processes a test started may outlive it (recorded limit). ``quiet`` tests get the same
  limit.

``scripts/run_suites.py`` repeats the state check before and after each suite.
"""
from __future__ import annotations

import faulthandler
import os
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NAMES = ("modellens.db", "modellens.db-wal", "modellens.db-shm", "modellens.db-journal")
QUIET_MARKER = ("quiet: wall-clock or load-sensitive test; scripts/run_suites.py runs it alone, serially, after the "
                "normal stage (v0.33.1)")
VIOLATIONS: list[str] = []
TIMEOUT_ENV = "MLL_TEST_TIMEOUT"
TIMEOUT_DEFAULT = 300.0


class CheckoutDatabase(RuntimeError):
    """A test tried to open the default catalogue inside the checkout."""


def watched_dirs(root: Path = ROOT) -> list[Path]:
    plugins = root / "plugins"
    kids = sorted(p for p in plugins.iterdir() if p.is_dir()) if plugins.is_dir() else []
    return [root, *kids]


def state(root: Path = ROOT) -> dict[str, tuple | None]:
    """Path → (size, mtime_ns, inode) or None when absent, for every watched name in every watched folder."""
    out: dict[str, tuple | None] = {}
    for d in watched_dirs(root):
        for n in NAMES:
            p = d / n
            try:
                st = os.lstat(p)
            except FileNotFoundError:
                out[str(p)] = None
            else:
                out[str(p)] = (st.st_size, st.st_mtime_ns, st.st_ino)
    return out


def changes(before: dict, after: dict) -> list[str]:
    return [f"{p}: {before.get(p)} -> {after.get(p)}" for p in sorted(set(before) | set(after))
            if before.get(p) != after.get(p)]


def protected(path, root: Path = ROOT) -> bool:
    s = os.fspath(path)
    if not s or s.startswith(":") or s.startswith("file:"):
        return False
    real = Path(os.path.realpath(os.path.abspath(s)))
    return real.name == "modellens.db" and real.parent in {Path(os.path.realpath(d)) for d in watched_dirs(root)}


def install() -> None:
    from modellens import store
    orig = store.Store.__init__
    if getattr(orig, "_mll_checkout_guard", False):
        return

    def __init__(self, path="modellens.db", *args, **kwargs):
        if protected(path):
            msg = f"a test opened the checkout's catalogue {os.path.realpath(os.fspath(path))} (cwd {os.getcwd()})"
            VIOLATIONS.append(msg)
            raise CheckoutDatabase(msg + ": give it a tmp_path DB or monkeypatch MODELLENS_DB")
        orig(self, path, *args, **kwargs)

    __init__._mll_checkout_guard = True
    store.Store.__init__ = __init__


_SESSION: dict = {}
_LIMIT: dict = {}          # pid, fd (a dup of fd 2 taken at configure time)


def time_limit(environ=None) -> float:
    """Seconds from MLL_TEST_TIMEOUT: unset, blank, unparsable, non-finite or negative = the default; 0 = off."""
    raw = (os.environ if environ is None else environ).get(TIMEOUT_ENV, "")
    try:
        value = float(raw.strip())
    except ValueError:
        return TIMEOUT_DEFAULT
    if value != value or value in (float("inf"), float("-inf")) or value < 0:
        return TIMEOUT_DEFAULT
    return value


def _expired(nodeid: str, limit: float, fd: int) -> None:
    try:
        os.write(fd, f"\nmll test time limit: {nodeid} took more than {limit:g} s\n".encode("utf-8", "replace"))
        faulthandler.dump_traceback(fd, all_threads=True)
    finally:
        os._exit(1)


def arm(nodeid: str):
    """A started watchdog Timer for this test, or None (limit off, or not the configuring process)."""
    limit = time_limit()
    if not limit or _LIMIT.get("pid") != os.getpid() or _LIMIT.get("fd") is None:
        return None
    timer = threading.Timer(limit, _expired, args=(nodeid, limit, _LIMIT["fd"]))
    timer.name = "mll-test-time-limit"
    timer.daemon = True
    timer.start()
    return timer


def pytest_configure(config):
    config.addinivalue_line("markers", QUIET_MARKER)
    install()
    if _LIMIT.get("pid") != os.getpid():
        try:
            fd = os.dup(2)
        except OSError:
            fd = None
        _LIMIT.update(pid=os.getpid(), fd=fd)


def pytest_sessionstart(session):
    _SESSION["state"] = state()


def pytest_sessionfinish(session, exitstatus):
    found = changes(_SESSION.get("state", {}), state())
    if found or VIOLATIONS:
        tr = session.config.pluginmanager.get_plugin("terminalreporter")
        text = "checkout guard: modellens.db in the checkout changed or was opened:\n  " + "\n  ".join(
            found + VIOLATIONS)
        if tr is not None:
            tr.write_line(text, red=True)
        else:
            print(text)
        session.exitstatus = 1


@pytest.fixture(autouse=True)
def _mll_checkout_guard(request):
    timer = arm(request.node.nodeid)
    try:
        before, seen = state(), len(VIOLATIONS)
        yield
    finally:
        if timer is not None:
            timer.cancel()
    found = changes(before, state()) + VIOLATIONS[seen:]
    if found:
        pytest.fail("checkout guard: this test opened or changed a modellens.db in the checkout:\n  "
                    + "\n  ".join(found), pytrace=False)


RESOLVER_OVERRIDE = "MODELLENS_RESOLVER_OVERRIDE"


def load_into(namespace: dict) -> None:
    """For a conftest: put the hooks and the fixture into its module namespace (pytest reads them from there).

    v0.42.0: no test does real DNS: every suite starts with an empty resolver override (a host it does
    not name fails without asking the system resolver; child processes inherit it). Tests that look hosts up set
    their own."""
    os.environ.setdefault(RESOLVER_OVERRIDE, "{}")
    os.environ.setdefault("MODELLENS_HOSTINFO_TEST_QUIET", "1")    # fix round m5: the test-variable warning stays off
    # v0.60.0: every --intensity runs every check; tests recorded before 0.60.0 keep the 0.59.0 meaning (level = rarity
    # cap) through this variable; tests of the new meaning clear it (`test_v0600_intensity.py`)
    os.environ.setdefault("MODELLENS_TEST_LEVELS_AS_RARITY", "1")
    for name in ("pytest_configure", "pytest_sessionstart", "pytest_sessionfinish", "_mll_checkout_guard"):
        namespace[name] = globals()[name]
