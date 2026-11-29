# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.35.1 acceptance (plan v0.35.1 AT5 core part, AT6, AT7; review M1, M2): invalid ports refused while `--targets`
is parsed (C1); a target or drift profile cut by Ctrl-C is `stopped` with `requests_sent`, untouched ones `not run`
(C2); the pacing wait honours the first Ctrl-C on all three paths and is never skipped (C3); the free read surface for
mll-gui (C4)."""
from __future__ import annotations

import os
import signal
import threading
import time
from pathlib import Path

import pytest

from modellens import drift, hooks, plugin_api
from modellens.service import ModelLens, parse_targets
from test_v0340_parallel import HOSTS, MODELS, _cli, _setup
from test_v0350_targets import H1, KEY, M1, M2, QUICK, fleet, run, stored, tfile


@pytest.fixture(autouse=True)
def _no_key(monkeypatch):
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)


# ---------------------------------------------------------------- AT6 (C1): invalid port in --targets

@pytest.mark.parametrize("bad", ["http://127.0.0.1:99999/v1", "http://127.0.0.1:abc/v1"])
@pytest.mark.parametrize("key", [None, KEY])
def test_AT6_bad_port_refused_naming_the_line_nothing_sent_no_hook(tmp_path, monkeypatch, bad, key):
    called = []
    monkeypatch.setattr(hooks, "command_parts", lambda *a, **k: called.append(a) or (_ for _ in ()).throw(AssertionError))
    f = fleet([(H1, M1)])
    env = {"MODELLENS_API_KEY": key} if key else {}
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}", f"{bad} {M1}"]), *QUICK], monkeypatch, f,
            env=env)
    assert r.exit_code == 2 and "line 2" in r.output and "port" in r.output, r.output
    assert f.log == [] and called == [] and stored(tmp_path) == {}


def test_AT6_parse_targets_port_unit():
    with pytest.raises(ValueError, match="line 1: .*port"):
        parse_targets(b"https://h.example:0x10/v1 m\n", 256, 65536)
    assert parse_targets(b"https://h.example:443/v1 m\nopenrouter m\n", 256, 65536)[1] == (2, "openrouter", "m")


# ---------------------------------------------------------------- AT7 (C2): stopped vs not run

def test_AT7_library_flag_in_flight_target_is_stopped_with_its_requests(tmp_path):
    f = fleet([(H1, M1), (HOSTS[1], M1)])
    state: dict = {}

    def transport(method, url, headers, body):
        if len(f.log) == 3:
            state["interrupted"] = True
        return f(method, url, headers, body)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    preps = [lz.prepare_probe(h, M1, guardrails=False) for h in (H1, HOSTS[1])]
    rows = lz.probe_many(preps, transport=transport, state=state, parallel=1)
    assert [r.status for r in rows] == ["stopped", "not run"]
    assert rows[0].requests_sent == len(f.log) == 4 and rows[1].requests_sent is None
    assert "(4 requests sent)" in rows[0].line() and rows[0].as_dict()["requests_sent"] == 4
    assert rows[0].code == drift.EXIT_ERROR and lz.store.list() == []


# ---------------------------------------------------------------- AT7 (C3): first Ctrl-C cuts the pacing wait

def _sigint_after_first_send(log):
    """A transport wrapper that sends SIGINT to this process 0.2 s after the first request (the handler runs on the
    main thread)."""
    started = threading.Event()

    def wrap(inner):
        def send(method, url, headers, body):
            out = inner(method, url, headers, body)
            if not started.is_set():
                started.set()
                threading.Timer(0.2, os.kill, (os.getpid(), signal.SIGINT)).start()
            log.append((time.monotonic(), url))
            return out
        return send
    return wrap


def _gaps_ok(log, interval):
    by: dict = {}
    for t, url in log:
        by.setdefault(drift.HostPacer.host_key(url), []).append(t)
    return all(b - a >= interval for ts in by.values() for a, b in zip(ts, ts[1:]))


def test_AT7_probe_targets_host_interval_first_ctrl_c(tmp_path, monkeypatch):
    f = fleet([(H1, M1), (H1, M2)])
    log: list = []
    t0 = time.monotonic()
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}", f"{H1} {M2}"]), "--host-interval",
                       "3600", *QUICK], monkeypatch, _sigint_after_first_send(log)(f))
    assert time.monotonic() - t0 < 10
    assert r.exit_code == 130, r.output
    assert len(log) == 1 and _gaps_ok(log, 3600)
    lines = [ln for ln in r.output.splitlines() if ln[:2] in ("1/", "2/")]
    assert "stopped" in lines[0] and "(1 request sent)" in lines[0] and "not run" in lines[1], r.output
    assert "1 stopped" in r.output and stored(tmp_path) == {}


@pytest.mark.parametrize("parallel", ["2", "1"])
def test_AT7_drift_sweep_host_interval_first_ctrl_c(tmp_path, monkeypatch, parallel):
    fl, pids = _setup(tmp_path, hosts=HOSTS[:2], models=MODELS[:2])
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    before = {p: len(lz.store.history_profiles(p)) for p in pids.values()}
    lz.close()
    log: list = []
    t0 = time.monotonic()
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--host-interval", "3600", "--parallel", parallel, "--json"],
             monkeypatch, _sigint_after_first_send(log)(fl))
    assert time.monotonic() - t0 < 10
    assert r.exit_code == 130, r.output
    import json
    doc, _ = json.JSONDecoder().raw_decode(r.output[r.output.index("{"):])
    st = [row["status"] for row in doc["rows"]]
    assert "stopped" in st and "not run" in st and set(st) <= {"stopped", "not run"}, st
    for row in doc["rows"]:
        assert (row["requests_sent"] or 0) >= (1 if row["status"] == "stopped" else 0)
        assert row["requests_sent"] is None or row["status"] == "stopped"
    assert _gaps_ok(log, 3600) and len(log) <= 2                          # one request per host at most
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    assert {p: len(lz.store.history_profiles(p)) for p in pids.values()} == before     # the cut profiles store nothing


def test_AT7_pacer_raises_when_its_wait_is_cut_and_never_sends():
    from modellens.parallel import SweepStopped
    now, calls = [0.0], []
    pacer = drift.HostPacer(10.0, clock=lambda: now[0], sleep=lambda s: True)       # a wait cut short
    t = pacer.wrap(lambda m, u, h, b: calls.append(u) or (200, {}, {}))
    t("GET", H1 + "/models", {}, None)
    with pytest.raises(SweepStopped):
        t.pre_send(H1 + "/chat/completions")
    with pytest.raises(SweepStopped):
        t("POST", H1 + "/chat/completions", {}, {})
    assert calls == [H1 + "/models"]


# ---------------------------------------------------------------- AT5 (C4): the free read surface

def test_AT5_free_sources_and_free_providers(tmp_path, monkeypatch):
    from modellens.free import sources, store as fstore
    home = tmp_path / "home"
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    assert plugin_api.known_values()["free_sources"] == [s.name for s in sources.all_sources()]
    assert plugin_api.free_providers() == []
    assert not home.exists()                                              # nothing created by a read
    home.mkdir()
    con = fstore.connect_rw()
    for src, model, prov in (("openrouter", "a/b:free", "Chutes"), ("openrouter", "c/d:free", "Chutes"),
                             ("hf-router", "e/f", "novita"), ("hf-router", "g/h", None)):
        con.execute("INSERT INTO free_offer(source, model, provider) VALUES (?, ?, ?)", (src, model, prov))
    con.close()
    files = sorted(p.name for p in home.iterdir())
    assert plugin_api.free_providers() == ["Chutes", "novita"]
    assert sorted(p.name for p in home.iterdir()) == files                # no sidecar from the read
    assert Path(fstore.db_path()).is_file()


# ---------------------------------------------------------------- work review m3, m4

def test_m3_one_request_is_singular():
    from modellens.service import ProbeRow
    r = ProbeRow(1, 2, H1, M1, "stopped", 1, requests_sent=1)
    assert "(1 request sent)" in r.line() and "(2 requests sent)" in ProbeRow(1, 2, H1, M1, "stopped", 1,
                                                                               requests_sent=2).line()
    row = drift.SweepRow("aaaaaaaaaaa1", "n", "stopped", 1, requests_sent=1)
    assert row.line().endswith("stopped (1 request sent)")
    assert drift.SweepRow("aaaaaaaaaaa1", "n", "stopped", 1, requests_sent=3).line().endswith("(3 requests sent)")


class _Gap(dict):
    """A state dict where Ctrl-C lands exactly as `waiting` is set: `mode` raise = the handler's KeyboardInterrupt
    (second-signal path), flag = the flag-only path just before `waiting` takes effect."""

    def __init__(self, mode):
        super().__init__()
        self.mode, self.fired = mode, False

    def __setitem__(self, k, v):
        if k == "waiting" and v is True and not self.fired:
            self.fired = True
            if self.mode == "raise":
                super().__setitem__("interrupted", True)
                raise KeyboardInterrupt
            super().__setitem__("interrupted", True)
        super().__setitem__(k, v)


@pytest.mark.parametrize("mode", ["raise", "flag"])
def test_m4_ctrl_c_as_the_serial_pacing_wait_starts_gives_rows(tmp_path, monkeypatch, mode):
    fl, pids = _setup(tmp_path, hosts=HOSTS[:1], models=MODELS[:2])
    slept = []
    monkeypatch.setattr(drift, "SLEEP", slept.append)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    order = sorted(pids.values())
    before = {p: len(lz.store.history_profiles(p)) for p in order}
    state = _Gap(mode)
    rows = lz.drift_many(order, transport=fl, host_interval=3600, state=state, parallel=1)
    assert [r.status for r in rows] == ["stopped", "not run"] and rows[0].requests_sent == len(fl.log) == 1
    assert slept == []                                                    # never slept the interval, never sent again
    assert {p: len(lz.store.history_profiles(p)) for p in order} == before
