# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Job infrastructure and worker processes (core); modifier tests moved to mll-modify in 0.8.0."""
import sys
from pathlib import Path
import pytest
from modellens.procs import Context
from modellens.procs import run_streaming
from modellens.service import ModelLens
from modellens.testing import RNG, make_adapter, make_model  # noqa: F401 (same RNG object as before)


def test_stale_jobs_marked_interrupted(tmp_path):
    a = ModelLens(tmp_path / "s.db", tmp_path / "o")
    j = a.store.create_job("x", "quantize", {}, "running", {})
    b = ModelLens(tmp_path / "s.db", tmp_path / "o")
    assert b.store.get_job(j["id"])["status"] == "running"        # owner (this process) is alive (v0.7.0 R1)
    import socket
    with a.store._conn:   # owner gone: a process id that does not exist on this host
        a.store._conn.execute("UPDATE jobs SET owner=? WHERE id=?", (f"{socket.gethostname()}:999999999:aaaa0000", j["id"]))
    c = ModelLens(tmp_path / "s.db", tmp_path / "o")
    assert c.store.get_job(j["id"])["status"] == "interrupted"


def test_run_streaming_parses_worker_progress():
    seen, logs = [], []
    ctx = Context(progress=lambda f, m: seen.append((f, m)), log=logs.append)
    run_streaming([sys.executable, "-c", "print('MODELLENS_PROGRESS 0.5 half'); print('hello')"], ctx)
    assert seen == [(0.5, "half")] and "hello" in logs
    with pytest.raises(RuntimeError, match="exited with code 3"):
        run_streaming([sys.executable, "-c", "import sys; print('boom'); sys.exit(3)"], ctx)


def test_worker_cli_usage():
    import subprocess
    r = subprocess.run([sys.executable, "-m", "modellens.workers"], capture_output=True, text=True,
                       cwd=str(Path(__file__).parents[1]))
    assert r.returncode == 2 and "hf_generate" in r.stderr and "peft_train" not in r.stderr
