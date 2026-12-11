# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.54.0: `drift --every` sends the anonymous check, without any
credential, at most once a day per (request base, model), capped per run; never a drift signal, alert or exit change of its own (v0.55.0: only through the
exposure signal, tests/test_v0550_drift_signals.py).
Fake transports and an injected clock only: no network, no sleep."""
from __future__ import annotations

import json

import pytest

from modellens import chatcheck, free as fr
from modellens.detectors import endpoint as ep

from v0530_helpers import SWEEP, URL, FakeTime, alert_rows, fleet, lens, patch_loop, run

KEY = "sk-v0540-every-0123456789abcdef"
CRED = {"authorization", "x-api-key", "x-goog-api-key"}
MODELS = ["m-a", "m-b"]


class Rec:
    def __init__(self, inner):
        self.inner, self.log = inner, []

    def __call__(self, method, url, headers, body, **kw):
        self.log.append((method, url, dict(headers or {}), body))
        return self.inner(method, url, headers, body)

    def checks(self):
        return [(u, h, b) for m, u, h, b in self.log
                if m == "POST" and isinstance(b, dict) and b == fr.check_body(b.get("model"))]

    def keyed(self, entries):
        return [h for _, h, _ in entries if {k.lower() for k in h} & CRED]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
    api, pids = fleet(tmp_path, monkeypatch, MODELS)
    rec = Rec(api)
    monkeypatch.setattr(ep, "requests_transport", rec)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    from modellens import keys
    keys.bind(URL)                # v0.60.0 (owner item 1): a loopback host gets the key once bound
    return tmp_path, api, rec, pids


def loop_runs(monkeypatch, minutes: int):
    ft = FakeTime()
    patch_loop(monkeypatch, ft, on_wait=lambda f, s: f.now > 1_800_000_000.0 + minutes * 60)
    return ft


def test_at4_every_sends_the_check_without_a_key_once_a_day(setup, monkeypatch):
    tmp, api, rec, pids = setup
    loop_runs(monkeypatch, 20)                          # two runs: at once and at +15m
    r = run(tmp / "db.sqlite", [*SWEEP, "--every", "15m", "--notify-on", "any"])
    assert r.exit_code == 130, r.output
    checks = rec.checks()
    assert len(checks) == len(MODELS)                   # run 1 checks both; run 2 (15 min later) none: not due
    assert rec.keyed(checks) == []                      # never a credential header on the check
    others = [(u, h, b) for m, u, h, b in rec.log if (u, h, b) not in checks]
    assert rec.keyed(others), "the drift stages of a keyed profile still send the key (control)"
    lz = lens(tmp)
    for m, pid in pids.items():
        v = lz.store.get(pid).get(chatcheck.FIELD)
        assert v["outcome"] == "answered" and v["at"].startswith("2027-01-15")
    lz.close()
    rows = alert_rows(tmp / "db.sqlite")
    assert len(rows) == 2                               # alerts unchanged in number by the check
    assert all("keyless" not in (x["doc"] if "doc" in x else json.dumps(x)) for x in rows)


def test_at4_no_chat_check(setup, monkeypatch):
    tmp, api, rec, pids = setup
    loop_runs(monkeypatch, 1)
    r = run(tmp / "db.sqlite", [*SWEEP, "--every", "15m", "--no-chat-check"])
    assert r.exit_code == 130, r.output
    assert rec.checks() == []


def test_at4_no_chat_check_is_skip_chat_check_anywhere(setup):
    """v0.60.0: the chat check runs on every drift when due, so --no-chat-check (deprecated: --skip chat-check) is no
    longer tied to --every."""
    tmp, api, rec, pids = setup
    r = run(tmp / "db.sqlite", [*SWEEP, "--no-chat-check"])
    assert r.exit_code in (0, 3), r.output
    assert rec.checks() == []


def test_at4_one_off_sweep_sends_no_check(setup):
    tmp, api, rec, pids = setup
    r = run(tmp / "db.sqlite", SWEEP)
    assert r.exit_code in (0, 3), r.output
    assert rec.checks() == []


def test_at4_cap_and_note(setup, monkeypatch):
    tmp, api, rec, pids = setup
    monkeypatch.setattr(chatcheck, "KEYLESS_CHAT_MAX", 1)
    loop_runs(monkeypatch, 1)
    r = run(tmp / "db.sqlite", [*SWEEP, "--every", "15m"])
    assert r.exit_code == 130, r.output
    assert len(rec.checks()) == 1
    assert "anonymous check: 1 more profile due; it waits for the next run" in r.output


def test_at4_plan_only_counts_one_check_per_part(setup, monkeypatch):
    tmp, api, rec, pids = setup
    r = run(tmp / "db.sqlite", [*SWEEP, "--every", "15m", "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.output)
    chat = [s for t in doc["targets"] for s in t["stages"] if s["name"] == "anonymous check"]
    assert len(chat) == len(MODELS)
    assert all(s["requests_min"] == s["requests_max"] == 1 and s["credentials"] == "none" for s in chat)
    assert rec.log == []


def test_at4_keyless_only_profile_gets_the_check_only(setup, monkeypatch):
    tmp, api, rec, pids = setup
    lz = lens(tmp)
    p, _ = lz.probe(URL, "m-k", transport=api, no_key=True)
    lz.close()
    rec.log.clear()
    loop_runs(monkeypatch, 1)
    r = run(tmp / "db.sqlite", [*SWEEP, "--every", "15m"])
    assert r.exit_code == 130, r.output
    to_k = [(u, h, b) for m, u, h, b in rec.log if isinstance(b, dict) and b.get("model") == "m-k"]
    assert len(to_k) == 1 and rec.keyed(to_k) == []     # one check, no drift stage, no key
    assert f"note: {p.id} anonymous check: answered" in r.output
    lz = lens(tmp)
    assert lz.store.get(p.id).get(chatcheck.FIELD)["outcome"] == "answered"
    lz.close()


def test_m4_a_duplicate_profile_gets_the_check_too(setup, monkeypatch):
    """The check of one (request base, model) is written to every stored profile of that key."""
    tmp, api, rec, pids = setup
    lz = lens(tmp)
    dup = lz.store.get(pids["m-a"]).model_copy(deep=True)
    dup.id = "d0d0d0d0d0d0"
    lz.store.save(dup)
    lz.close()
    loop_runs(monkeypatch, 1)
    r = run(tmp / "db.sqlite", [*SWEEP, "--every", "15m"])
    assert r.exit_code == 130, r.output
    assert len(rec.checks()) == len(MODELS)             # one check per (base, model), the duplicate included
    lz = lens(tmp)
    for pid in (pids["m-a"], dup.id):
        assert lz.store.get(pid).get(chatcheck.FIELD)["outcome"] == "answered", pid
    lz.close()
