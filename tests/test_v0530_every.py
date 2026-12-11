# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.53.0 (plan with): `drift --every INTERVAL` (AT1-AT4).
The loop runs on an injected wall clock and waiter: no test sleeps."""
from __future__ import annotations

import json

import os
import signal
import sqlite3

import pytest

from modellens import every
from modellens.store import Store

from v0530_helpers import (SWEEP, FakeTime, alert_rows, doc_of, fleet, lens, patch_loop, run, URL2)

H = 3600


# ---------------------------------------------------------------- AT1: the interval parser

@pytest.mark.parametrize("text,secs", [("15m", 900), ("1h", 3600), ("6h", 21600), ("7d", 604800), ("90m", 5400)])
def test_AT1_valid(text, secs):
    assert every.parse_every(text) == secs


@pytest.mark.parametrize("text", ["14m", "8d", "0h", "1.5h", "6", "-1h", "1h30m", "", " ", "6H", "6 h", "1e3m"])
def test_AT1_invalid_names_the_bounds(text):
    with pytest.raises(ValueError) as e:
        every.parse_every(text)
    assert "15m" in str(e.value) and "7d" in str(e.value)


@pytest.mark.parametrize("bad", ["14m", "8d", "1h30m", ""])
def test_AT1_cli_exit_2(tmp_path, bad):
    r = run(tmp_path / "db.sqlite", ["drift", "--all", "--every", bad])
    assert r.exit_code == 2 and "15m" in r.output and "7d" in r.output


def test_AT1_shown():
    assert every.shown(21600) == "6h" and every.shown(900) == "15m" and every.shown(604800) == "7d"
    assert every.shown(5400) == "90m"


# ---------------------------------------------------------------- AT2: the loop on a fake clock

def _store(tmp_path):
    return Store(tmp_path / "s.db")


def _loop(st, ft, attempt, state, key="all", every_s=6 * H, out=None):
    return every.run_loop(store=st, key=key, every_s=every_s, attempt=attempt, clock=ft.clock, waiter=ft.waiter,
                          say=(out.append if out is not None else (lambda s: None)), state=state)


def test_AT2_no_row_runs_at_once_then_waits(tmp_path):
    st, ft, state, out, seen = _store(tmp_path), FakeTime(), {}, [], []

    def attempt():
        row = st.schedule("all")
        seen.append(dict(row))                       # last_started written before the run's first request
        return 0

    def stop(f):
        state["signal"] = signal.SIGINT
    ft.on_wait = stop
    assert _loop(st, ft, attempt, state, out=out) == 130
    assert len(seen) == 1 and seen[0]["last_started"] == every.iso(1_800_000_000.0)
    assert seen[0]["last_finished"] is None
    row = st.schedule("all")
    assert row["last_finished"] and row["last_exit"] == 0 and row["every_s"] == 6 * H
    assert any("next run" in s and "(Ctrl-C stops)" in s and "UTC" in s for s in out)
    assert all(w <= every.WAKE_CHECK for w in ft.waits)


def test_AT2_row_2h_old_waits_until_plus_6h(tmp_path):
    st, ft, state = _store(tmp_path), FakeTime(), {}
    st.schedule_started("all", 6 * H, every.iso(ft.now - 2 * H))
    runs = []

    def attempt():
        runs.append(ft.now)
        state["signal"] = signal.SIGINT
        return 0
    assert _loop(st, ft, attempt, state) == 130
    assert runs and runs[0] >= 1_800_000_000.0 + 4 * H and runs[0] < 1_800_000_000.0 + 4 * H + 31
    assert max(ft.waits) <= every.WAKE_CHECK and len(ft.waits) >= 4 * H / 30


def test_AT2_sleep_of_three_days_is_one_run(tmp_path):
    st, ft, state, out = _store(tmp_path), FakeTime(), {}, []
    st.schedule_started("all", 6 * H, every.iso(ft.now - 3 * 24 * H))
    runs = []

    def attempt():
        runs.append(ft.now)
        return 3

    def stop(f):
        state["signal"] = signal.SIGINT
    ft.on_wait = stop
    assert _loop(st, ft, attempt, state, out=out) == 130
    assert len(runs) == 1
    assert st.schedule("all")["last_started"] == every.iso(runs[0])
    nxt = every.iso(runs[0] + 6 * H)
    assert any(nxt[:16].replace("T", " ") in s for s in out)


def test_AT2_clock_moved_back_is_due_now(tmp_path):
    st, ft, state = _store(tmp_path), FakeTime(), {}
    st.schedule_started("all", 6 * H, every.iso(ft.now + 13 * H))     # more than INTERVAL in the future
    runs = []

    def attempt():
        runs.append(ft.now)
        state["signal"] = signal.SIGINT
        return 0
    assert _loop(st, ft, attempt, state) == 130
    assert runs == [1_800_000_000.0] and ft.waits == []


def test_AT2_future_within_interval_waits(tmp_path):
    st, ft = _store(tmp_path), FakeTime()
    st.schedule_started("all", 6 * H, every.iso(ft.now + 1 * H))
    assert every.due(st.schedule("all"), 6 * H, ft.now) == ft.now + 7 * H


@pytest.mark.parametrize("sig,code", [(signal.SIGINT, 130), (signal.SIGTERM, 143)])
def test_AT2_signal_flag_ends_the_wait_at_once(tmp_path, sig, code):
    st, ft, state = _store(tmp_path), FakeTime(), {}
    st.schedule_started("all", 6 * H, every.iso(ft.now))
    runs = []

    def flag(f):
        if len(f.waits) == 2:
            state["signal"] = sig
    ft.on_wait = flag
    assert _loop(st, ft, lambda: runs.append(1) or 0, state) == code
    assert runs == [] and len(ft.waits) == 2


def test_AT2_failing_sweeps_keep_the_loop_going(tmp_path):
    st, ft, state = _store(tmp_path), FakeTime(), {}
    codes = iter([4, 1, 3])
    runs = []

    def attempt():
        runs.append(ft.now)
        c = next(codes)
        if len(runs) == 3:
            state["signal"] = signal.SIGINT
        return c
    assert _loop(st, ft, attempt, state, every_s=900) == 130
    assert len(runs) == 3 and runs[1] - runs[0] == pytest.approx(900, abs=31)
    assert st.schedule("all")["last_exit"] == 1 or st.schedule("all")["last_exit"] == 3


def test_AT2_store_unusable_exit_1(tmp_path):
    st, ft, state, out = _store(tmp_path), FakeTime(), {}, []

    def broken(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")
    st.schedule_started = broken
    assert _loop(st, ft, lambda: 0, state, out=out) == 1
    assert any(s.startswith("Error:") for s in out)


def test_AT2_real_waiter_wakes_on_the_pipe(tmp_path):
    r, w = os.pipe()
    try:
        state = {}
        wait = every.make_waiter(r, state)
        os.write(w, b"x")
        import time
        t0 = time.monotonic()
        wait(5.0)
        assert time.monotonic() - t0 < 1.0
    finally:
        os.close(r)
        os.close(w)


def test_AT2_handler_is_flag_only(tmp_path):
    state = {}
    with every.signals(state):
        h = signal.getsignal(signal.SIGTERM)
        h(signal.SIGTERM, None)
        assert state["signal"] == signal.SIGTERM
        assert os.read(state["_wake_r"], 16) == b"x"
    assert signal.getsignal(signal.SIGTERM) is not h


# ---------------------------------------------------------------- AT2/AT3 through the CLI (fake clock, fake transport)

MODELS = ["gpt-4o-same", "gpt-4o-major"]


def test_AT2_cli_loop_runs_and_records(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, MODELS)
    ft = FakeTime()
    patch_loop(monkeypatch, ft, on_wait=lambda f, s: f.now > 1_800_000_000.0 + 20 * 60)
    r = run(tmp_path / "db.sqlite", [*SWEEP, "--every", "15m", "--notify-on", "any"])
    assert r.exit_code == 130, r.output
    rows = alert_rows(tmp_path / "db.sqlite")
    assert len(rows) == 2                                   # run 1 (major vs baseline) and run 2 at +15m (no change)
    assert [doc_of(x)["result"] for x in rows] == ["changed", "ok"]
    assert [x["schedule"] for x in rows] == ["all", "all"]
    assert doc_of(rows[0])["schedule"] == "15m"
    lz = lens(tmp_path)
    row = lz.store.schedule("all")
    assert row["every_s"] == 900 and row["last_exit"] == 0
    assert "next run" in r.output


def test_AT3_B1_second_host_between_runs_is_refused_and_sends_nothing(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, MODELS)
    monkeypatch.setenv("MODELLENS_API_KEY", "sk-test-0530-loop-key-000")
    ft = FakeTime()
    sent = {}

    def between(f, state):
        if len(alert_rows(tmp_path / "db.sqlite")) == 1 and "added" not in sent:
            lz = lens(tmp_path)
            lz.probe(URL2, "gpt-4o-other", transport=api, guardrails=False)
            lz.close()
            sent["added"] = len(api.log)
        return f.now > 1_800_000_000.0 + 20 * 60
    patch_loop(monkeypatch, ft, on_wait=between)
    r = run(tmp_path / "db.sqlite", [*SWEEP, "--every", "15m", "--notify-on", "any"])
    assert r.exit_code == 130, r.output
    rows = alert_rows(tmp_path / "db.sqlite")
    assert len(rows) == 2
    d = doc_of(rows[1])
    # v0.60.0 (check ladder): no refusal any more: with two hosts the unbound key goes to neither (run 2 runs unkeyed)
    assert d["result"] != "error", d
    assert len(api.log) > sent["added"]
    assert "127.0.0.2" not in rows[1]["doc"] and "sk-test-0530-loop-key-000" not in rows[1]["doc"]


def test_AT2_M2_lock_held_is_a_run(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, MODELS)
    lz = lens(tmp_path)
    lz.store.link_user("acme", pids[MODELS[0]])
    lz.close()
    ft = FakeTime()
    db = str(tmp_path / "db.sqlite")
    holder = {}

    def between(f, state):
        if "lock" not in holder:
            holder["lock"] = every.sweep_lock(db)
            holder["lock"].__enter__()
        return len(f.waits) > 31                            # past run 2's due time
    patch_loop(monkeypatch, ft, on_wait=between)
    try:
        r = run(db, [*SWEEP[:1], "--provider", "acme", *SWEEP[2:], "--every", "15m"])
    finally:
        holder["lock"].__exit__(None, None, None)
    assert r.exit_code == 130, r.output
    rows = alert_rows(db)
    assert doc_of(rows[-1])["error_kind"] == "lock"
    assert "another sweep is running" in r.output


def test_AT3_refusals_exit_2_before_any_plan(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, MODELS)
    db = tmp_path / "db.sqlite"
    pid = pids[MODELS[0]]
    for args in ([ "drift", pid, "--every", "1h"], ["drift", "--all", "--every", "1h", "--history"],
                 ["drift", "--all", "--every", "1h", "--prune", "3"], ["drift", "--all", "--every", "1h", "--json"],
                 ["drift", "--all", "--every", "1h", "--notify", "nope"]):
        r = run(db, args)
        assert r.exit_code == 2, (args, r.output)
    assert api.log == []
    lz = lens(tmp_path)
    lz.probe(URL2, "gpt-4o-other", transport=api, guardrails=False)
    lz.close()
    api.log.clear()
    monkeypatch.setenv("MODELLENS_API_KEY", "sk-test-0530-loop-key-000")
    r = run(db, [*SWEEP, "--every", "1h", "--plan-only", "--json"])    # v0.60.0: two hosts = the key goes to neither
    assert r.exit_code == 0, r.output
    assert {t["credentials"]["sent"] for t in json.loads(r.stdout)["targets"]} == {False} and api.log == []
    assert alert_rows(db) == [] and lens(tmp_path).store.schedule("all") is None


def test_AT3_refused_in_the_shell(tmp_path, monkeypatch):
    from modellens import cli
    tok = cli.IN_SHELL.set(True)
    try:
        r = run(tmp_path / "db.sqlite", ["drift", "--all", "--every", "1h"])
    finally:
        cli.IN_SHELL.reset(tok)
    assert r.exit_code == 2 and "start it from a terminal" in r.output


# ---------------------------------------------------------------- AT4: locks

def test_AT4_one_off_sweep_refused_while_locked(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, MODELS)
    db = str(tmp_path / "db.sqlite")
    with every.sweep_lock(db):
        r = run(db, SWEEP)
    assert r.exit_code == 1 and "another sweep is running on this catalogue" in r.output
    assert api.log == []
    rows = alert_rows(db)
    assert len(rows) == 1 and doc_of(rows[0])["error_kind"] == "lock" and doc_of(rows[0])["result"] == "error"
    assert oct(os.stat(db + ".sweep.lock").st_mode & 0o777) == "0o600"
    r = run(db, SWEEP)                                   # released: runs
    assert r.exit_code == 3, r.output
    assert os.path.exists(db + ".sweep.lock")            # never deleted


def test_AT4_second_every_for_the_same_key_exit_1(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, MODELS)
    db = str(tmp_path / "db.sqlite")
    with every.every_lock(db, "all"):
        r = run(db, [*SWEEP, "--every", "1h"])
        assert r.exit_code == 1 and "a drift --every for this catalogue is already running" in r.output
        assert api.log == []
        ft = FakeTime()
        patch_loop(monkeypatch, ft, stop_after_waits=1)
        lz = lens(tmp_path)
        lz.store.link_user("acme", pids[MODELS[0]])
        lz.close()
        r = run(db, [*SWEEP[:1], "--provider", "acme", *SWEEP[2:], "--every", "1h"])
        assert r.exit_code == 130, r.output                  # another key runs
    other = tmp_path / "other"
    other.mkdir()
    with every.every_lock(str(other / "db.sqlite"), "all"):
        api2, _ = fleet(other, monkeypatch, MODELS)
        r = run(db, [*SWEEP, "--every", "1h"])               # another DB runs
        assert r.exit_code == 130, r.output


def test_AT4_lock_path_by_realpath_and_memory(tmp_path):
    db = tmp_path / "a.db"
    db.write_bytes(b"")
    link = tmp_path / "link.db"
    link.symlink_to(db)
    with every.sweep_lock(str(db)):
        with pytest.raises(every.LockHeld):
            with every.sweep_lock(str(link)):
                pass
    with every.sweep_lock(":memory:"):
        pass
    assert not (tmp_path / ":memory:.sweep.lock").exists()


def test_AT4_lock_files_are_catalogue_sidecars(tmp_path):
    from modellens import cli
    db = str(tmp_path / "db.sqlite")
    assert cli._is_catalogue(tmp_path / "db.sqlite.sweep.lock", db)
    assert cli._is_catalogue(tmp_path / "db.sqlite.every-0123456789ab.lock", db)
    assert not cli._is_catalogue(tmp_path / "other.lock", db)


def test_AT2_M2_provider_gone_between_runs_is_an_error_run(tmp_path, monkeypatch):
    api, pids = fleet(tmp_path, monkeypatch, MODELS)
    db = str(tmp_path / "db.sqlite")
    lz = lens(tmp_path)
    lz.store.link_user("acme", pids[MODELS[0]])
    lz.close()
    ft = FakeTime()

    def between(f, state):
        if len(f.waits) == 1:
            lz = lens(tmp_path)
            lz.store.unlink_user("acme", pids[MODELS[0]])
            lz.store.execute("DELETE FROM providers WHERE name='acme'")
            lz.close()
        return len(f.waits) > 61                              # two more due times: the loop stays alive
    patch_loop(monkeypatch, ft, on_wait=between)
    r = run(db, [*SWEEP[:1], "--provider", "acme", *SWEEP[2:], "--every", "15m", "--notify-on", "any"])
    assert r.exit_code == 130, r.output
    kinds = [doc_of(x)["error_kind"] for x in alert_rows(db)]
    assert kinds == [None, "refused", "refused"]               # never a spin: one attempt per due time
