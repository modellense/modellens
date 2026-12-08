# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.57.0: `free check` without a key, or on an offer known to be anonymous, sends the
anonymous check (no credential of any kind); with a key and an offer not known anonymous, the keyed check is unchanged.
Loopback stubs in process (test_free's)."""
from __future__ import annotations

import pytest

from modellens import free as fr
from modellens.detectors import endpoint as ep
from modellens.free import store as fst
from test_free import KEY, NV, OR_BASE, Stubs, home, lens, offers, run  # noqa: F401 — fixtures

CRED = {"authorization", "x-api-key", "x-goog-api-key", "api-key"}


def creds(headers):
    return {k.lower() for k in headers} & CRED


def test_c1_no_key_sends_the_anonymous_check(home, lens, monkeypatch):
    lens.free_update(transport=Stubs(), chat_check=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    stubs = Stubs({"openrouter": "free-check-200"})
    monkeypatch.setattr(ep, "requests_transport", stubs)
    before = next(o for o in offers("openrouter") if o["model"] == NV)["usable"]
    r = run(lens, "free", "check", NV)
    assert r.exit_code == 0, r.output
    assert "credentials: none (anonymous check)" in r.output
    assert len(stubs.log) == 1
    method, url, headers, body = stubs.log[0]
    assert method == "POST" and url == f"{OR_BASE}/chat/completions" and not creds(headers)
    assert body == fr.check_body(NV)                     # the pinned body, no provider pin
    row = next(o for o in offers("openrouter") if o["model"] == NV)
    assert row["usable"] == before                       # the keyed result is not touched
    assert row["nokey"]["outcome"] == "answered"
    assert f"free check: {NV} [openrouter] Nvidia: anonymous check answered" in r.output


def test_c1_plan_only_without_key(home, lens, monkeypatch):
    lens.free_update(transport=Stubs(), chat_check=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.setattr(ep, "requests_transport", lambda *a, **k: pytest.fail("sent"))
    r = run(lens, "free", "check", NV, "--plan-only")
    assert r.exit_code == 0, r.output
    assert "free:anonymous-check" in r.output and "credentials: none (anonymous check)" in r.output and "--no-key" not in r.output   # trial 0.57.0 finding: the plan named a flag the user never gave


def test_c1_known_anonymous_offer_gets_no_key_even_when_set(home, lens, monkeypatch):
    lens.free_update(transport=Stubs(), chat_check=False)
    row = next(o for o in offers("openrouter") if o["model"] == NV)
    con = fst.connect_rw()
    try:
        fst.set_nokey(con, [(row["source"], row["model"], row["provider"])],
                      {"outcome": "answered", "status": 200, "at": 1.0, "served": None, "cost_zero": None})
    finally:
        con.close()
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    stubs = Stubs({"openrouter": "free-check-200"})
    monkeypatch.setattr(ep, "requests_transport", stubs)
    r = run(lens, "free", "check", NV)
    assert r.exit_code == 0, r.output
    assert len(stubs.log) == 1 and not creds(stubs.log[0][2]) and KEY not in r.output
    assert "credentials: none (anonymous check)" in r.output


def test_c1_keyed_check_unchanged_with_a_key(home, lens, monkeypatch):
    lens.free_update(transport=Stubs(), chat_check=False)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    stubs = Stubs({"openrouter": "free-check-200"})
    monkeypatch.setattr(ep, "requests_transport", stubs)
    r = run(lens, "free", "check", NV)
    assert r.exit_code == 0, r.output
    assert stubs.log[0][2].get("authorization") == f"Bearer {KEY}"
    assert f"credentials: authorization: bearer → {OR_BASE}" in r.output
    assert next(o for o in offers("openrouter") if o["model"] == NV)["usable"]["status"] == "answered"


def test_c1_needs_key_offer_without_a_key_sends_nothing(home, lens, monkeypatch):
    lens.free_update(transport=Stubs(), chat_check=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    t = {"needs_key": True, "anonymous": False}
    assert lens.free_check_mode(t, None) == "needs_key" and lens.free_check_mode(t, KEY) == "keyed"
    assert lens.free_check_mode({"needs_key": False}, None) == "anonymous"
    monkeypatch.setattr(type(lens), "free_check_targets",
                        lambda self, *a, **k: [{"source": "tiers", "model": "x", "provider": "p", "endpoint": "openrouter",
                                                "base": OR_BASE, "pin": None, "anonymous": False, "needs_key": True}])
    monkeypatch.setattr(ep, "requests_transport", lambda *a, **k: pytest.fail("sent"))
    r = run(lens, "free", "check", "x")
    assert r.exit_code == 1 and "every offer of this model needs a key" in r.output


def test_review_m2_one_anonymous_request_per_base_for_every_provider_row(home, lens, monkeypatch):
    lens.free_update(transport=Stubs(), chat_check=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    rows = [o for o in offers("hf-router") if o["status"] == "current" and o["model"] != "all"]
    model = next(m for m in sorted({o["model"] for o in rows}) if sum(1 for o in rows if o["model"] == m) > 1)
    n = sum(1 for o in rows if o["model"] == model)
    stubs = Stubs({"hf-router": "free-check-200"})
    monkeypatch.setattr(ep, "requests_transport", stubs)
    r = run(lens, "free", "check", model, "--source", "hf-router")
    assert r.exit_code == 0, r.output
    assert len(stubs.log) == 1, (n, stubs.log)               # not one per provider row: no provider pin is sent
    assert "free check: 1 request sent" in r.output
    got = [o["nokey"] for o in offers("hf-router") if o["model"] == model and o["status"] == "current"]
    assert len(got) == n > 1 and all(g and g["outcome"] == got[0]["outcome"] for g in got)   # every row from the one reply
