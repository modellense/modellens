# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""real subprocesses (lifecycle only). One job slot; the child in its own
session with stdin from /dev/null and the GUI env; Stop signals the whole group SIGINT → SIGTERM → SIGKILL with
configurable delays, a grandchild that ignores SIGINT/SIGTERM included; blocking waits on a Condition (no sleeps);
captures bounded by a timeout; exit meanings."""
import json
import os
import sys
import textwrap

import pytest

SHORT = (0.4, 0.4)


def script(tmp_path, name, body):
    p = tmp_path / name
    p.write_text(textwrap.dedent(body))
    return p


# 0.38.0: a child started from a background shell (the community build's tag hook) inherits SIGINT ignored, and Python
# then never installs its KeyboardInterrupt handler, so Stop's SIGINT did nothing there. The child resets it first.
SIGINT_DEFAULT = "import signal as _s\n_s.signal(_s.SIGINT, _s.default_int_handler)\n"


def runner(tmp_path, body, **kw):
    from mll_gui import jobs
    s = script(tmp_path, "child.py", SIGINT_DEFAULT + textwrap.dedent(body))
    kw.setdefault("delays", SHORT)
    return jobs.Runner(env={"PATH": os.environ.get("PATH", ""), "MODELLENS_API_KEY": "sk-job-test-abcdefghijklmnop"},
                       key="sk-job-test-abcdefghijklmnop", prefix=[sys.executable, str(s)], **kw)


def wait_done(job, timeout=20):
    assert job.wait_until(lambda j: j.done, timeout)     # a Condition wait, never a sleep
    return job.snapshot(0)


def lines(job, stream=None):
    snap = job.snapshot(0)
    return [ln["t"] for ln in snap["lines"] if stream is None or ln["s"] == stream]


def test_default_argv_prefix_is_the_same_interpreter():
    from mll_gui import jobs
    assert jobs.Runner().prefix == [sys.executable, "-c", "from modellens.cli import main; main(prog_name='mll')"]


def test_output_exit_and_env(tmp_path):
    r = runner(tmp_path, """
        import os, sys
        print("out-1"); print("out-2")
        print("err-1", file=sys.stderr)
        print("env", os.environ.get("MODELLENS_NO_SHELL"), os.environ.get("MODELLENS_PROGRESS_LEVEL"))
        print("stdin", repr(sys.stdin.read()))
        print("session", os.getsid(0) == os.getpid())
        print("args", sys.argv[1:])
        sys.exit(3)
    """)
    job = r.start(["list", "--family=x"], ["list"])
    snap = wait_done(job)
    assert snap["exit"] == 3 and snap["done"]
    assert lines(job, "out")[:2] == ["out-1", "out-2"]
    assert lines(job, "err") == ["err-1"]
    out = lines(job, "out")
    assert "env 1 normal" in out and "stdin ''" in out and "session True" in out
    assert "args ['list', '--family=x']" in out
    assert snap["cmdline"] == "mll list --family=x"
    assert snap["duration"] >= 0


def test_one_slot(tmp_path):
    from mll_gui import jobs
    r = runner(tmp_path, """
        import sys
        print("ready", flush=True)
        sys.stdin.read()
        import threading; threading.Event().wait()
    """)
    job = r.start(["list"], ["list"])
    job.wait(0, 20)
    with pytest.raises(jobs.Busy):
        r.start(["doctor"], ["doctor"])
    assert r.busy()
    r.stop(job.id)
    assert not r.busy()
    job2 = r.start(["doctor"], ["doctor"])
    r.stop(job2.id)


@pytest.mark.quiet
def test_stop_escalates_through_the_group_with_a_stubborn_grandchild(tmp_path):
    r = runner(tmp_path, """
        import signal, subprocess, sys, threading
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        gc = subprocess.Popen([sys.executable, "-c", "import signal, threading\\n"
                               "signal.signal(signal.SIGINT, signal.SIG_IGN)\\n"
                               "signal.signal(signal.SIGTERM, signal.SIG_IGN)\\n"
                               "print('grandchild ready', flush=True)\\n"
                               "threading.Event().wait()"])
        print("child ready", gc.pid, flush=True)
        threading.Event().wait()
    """)
    job = r.start(["evaluate"], ["evaluate"])
    assert job.wait_until(lambda j: sum(1 for t in lines(j) if "ready" in t) >= 2, 20)
    assert r.stop(job.id) is True
    snap = job.snapshot(0)
    # done = the child was reaped AND both pipes reached EOF: the grandchild (which never closes its stdout) is gone
    assert snap["done"] and job.signals == ["SIGINT", "SIGTERM", "SIGKILL"]
    assert snap["exit"] == -9


@pytest.mark.quiet
def test_stop_child_leaves_on_sigint_but_grandchild_holds_the_pipe(tmp_path):
    r = runner(tmp_path, """
        import subprocess, sys, threading
        gc = subprocess.Popen([sys.executable, "-c", "import signal, threading\\n"
                               "signal.signal(signal.SIGINT, signal.SIG_IGN)\\n"
                               "signal.signal(signal.SIGTERM, signal.SIG_IGN)\\n"
                               "print('grandchild ready', flush=True)\\n"
                               "threading.Event().wait()"])
        print("child ready", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            sys.exit(130)
    """, delays=(3.0, 0.4))              # 0.57.0 (T1): time for the child to leave on SIGINT under load (exit 130)
    job = r.start(["remove"], ["remove"])
    assert job.wait_until(lambda j: sum(1 for t in lines(j) if "ready" in t) >= 2, 20)
    r.stop(job.id)
    snap = job.snapshot(0)
    assert snap["done"] and job.signals == ["SIGINT", "SIGTERM", "SIGKILL"]
    assert snap["exit"] == 130 and snap["meaning"] == "stopped"          # 0.4.2 (G5): Stop pressed


@pytest.mark.quiet
def test_stop_ends_at_sigint_when_that_suffices(tmp_path):
    r = runner(tmp_path, """
        import threading
        print("ready", flush=True)
        threading.Event().wait()
    """, delays=(15.0, 0.4))             # 0.57.0 (T1): SIGINT suffices; the bound only has to outlast a loaded machine
    job = r.start(["list"], ["list"])
    job.wait(0, 20)
    r.stop(job.id)
    assert job.signals == ["SIGINT"] and job.snapshot(0)["done"]


def test_stop_all_on_shutdown(tmp_path):
    r = runner(tmp_path, """
        import threading
        print("ready", flush=True)
        threading.Event().wait()
    """)
    job = r.start(["list"], ["list"])
    job.wait(0, 20)
    r.stop_all()
    assert job.snapshot(0)["done"]


def test_stop_unknown_or_finished(tmp_path):
    r = runner(tmp_path, "print('x')\n")
    job = r.start(["list"], ["list"])
    wait_done(job)
    assert r.stop(job.id) is False and r.stop("nope") is False


@pytest.mark.quiet
def test_wait_returns_on_new_output_and_on_exit(tmp_path):
    r = runner(tmp_path, """
        import sys
        print("first", flush=True)
        sys.stdin.read()
        import threading; threading.Event().wait()
    """)
    job = r.start(["list"], ["list"])
    snap = job.wait(0, 20)
    assert snap["next"] >= 1 and not snap["done"]
    snap2 = job.wait(snap["next"], 0.2)                # nothing new: returns at the timeout, unchanged
    assert snap2["next"] == snap["next"] and not snap2["done"]
    r.stop(job.id)
    assert job.wait(snap["next"], 20)["done"]


@pytest.mark.quiet
def test_capture_is_bounded_and_outside_the_slot(tmp_path):
    r = runner(tmp_path, """
        import sys
        if sys.argv[1:] == ["hang"]:
            import threading; threading.Event().wait()
        print('{"ok": 1}')
        print("note sk-job-test-abcdefghijklmnop", file=sys.stderr)
    """, capture_timeout=0.5)
    held = r.start(["hang"], ["hang"])
    cap = r.capture(["plan"])                            # runs while a job holds the slot
    assert cap.code == 0 and json.loads(cap.out) == {"ok": 1}
    from mll_gui import jobs
    shown = jobs.clean_text(cap.err, r.keys)            # captures are raw (JSON is parsed first); shown text is scrubbed
    assert "sk-job-test" not in shown and "***" in shown
    cap = r.capture(["hang"])
    assert cap.code is None and "timed out" in cap.err
    r.stop(held.id)


def test_http_job_route_and_wait_bound(lens, tmp_path):
    import gfix
    from mll_gui import server
    r = runner(tmp_path, """
        print("hello <b>&amp;</b> \\x1b[31mred", flush=True)
    """)
    app = server.App(lens, runner=r)
    srv = server.make_server(app, 0)
    import threading
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    srv._gfix_thread = t
    try:
        c = gfix.Client(app.port)
        st, doc = c.jpost("/api/run", {"path": ["list"], "values": {}})
        assert st == 200
        snap = {"next": 0, "done": False}
        while not snap["done"]:
            st, snap = c.jget(f"/api/jobs/{doc['job']}?since={snap['next']}&wait=10")
            assert st == 200
        st, full = c.jget(f"/api/jobs/{doc['job']}?since=0")
        assert full["lines"][0]["t"] == "hello <b>&amp;</b> \\x1b[31mred"
        st, raw_h, raw = c.get(f"/api/jobs/{doc['job']}?since=0")
        assert b"<b>" not in raw and b"\x1b" not in raw
        for q in ("wait=31", "wait=-1", "wait=x", "since=-1", "since=x"):
            assert c.jget(f"/api/jobs/{doc['job']}?{q}")[0] == 400
        assert c.jget("/api/jobs/nope?since=0")[0] == 404
        st, d = c.jpost(f"/api/jobs/{doc['job']}/stop", {})
        assert st == 200 and d["stopping"] is False
    finally:
        gfix.stop(srv)


@pytest.mark.parametrize("path,code,text,want", [
    (["drift"], 0, "", "no drift"), (["drift"], 3, "", "drift"), (["drift"], 4, "", "the model id is no longer served"),
    (["drift"], 1, "", "error (also when nothing could be compared)"),
    (["probe"], 4, "", "not served"),
    (["probe"], 1, "  keyed probe stopped: HTTP 401; what it learned before is stored as profile 0123456789ab "
                   "(`mll show 0123456789ab`)", "stopped by HTTP 401/403; what it learned is stored as profile 0123456789ab"),
    (["probe"], 1, "Error: boom", "exit 1"),
    (["remove"], 0, "", "ok"), (["remove"], 1, "", "nothing removed, or stopped (see the output)"),
    (["remove"], 2, "", "usage error"), (["remove"], 130, "", "interrupted"),
    (["list"], 2, "", "usage error"), (["list"], 0, "", "ok"), (["list"], 5, "", "exit 5"),
    (["list"], -9, "", "stopped by signal SIGKILL"), (["list"], None, "", "running")])
def test_exit_meanings(path, code, text, want):
    from mll_gui import jobs
    assert jobs.meaning(path, code, [text]) == want
