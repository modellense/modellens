# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.20.3: whole escapes in proxy store strings (backlog 182) and a SIGKILLed GUI's proxy stops (backlog 181)."""
from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import uuid

import pytest

import gfix
from mll_gui import argv as argv_mod
from test_v0200 import _stubmod, px, served  # noqa: F401  (px is a fixture)


def test_182_cut_never_splits_an_escape(px):
    app = px[0]
    c = app.proxy._c
    assert c("a\x1bb", 3) == "a"                       # never `a\x1`
    assert c("a\x1bb", 5) == "a\\x1b"
    assert c("a\x1bb", 6) == "a\\x1bb"
    assert c("plain", 200) == "plain" and c("x" * 300, 200) == "x" * 200
    assert c("a‮b", 2) == "a"                     # a \uXXXX escape is whole too


def _wait_exit(pid: int, seconds: float) -> bool:
    """True once `pid` has exited: kqueue NOTE_EXIT (macOS/BSD) or a pidfd (Linux); one wait, no polling."""
    if hasattr(select, "kqueue"):
        kq = select.kqueue()
        try:
            ev = select.kevent(pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                               fflags=select.KQ_NOTE_EXIT)
            try:
                return bool(kq.control([ev], 1, seconds))
            except ProcessLookupError:                 # already gone before the event was registered
                return True
        finally:
            kq.close()
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return True
    try:
        return bool(select.select([fd], [], [], seconds)[0])
    finally:
        os.close(fd)


@pytest.mark.quiet
@pytest.mark.skipif(not (hasattr(select, "kqueue") or hasattr(os, "pidfd_open")), reason="needs kqueue or pidfd")
def test_181_sigkilled_gui_leaves_no_proxy_running(tmp_path, monkeypatch):
    home, db = tmp_path / "home", tmp_path / "db.sqlite"
    env = {**os.environ, "MODELLENS_HOME": str(home), "MODELLENS_DB": str(db), "MODELLENS_NO_BANNER": "1"}
    stub = _stubmod().Stub("agent-openai")
    session = "k-" + uuid.uuid4().hex[:10]
    gui = subprocess.Popen([*argv_mod.PREFIX, "gui", "--port", "0", "--no-splash"], cwd=tmp_path, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    proxy_pids: list[int] = []
    try:
        assert select.select([gui.stdout], [], [], 60)[0], "mll gui printed no start-up line"
        first = gui.stdout.readline()
        port = int(first.split("127.0.0.1:")[1].split("/")[0])
        c = gfix.Client(port)
        st, d = c.jpost("/api/proxy/start", {"upstream": stub.url + "/v1", "style": "openai", "session": session})
        assert st == 200, d
        st, d = c.jpost("/api/proxy/confirm", {"token": d["token"]})
        assert st == 200 and d["run"]["state"] == "running", d
        ps = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=30).stdout
        pids = [int(ln.split()[0]) for ln in ps.splitlines()
                if "proxy" in ln and f"--session={session}" in ln.replace(f"--session {session}", f"--session={session}")]
        proxy_pids = pids                               # 0.20.4 (backlog 185): every match is cleaned up
        assert len(pids) == 1, ps
        os.kill(gui.pid, signal.SIGKILL)
        gui.wait(30)
        assert _wait_exit(pids[0], 40), "the GUI-owned proxy outlived its SIGKILLed GUI"
        proxy_pids = []
        monkeypatch.setenv("MODELLENS_HOME", str(home))
        from mll_proxy import read_api
        assert [(s["id"], s["ended_at"] is not None) for s in read_api.sessions()["sessions"]] == [(session, True)]
    finally:
        if gui.poll() is None:
            gui.kill()
            gui.wait(30)
        for pid in proxy_pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        gui.stdout.close()
        stub.close()
