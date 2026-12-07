# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.54.0 S0: hard time limits per test and per suite.

- the checkout guard's per-test watchdog (``MLL_TEST_TIMEOUT``) ends a child pytest whose test blocks, with the limit
  line and every thread's stack, under default capture, ``-s`` and ``-n 2``; 0 = off;
- ``scripts/run_suites.py --suite-timeout`` stops a blocked suite stage and fails it ("timed out after S s", exit 1).

Blocking is always a read on a pipe nobody writes (never a sleep); every child run is bounded by a subprocess timeout.
"""
import importlib.util
import io
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "tests" / "mll_checkout_guard.py"
sys.path.insert(0, str(ROOT / "scripts"))
import run_suites as rs  # noqa: E402

import mll_checkout_guard as guard  # noqa: E402  (loaded by tests/conftest.py)

# the plugin conftests' loader, pointed at this checkout's guard
CHILD_CONFTEST = f"""
def _load_guard():
    import importlib.util
    import sys as _sys
    if "mll_checkout_guard" not in _sys.modules:
        spec = importlib.util.spec_from_file_location("mll_checkout_guard", {str(GUARD)!r})
        mod = importlib.util.module_from_spec(spec)
        _sys.modules["mll_checkout_guard"] = mod
        spec.loader.exec_module(mod)
    return _sys.modules["mll_checkout_guard"]


_load_guard().load_into(globals())
"""
BLOCKED = """
import os


def test_fast():
    assert True


def test_blocked():
    r, w = os.pipe()          # this process holds the write end: the read never returns
    os.read(r, 1)
"""
BLOCK_SCRIPT = "import os\nr, w = os.pipe()\nos.read(r, 1)\n"


def child_env(tmp_path, limit):
    env = {k: v for k, v in os.environ.items()
           if k not in ("MODELLENS_DB", "MODELLENS_API_KEY", "PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER")}
    env["MODELLENS_HOME"] = str(tmp_path / "home")
    env["MLL_TEST_TIMEOUT"] = str(limit)
    return env


def child_suite(tmp_path):
    d = tmp_path / "suite"
    (d / "tests").mkdir(parents=True)
    (d / "pytest.ini").write_text("[pytest]\ntestpaths = tests\naddopts = --strict-markers\n")
    (d / "tests" / "conftest.py").write_text(CHILD_CONFTEST)
    (d / "tests" / "test_block.py").write_text(BLOCKED)
    return d


def run_child(tmp_path, *extra):
    d = child_suite(tmp_path)
    start = time.monotonic()
    r = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *extra], cwd=d,
                       env=child_env(tmp_path, 2), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=60)
    return r, time.monotonic() - start


def xdist_importable():
    return importlib.util.find_spec("xdist") is not None


# ---------------------------------------------------------------- the per-test watchdog
@pytest.mark.quiet
@pytest.mark.parametrize("extra", [(), ("-s",), ("-n", "2")], ids=["capture", "no-capture", "xdist"])
def test_at0_a_blocked_test_ends_the_run_with_the_limit_line_and_a_stack(tmp_path, extra):
    if extra[:1] == ("-n",) and not xdist_importable():
        pytest.skip("pytest-xdist is not installed")
    r, took = run_child(tmp_path, *extra)
    text = r.stdout + r.stderr
    assert r.returncode != 0, text
    assert took < 30, took
    assert "mll test time limit: tests/test_block.py::test_blocked took more than 2 s" in text, text
    assert "most recent call first" in text and "test_blocked" in text, text      # faulthandler's stack dump


@pytest.mark.parametrize("raw, want", [("", 300.0), ("0", 0.0), ("2", 2.0), ("2.5", 2.5), (" 7 ", 7.0),
                                       ("abc", 300.0), ("-1", 300.0), ("nan", 300.0), ("inf", 300.0)])
def test_at0_limit_values(raw, want):
    assert guard.time_limit({"MLL_TEST_TIMEOUT": raw}) == want
    assert guard.time_limit({}) == 300.0


def _limit_threads():
    return [t for t in threading.enumerate() if t.name == "mll-test-time-limit" and t.is_alive()]


def test_at0_zero_turns_the_limit_off(monkeypatch):
    monkeypatch.setenv("MLL_TEST_TIMEOUT", "0")
    before = len(_limit_threads())
    assert guard.arm("x::y") is None
    assert len(_limit_threads()) == before


def test_at0_armed_only_in_the_configuring_process(monkeypatch):
    monkeypatch.setenv("MLL_TEST_TIMEOUT", "100")
    timer = guard.arm("x::y")
    try:
        assert timer is not None and timer.is_alive() and timer.interval == 100.0
    finally:
        timer.cancel()
    monkeypatch.setitem(guard._LIMIT, "pid", -1)          # as a process forked by a test would see it
    assert guard.arm("x::y") is None


def test_at0_this_test_runs_under_an_armed_limit():
    if guard.time_limit() == 0:
        pytest.skip("MLL_TEST_TIMEOUT=0 in this run")
    assert _limit_threads(), "the autouse fixture armed no watchdog for this test"


# ---------------------------------------------------------------- run_suites.py --suite-timeout
def _make_blocking_repo(tmp_path):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "pytest.ini").write_text("[pytest]\ntestpaths = tests\n")
    (root / "tests" / "conftest.py").write_text(
        'def pytest_configure(config):\n    config.addinivalue_line("markers", "quiet: wall-clock test")\n')
    (root / "tests" / "test_b.py").write_text(textwrap.dedent(BLOCKED))
    return root


@pytest.mark.quiet
def test_at0_run_suites_stops_a_blocked_suite_and_fails_it(tmp_path, monkeypatch):
    root = _make_blocking_repo(tmp_path)
    monkeypatch.setenv("MLL_TEST_TIMEOUT", "0")          # the suite's own watchdog off: the runner must stop it
    out = io.StringIO()
    s = rs.Settings(suites=["core"], serial=True, suite_timeout=3)
    r = rs.Runner(root, s, tmp_path / "run", out=out, kill_delay=2)
    start = time.monotonic()
    code = r.run()
    took = time.monotonic() - start
    text = out.getvalue()
    assert code == 1, text
    assert "timed out after 3 s" in text and "FAIL core" in text, text
    assert took < 45, took
    assert all(t.done.is_set() for t in [*r.pool.running]), "a child left running"


def test_at0_run_suites_option_parses_and_refuses_negative(tmp_path):
    a = rs.build_parser().parse_args(["--suite-timeout", "0"])
    assert a.suite_timeout == 0
    assert rs.build_parser().parse_args([]).suite_timeout == rs.DEFAULT_SUITE_TIMEOUT == 1800
    assert rs.main(["--suite-timeout", "-1", "core"]) == 2
    assert rs.main(["--suite-timeout", "nan", "core"]) == 2


@pytest.mark.quiet
def test_at0_next_done_checks_the_deadline_without_a_finished_event(tmp_path):
    """review m8: the queue wait is bounded by the nearest deadline, so a lone blocked task is still stopped."""
    pool = rs.Pool()
    t = rs.Task("core", "all", [sys.executable, "-c", BLOCK_SCRIPT], tmp_path, dict(os.environ), tmp_path / "x.log")
    t.deadline = time.monotonic() + 1
    pool.start(t)
    start = time.monotonic()
    done = pool.next_done(kill_delay=2)
    assert done is t and t.timed_out and t.code is not None
    assert time.monotonic() - start < 20
