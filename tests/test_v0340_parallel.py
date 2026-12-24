# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.34.0 acceptance: drift sweeps measured in parallel per
host (one connection per host, paced), one listing per host and key per sweep, no-key drift on remote hosts = listing
only, reported and not stored."""
from __future__ import annotations

import json
import shutil
import threading
import time
from urllib.parse import urlsplit

import pytest
from click.testing import CliRunner

from modellens import cli, drift, hooks, plugin_api, plugins
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

HOSTS = ["http://127.0.0.1:1/v1", "http://127.0.0.2:1/v1", "http://127.0.0.3:1/v1"]
MODELS = ["gpt-4o-2024-08-06", "gpt-4o-mini", "gpt-4.1"]
REMOTE = "https://api.example.test/v1"
KEY = "sk-test-v0340-0123456789abcdef"


class Fleet:
    """FakeAPI deployments behind several hosts; records every request, open requests per host and their overlap."""

    def __init__(self, apis: dict, latency: float = 0.0, listing_status: int = 200, need_key: bool = False):
        self.apis, self.latency, self.listing_status, self.need_key = dict(apis), latency, listing_status, need_key
        self.log, self.lock = [], threading.Lock()
        self.open: dict[str, int] = {}
        self.max_open: dict[str, int] = {}
        self.max_total, self.total = 0, 0
        self.times: dict[str, list] = {}

    def __call__(self, method, url, headers, body):
        u = urlsplit(url)
        host = f"{u.scheme}://{u.netloc}/v1"
        with self.lock:
            self.log.append((host, method, url, json.dumps(body, sort_keys=True), threading.current_thread().name,
                             headers.get("authorization")))
            self.open[host] = self.open.get(host, 0) + 1
            self.max_open[host] = max(self.max_open.get(host, 0), self.open[host])
            self.total += 1
            self.max_total = max(self.max_total, self.total)
            t0 = time.monotonic()
        try:
            if self.latency:
                time.sleep(self.latency)          # stands in for network latency (not a wait loop)
            if u.path.endswith("/models"):
                if self.listing_status != 200:
                    return self.listing_status, {}, {"error": {"message": "slow down"}}
                return 200, {}, {"data": [{"id": m} for (h, m) in self.apis if h == host]}
            if self.need_key and not headers.get("authorization"):
                return 401, {}, {"error": {"message": "missing key"}}
            return self.apis[(host, (body or {}).get("model"))](method, url, headers, body)
        finally:
            with self.lock:
                self.open[host] -= 1
                self.total -= 1
                self.times.setdefault(host, []).append((t0, time.monotonic()))

    def gets(self, host=None):
        return [x for x in self.log if x[1] == "GET" and (host is None or x[0] == host)]

    def posts(self):
        return [x for x in self.log if x[1] == "POST"]


def _setup(tmp_path, hosts=HOSTS, models=MODELS, key=None, **kw):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    apis = {(h, m): FakeAPI(served=m) for h in hosts for m in models}
    fleet = Fleet(apis, **kw)
    pids = {}
    for (h, m) in apis:
        p, _ = lz.probe(h, m, transport=fleet, guardrails=False, api_key=key)
        pids[(h, m)] = p.id
    lz.close()
    fleet.log.clear()
    fleet.times.clear()
    fleet.max_open.clear()
    fleet.max_total = 0
    return fleet, pids


def _cli(db, args, monkeypatch, transport, env=None):
    monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(db), *args], env=env or {})


def _strip(doc):
    for r in doc["rows"]:
        if r["result"]:
            r["result"].pop("requests", None)
            for c in r["result"].get("changes", []):
                c.pop("measured_at", None)
    return doc


# ---------------------------------------------------------------- AT1: same results, serial or parallel

def test_AT1_parallel_equals_serial(tmp_path, monkeypatch):
    fleet, pids = _setup(tmp_path)
    fleet.apis[(HOSTS[1], "gpt-4o-mini")] = FakeAPI(served="gpt-4o-mini-2025-01-01")      # one change
    a, b = tmp_path / "a.sqlite", tmp_path / "b.sqlite"
    shutil.copy(tmp_path / "db.sqlite", a)
    shutil.copy(tmp_path / "db.sqlite", b)
    ra = _cli(a, ["drift", "--all", "--host-interval", "0", "--parallel", "1", "--json"], monkeypatch, fleet)
    log_a = sorted(x[:4] for x in fleet.log)
    fleet.log.clear()
    rb = _cli(b, ["drift", "--all", "--host-interval", "0", "--parallel", "8", "--json"], monkeypatch, fleet)
    log_b = sorted(x[:4] for x in fleet.log)
    assert ra.exit_code == rb.exit_code == 3, (ra.output, rb.output)
    assert _strip(json.loads(ra.output)) == _strip(json.loads(rb.output))
    assert log_a == log_b                                             # the same request bodies per host
    assert [r["pid"] for r in json.loads(rb.output)["rows"]] == sorted(pids.values())   # plan order
    la = ModelLens(a, tmp_path / "o1")
    lb = ModelLens(b, tmp_path / "o2")
    def ev(lz, pid):
        out = []
        for e in lz.get(pid).evidence:
            if e.field in ("deployment.drift_checked_at", "deployment.listing_read"):
                continue
            v = [{k: x for k, x in c.items() if k != "measured_at"} for c in e.value] \
                if e.field == "deployment.drift" else e.value
            out.append((e.field, json.dumps(v, sort_keys=True, default=str)))
        return sorted(out)
    for pid in pids.values():
        assert ev(la, pid) == ev(lb, pid)
        assert len(la.store.history_profiles(pid)) == len(lb.store.history_profiles(pid))


# ---------------------------------------------------------------- AT2: one connection per host, hosts overlap, pacing

def test_AT2_one_open_request_per_host_and_hosts_overlap(tmp_path, monkeypatch):
    fleet, _ = _setup(tmp_path)
    fleet.latency = 0.02
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--host-interval", "0.03", "--parallel", "8"],
             monkeypatch, fleet)
    assert r.exit_code == 0, r.output
    assert set(fleet.max_open.values()) == {1}                        # never two open requests to one host
    assert fleet.max_total > 1                                        # different hosts at the same time
    for host, spans in fleet.times.items():
        spans.sort()
        gaps = [b[0] - a[1] for a, b in zip(spans, spans[1:])]
        assert min(gaps) >= 0.03 - 0.005, (host, min(gaps))          # HostPacer per host, unchanged


def test_AT2b_parallel_option_bounds_and_default(tmp_path, monkeypatch):
    fleet, _ = _setup(tmp_path)
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--parallel", "0"], monkeypatch, fleet)
    assert r.exit_code == 2
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--parallel", "33"], monkeypatch, fleet)
    assert r.exit_code == 2
    r = _cli(tmp_path / "db.sqlite", ["drift", "deadbeef", "--parallel", "2"], monkeypatch, fleet)
    assert r.exit_code == 2 and "--parallel is for sweeps" in r.output
    assert drift.PARALLEL_DEFAULT == 8 and drift.PARALLEL_MAX == 32


# ---------------------------------------------------------------- AT3: hosts measured at the same time (counts, overlap)

def test_AT3_busiest_host_first_and_all_hosts_run_concurrently(tmp_path, monkeypatch):
    hosts = HOSTS + ["http://127.0.0.4:1/v1"]
    fleet, pids = _setup(tmp_path, hosts=hosts, models=MODELS[:2])
    fleet.latency = 0.01
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    rows = lz.drift_many(sorted(pids.values()), transport=fleet, host_interval=0, parallel=8)
    assert [r.code for r in rows] == [0] * len(rows)
    threads = {x[4] for x in fleet.log}
    assert len(threads) == len(hosts)                                 # one worker per host
    assert all(len({x[4] for x in fleet.log if x[0] == h}) == 1 for h in hosts)
    assert threading.current_thread().name not in threads             # the main thread sends nothing


# ---------------------------------------------------------------- AT4: one listing per host and key per sweep

def test_AT4_one_listing_per_host_and_key(tmp_path, monkeypatch):
    fleet, pids = _setup(tmp_path, hosts=HOSTS[:1], models=MODELS + ["gpt-4-turbo", "gpt-3.5-turbo"])
    serial = tmp_path / "serial.sqlite"
    shutil.copy(tmp_path / "db.sqlite", serial)
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--host-interval", "0"], monkeypatch, fleet)
    assert r.exit_code == 0, r.output
    assert len(fleet.gets()) == 1                                     # 5 profiles, one GET /models
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    for pid in pids.values():                                         # each profile's listing evidence as a lone run
        fleet.log.clear()
        lone = ModelLens(serial, tmp_path / "o")
        lone.drift(pid, transport=fleet)
        assert lone.get(pid).get("deployment.available_models") == lz.get(pid).get("deployment.available_models")
        lone.close()


def test_AT4b_shared_reply_is_kept_like_a_read_one(tmp_path):
    """Revision B1: a client given the shared listing has the GET /models reply in `replies` and its models_status."""
    fleet = Fleet({(HOSTS[0], m): FakeAPI(served=m) for m in MODELS})
    share = drift.ListingShare()
    c1 = ep.client_for(HOSTS[0], MODELS[0], "openai", KEY, fleet, listing_share=share)
    c2 = ep.client_for(HOSTS[0], MODELS[1], "openai", KEY, fleet, listing_share=share)
    c3 = ep.client_for(HOSTS[0], MODELS[2], "openai", KEY + "x", fleet, listing_share=share)   # another key
    c4 = ep.client_for(HOSTS[0], MODELS[2], "anthropic", KEY, fleet, listing_share=share)      # other headers
    for c in (c1, c2, c3, c4):
        c.list_models()
    assert len(fleet.gets()) == 3
    assert c2.http_requests == 0 and c1.http_requests == 1            # each counts what it sent
    assert c2.models_status == c1.models_status == "ok"
    assert [r for r in c2.replies if r["method"] == "GET"] == [r for r in c1.replies if r["method"] == "GET"]
    assert c2.listing is not None
    assert KEY not in repr(share)                                     # the key is never shown


def test_AT4c_failed_listing_is_shared_not_repeated(tmp_path, monkeypatch):
    fleet, pids = _setup(tmp_path, hosts=HOSTS[:1])
    fleet.listing_status = 429
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    rows = lz.drift_many(sorted(pids.values()), transport=fleet, host_interval=0, parallel=8)
    assert len(fleet.gets()) == 1
    assert all("listed" in r.result.not_compared for r in rows)


def test_AT4d_plan_parts_after_the_first_of_a_group_plan_no_listing(tmp_path, monkeypatch):
    fleet, pids = _setup(tmp_path, hosts=HOSTS[:2], models=MODELS[:2])
    rp = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--plan-only", "--json"], monkeypatch, fleet)
    doc = json.loads(rp.output)
    assert rp.exit_code == 0 and fleet.log == []
    models = [next(s for s in t["stages"] if s["name"] == "models") for t in doc["targets"]]
    assert sorted((m["requests_min"], m["requests_max"]) for m in models) == [(0, 0), (0, 0), (1, 1), (1, 1)]


# ---------------------------------------------------------------- AT5: no key, remote host = listing only, not stored

def _remote(tmp_path, monkeypatch, listing_status=200):
    fleet, pids = _setup(tmp_path, hosts=[REMOTE], models=MODELS[:2], key=KEY, need_key=True)
    fleet.listing_status = listing_status
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    return fleet, pids


def test_AT5_no_key_remote_is_anonymous_only_and_stored(tmp_path, monkeypatch):
    """v0.60.0 (check ladder, D1): a no-key sweep of a remote host runs the anonymous tiers (the shared listing, the
    chat check when due, sent without any credential) and stores them with a history row; the listing is never stored
    and (owner item 3, 2026-12-11) never compared: its only baseline is a keyed listing."""
    fleet, pids = _remote(tmp_path, monkeypatch)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    before = {pid: len(lz.store.history_profiles(pid)) for pid in pids.values()}
    listed = {pid: lz.get(pid).get("deployment.available_models") for pid in pids.values()}
    lz.close()
    rp = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--plan-only", "--json"], monkeypatch, fleet)
    doc = json.loads(rp.output)
    assert {s["name"] for t in doc["targets"] for s in t["stages"]} <= {"models", "anonymous check"}
    assert doc["needs_confirm"] is False
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--json"], monkeypatch, fleet)
    assert r.exit_code == 0, r.output
    assert len(fleet.gets()) == 1 and all(x[5] is None for x in fleet.log)          # never a credential
    assert all('"max_tokens": 1' in x[3] for x in fleet.posts())                    # the chat check only
    rows = json.loads(r.output)["rows"]
    assert all("listed" in row["result"]["not_compared"] for row in rows)
    assert all(any("anonymous checks only (stored)" in n for n in row["result"]["notes"]) for row in rows)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    assert {pid: len(lz.store.history_profiles(pid)) for pid in pids.values()} == {p: n + 1 for p, n in before.items()}
    assert {pid: lz.get(pid).get("deployment.available_models") for pid in pids.values()} == listed


def test_AT5b_no_key_listing_change_is_information_only(tmp_path, monkeypatch):
    """Owner item 3 (2026-12-11): an anonymous listing is never compared with the keyed baseline (it would repeat the
    same major on every run); its difference is shown as information only."""
    fleet, pids = _remote(tmp_path, monkeypatch)
    del fleet.apis[(REMOTE, MODELS[1])]                               # no longer listed
    pid = pids[(REMOTE, MODELS[1])]
    r = _cli(tmp_path / "db.sqlite", ["drift", pid, "--skip", "chat-check"], monkeypatch, fleet)
    assert r.exit_code == 0, r.output                                 # the listing answered
    assert "drift:" not in r.output and "information only" in r.output and fleet.posts() == []


def test_AT5c_no_key_listing_refused_is_an_error_after_one_request(tmp_path, monkeypatch):
    fleet, pids = _remote(tmp_path, monkeypatch, listing_status=401)
    r = _cli(tmp_path / "db.sqlite", ["drift", sorted(pids.values())[0], "--skip", "chat-check"], monkeypatch, fleet)
    assert r.exit_code == 1 and len(fleet.log) == 1                   # nothing measured: an error, nothing stored


def test_AT5d_loopback_without_key_keeps_the_full_plan(tmp_path, monkeypatch):
    fleet, pids = _setup(tmp_path, hosts=HOSTS[:1], models=MODELS[:1])
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    doc = json.loads(_cli(tmp_path / "db.sqlite", ["drift", sorted(pids.values())[0], "--plan-only", "--json"],
                          monkeypatch, fleet).output)
    assert {"models", "sampling check"} <= {s["name"] for s in doc["targets"][0]["stages"]}


# ---------------------------------------------------------------- AT6: Ctrl-C (the flag) stops new work, keeps finished

def test_AT6b_jitter_wait_is_woken_by_the_flag(tmp_path, monkeypatch):
    fleet, pids = _setup(tmp_path, hosts=HOSTS[:1], models=MODELS[:2])
    state: dict = {}
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    timer = threading.Timer(0.2, lambda: drift.interrupt(state))
    timer.start()
    t0 = time.monotonic()
    rows = lz.drift_many(sorted(pids.values()), transport=fleet, host_interval=0, parallel=8, state=state,
                         jitter=3600.0)
    assert time.monotonic() - t0 < 5
    assert rows[-1].status == "not run"


# ---------------------------------------------------------------- AT7: one writer

def test_AT7_every_store_write_on_the_main_thread(tmp_path):
    fleet, pids = _setup(tmp_path)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    main = threading.main_thread()
    calls = []
    for name in ("save", "get", "history_profiles", "list"):
        orig = getattr(lz.store, name)

        def wrap(*a, _o=orig, **k):
            calls.append(threading.current_thread() is main)
            return _o(*a, **k)
        setattr(lz.store, name, wrap)
    rows = lz.drift_many(sorted(pids.values()), transport=fleet, host_interval=0, parallel=8)
    assert all(r.code == 0 for r in rows) and calls and all(calls)


# ---------------------------------------------------------------- AT8: guard, plan-only, aborts in a worker

def test_AT8_veto_refuses_before_any_request_in_parallel(tmp_path, monkeypatch):
    fleet, _ = _setup(tmp_path)

    class Veto:
        name, version, api = "budget", "1", 2

        def before_requests(self, plan):
            if plan.part[0] == plan.part[1]:
                raise plugin_api.Veto("over budget")
    monkeypatch.setattr(plugins, "active", lambda: [Veto()])
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--parallel", "8"], monkeypatch, fleet)
    assert r.exit_code == 1 and "refused by plugin budget" in r.output and fleet.log == []


def test_AT8b_breach_in_one_worker_stops_the_sweep_and_is_raised(tmp_path):
    fleet, pids = _setup(tmp_path)

    def breach(method, url, headers, body):
        if HOSTS[0] in url:
            raise hooks.LocalOnlyBreach("test breach")
        return fleet(method, url, headers, body)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    with pytest.raises(hooks.LocalOnlyBreach):
        lz.drift_many(sorted(pids.values()), transport=breach, host_interval=0, parallel=8)
    assert not [t for t in threading.enumerate() if t.name.startswith("mll-sweep")]


# ---------------------------------------------------------------- fixes

def test_R_M1_transport_error_on_shared_listing_fails_only_the_listing_of_the_others(tmp_path):
    fleet, pids = _setup(tmp_path, hosts=HOSTS[:1])
    failed = []

    def flaky(method, url, headers, body):
        if method == "GET" and not failed:
            failed.append(url)
            raise ConnectionError("reset by peer")
        return fleet(method, url, headers, body)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    rows = lz.drift_many(sorted(pids.values()), transport=flaky, host_interval=0, parallel=8)
    assert len(failed) == 1 and len(fleet.gets()) == 0                # the failed read was not repeated
    assert [r.status for r in rows].count("error") == 1               # only the profile that read it, as in 0.33.1
    others = [r for r in rows if r.status != "error"]
    assert len(others) == 2 and all(r.code == 0 for r in others)
    assert all("listed" in r.result.not_compared and "served id" in r.result.unchanged for r in others)
    assert fleet.posts()                                              # their other stages ran


def test_R_M2_no_key_sweep_rows_say_listing_only_not_stored(tmp_path, monkeypatch):
    fleet, pids = _remote(tmp_path, monkeypatch)
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all"], monkeypatch, fleet)
    rows = [ln for ln in r.output.splitlines() if ln.startswith("  ") and ln.split()[0] in pids.values()]
    assert r.exit_code == 0 and len(rows) == 2
    assert all(ln.endswith("no drift " + drift.NOKEY_ROW) for ln in rows)


def test_R_interrupt_from_a_handler_takes_no_lock(tmp_path):
    import os
    r, w = os.pipe()
    state = {"_wake_fd": w}
    drift.interrupt(state)
    assert state["interrupted"] and os.read(r, 1) == b"x"
    os.close(r)
    drift.interrupt(state)                                            # a closed pipe is ignored
    os.close(w)
    drift.interrupt({"_wake_fd": w})
