# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.44.2 (plan, row G, lite): G2 part 2 `refdata.store.connect_ro` opens plain `mode=ro`
(no `immutable`): a read waits for a writer that has spilled pages and returns the committed rows; a crashed writer's hot
journal fails the read (host details None, refdata/free keep stored evidence, `free list`/`refdata status` one line).
G2 part 3 `plugin_api.endpoint_kind`. G3 `special_context` reports its warnings. Offline."""
from __future__ import annotations

import sqlite3
import subprocess
import sys
import threading

import pytest
from click.testing import CliRunner

from modellens import cli, plugin_api
from modellens.free import store as fst
from modellens.hostinfo import store as hstore
from modellens.refdata import store as rs
from modellens.service import ModelLens
from test_v0420_hostinfo import Net, env, invoke, user_endpoints  # noqa: F401 — env is a fixture

ROWS = 4000

FILL = """
import sqlite3, sys
con = sqlite3.connect(sys.argv[1], isolation_level=None)
con.execute("CREATE TABLE IF NOT EXISTS filler(x)")
con.execute("BEGIN")
con.executemany("INSERT INTO filler VALUES (?)", [("a" * 400,) for _ in range({rows})])
con.execute("COMMIT")
"""

# a writer inside BEGIN IMMEDIATE whose cache is too small to hold its UPDATE: pages spill into the main file
WRITER = """
import os, sqlite3, sys
con = sqlite3.connect(sys.argv[1], isolation_level=None)
con.execute("PRAGMA cache_size=2")
con.execute("BEGIN IMMEDIATE")
con.execute("UPDATE filler SET x = 'b' || substr(x, 2)")
if sys.argv[2] == "crash":
    os._exit(0)                       # leaves a hot journal behind
print("ready", flush=True)
sys.stdin.readline()
con.execute("COMMIT")
print("done", flush=True)
"""


def _fill(path, rows=ROWS):
    subprocess.run([sys.executable, "-c", FILL.format(rows=rows), str(path)], check=True, timeout=60)


def _crash_writer(path):
    _fill(path)
    subprocess.run([sys.executable, "-c", WRITER, str(path), "crash"], check=True, timeout=60)
    assert path.with_name(path.name + "-journal").exists()


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
    return h


# ---------------------------------------------------------------- AT2 (G2 part 2)
def test_at2_read_waits_for_a_spilled_writer_and_returns_the_committed_rows(tmp_path):
    db = tmp_path / "store.sqlite"
    _fill(db)
    w = subprocess.Popen([sys.executable, "-c", WRITER, str(db), "wait"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    try:
        assert w.stdout.readline().strip() == "ready"
        got: dict = {}

        def read():
            con = rs.connect_ro(db)
            try:
                got["rows"] = con.execute("SELECT count(*), sum(x LIKE 'b%') FROM filler").fetchone()
            except Exception as exc:  # noqa: BLE001 — reported below
                got["error"] = exc
            finally:
                con.close()
        t = threading.Thread(target=read)
        t.start()
        t.join(0.5)
        assert t.is_alive(), got                 # waiting on the writer's lock, not reading the torn file
        w.stdin.write("go\n")
        w.stdin.flush()
        assert w.stdout.readline().strip() == "done"
        t.join(10)
        assert not t.is_alive()
        assert got.get("rows") == (ROWS, ROWS), got
    finally:
        w.kill()
        w.wait(10)
    assert not db.with_name(db.name + "-wal").exists()


def test_at2_no_immutable_and_no_sidecar(tmp_path):
    db = tmp_path / "store.sqlite"
    _fill(db, rows=10)
    con = rs.connect_ro(db)
    try:
        assert con.execute("SELECT count(*) FROM filler").fetchone() == (10,)
        with pytest.raises(sqlite3.OperationalError):
            con.execute("INSERT INTO filler VALUES ('x')")
    finally:
        con.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["store.sqlite"]


def test_at2_hot_journal_host_details_none(env, monkeypatch):
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "US"))
    r = invoke(env["tmp"], "endpoints", "lookup", "exapi", net=Net(), monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    assert plugin_api.host_details("exapi") is not None
    _crash_writer(env["home"] / hstore.FILE)
    assert plugin_api.host_details("exapi") is None


def test_at2_hot_journal_refdata_and_free_keep_evidence(home, tmp_path):
    con = rs.connect_rw()
    con.close()
    fcon = fst.connect_rw()
    fcon.close()
    assert ModelLens._readable_view() is not None and ModelLens._readable_free() == ({}, [])
    _crash_writer(home / "refdata.sqlite")
    _crash_writer(home / "free.sqlite")
    rs._CACHE.clear()
    assert ModelLens._readable_view() is None and ModelLens._readable_free() is None
    db = tmp_path / "db.sqlite"
    for args in (["free", "list"], ["refdata", "status"]):
        r = CliRunner().invoke(cli.main, ["--db", str(db), *args])
        assert r.exit_code == 1, (args, r.output)
        lines = r.output.strip().splitlines()
        assert len(lines) == 1 and lines[0].startswith("Error: ") and "Traceback" not in r.output, (args, r.output)


# ---------------------------------------------------------------- AT3 (G2 part 3)
def test_at3_endpoint_kind(home):
    from modellens import endpoints
    eps = endpoints.load()[0]
    local = next(e.name for e in eps if e.local)
    remote = next(e.name for e in eps if not e.local)
    assert plugin_api.endpoint_kind(local) == "local"
    assert plugin_api.endpoint_kind(remote) == "remote"
    for bad in ("nope-nope", remote.upper(), "", None, 12, "https://api.openai.com/v1"):
        assert plugin_api.endpoint_kind(bad) is None, bad
    assert "endpoint_kind" in plugin_api.__all__
    user_endpoints(home, ("exapi", "https://api.example.com/v1", "US"))
    assert plugin_api.endpoint_kind("exapi") == "remote"
    (home / "endpoints.yaml").write_text("version: 1\nendpoints: [ {name: 'BAD NAME'} ]\n")
    assert plugin_api.endpoint_kind("exapi") is None                 # a broken user file: the shipped entries only
    assert plugin_api.endpoint_kind(remote) == "remote"
    assert sorted(p.name for p in home.iterdir()) == ["endpoints.yaml"]


# ---------------------------------------------------------------- G3 (review m3): warnings come back
def test_g3_special_context_warnings(home):
    assert plugin_api.special_context()["warnings"] == []
    (home / "free.sqlite").write_bytes(b"not a database" * 100)
    ctx = plugin_api.special_context()
    assert ctx["offers"] == {} and len(ctx["warnings"]) == 1


def test_store_unreadable_hot_journal_hint():
    """Work review m1: a crashed writer's journal names the command that repairs it."""
    import sqlite3

    from modellens import cli
    e = cli._store_unreadable("free.sqlite", sqlite3.OperationalError("attempt to write a readonly database"))
    assert "the next `mll free update` repairs it" in e.message
    plain = cli._store_unreadable("refdata.sqlite", sqlite3.OperationalError("database is locked"))
    assert "repairs" not in plain.message and plain.message.startswith("refdata.sqlite cannot be read")
