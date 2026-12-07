# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.54.0: `mll free update` sends the anonymous check to offers stored
before the run (no credential, capped, once a day each, counted exactly in the plan), writes the result to the offer
(`nokey`) and to a saved profile of that base and model; `free list` shows the saved part. In-process stubs only."""
from __future__ import annotations

import json

import pytest

from modellens import chatcheck
from modellens import free as fr
from modellens.detectors import endpoint as ep
from modellens.free import store as fst
from modellens.refine import build_profile
from modellens.schemas import Target

from test_free import KEY, OR_BASE, Stubs, home, lens, offers, run  # noqa: F401 — fixtures

CRED = {"authorization", "x-api-key", "x-goog-api-key"}


def checks(st):
    return [(u, h, b) for m, u, h, b in st.log if m == "POST" and isinstance(b, dict)
            and b == fr.check_body(b.get("model"))]


def first_update(lens, monkeypatch):
    st = Stubs()
    monkeypatch.setattr("modellens.detectors.endpoint.requests_transport", st)
    r = run(lens, "free", "update")
    assert r.exit_code == 0, r.output
    assert checks(st) == []                     # offers new in this run wait for the next update
    return st


def test_at5_second_update_checks_stored_offers_without_a_key(home, lens, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    first_update(lens, monkeypatch)
    monkeypatch.setattr(chatcheck, "FREE_CHAT_MAX", 100)      # every stored offer in one run (no deferral)
    st = Stubs()
    monkeypatch.setattr("modellens.detectors.endpoint.requests_transport", st)
    r = run(lens, "free", "update")
    assert r.exit_code == 0, r.output
    cs = checks(st)
    assert len(cs) > 0
    assert [h for _, h, _ in cs if {k.lower() for k in h} & CRED] == []
    assert all(u.endswith("/chat/completions") for u, _, _ in cs)
    assert "free update: anonymous check: " in r.output
    with_nokey = [o for o in offers() if isinstance(o.get("nokey"), dict)]
    assert with_nokey and all(o["nokey"]["outcome"] in ep.KEYLESS_CHAT_OUTCOMES for o in with_nokey)
    assert all(o.get("usable") is None for o in with_nokey)          # never the keyed `usable`
    # once a day: a third update sends no check
    st3 = Stubs()
    monkeypatch.setattr("modellens.detectors.endpoint.requests_transport", st3)
    assert run(lens, "free", "update").exit_code == 0
    assert checks(st3) == []


def test_at5_no_chat_check_and_plan_only(home, lens, monkeypatch):
    first_update(lens, monkeypatch)
    st = Stubs()
    monkeypatch.setattr("modellens.detectors.endpoint.requests_transport", st)
    r = run(lens, "free", "update", "--plan-only", "--json")
    assert r.exit_code == 0, r.output
    doc = json.loads(r.output)
    chat = [x for t in doc["targets"] for x in t["stages"] if x["name"] == chatcheck.FREE_STAGE]
    assert all(x["credentials"] == "none" for x in chat)
    assert all(x["requests_min"] == x["requests_max"] for x in chat)
    n_due = sum(x["requests_min"] for x in chat)
    assert 0 < n_due <= chatcheck.FREE_CHAT_MAX
    assert checks(st) == []
    r = run(lens, "free", "update", "--no-chat-check")
    assert r.exit_code == 0, r.output
    assert checks(st) == []
    # the real run sends exactly what the plan counted
    st2 = Stubs()
    monkeypatch.setattr("modellens.detectors.endpoint.requests_transport", st2)
    assert run(lens, "free", "update").exit_code == 0
    assert len(checks(st2)) == n_due


def test_at5_cap_note(home, lens, monkeypatch):
    first_update(lens, monkeypatch)
    monkeypatch.setattr(chatcheck, "FREE_CHAT_MAX", 1)
    st = Stubs()
    monkeypatch.setattr("modellens.detectors.endpoint.requests_transport", st)
    r = run(lens, "free", "update")
    assert r.exit_code == 0, r.output
    assert len(checks(st)) == 1
    assert "more offers due; they wait for the next run" in r.output


def test_at5_saved_profile_gets_the_result_and_free_list_shows_it(home, lens, monkeypatch):
    first_update(lens, monkeypatch)
    o = next(x for x in offers("openrouter") if x["model"] != "all")
    p = lens.store.save(build_profile(Target(kind="endpoint", location=OR_BASE, model_hint=o["model"],
                                             api_style="openai"), []))
    monkeypatch.setattr(chatcheck, "FREE_CHAT_MAX", 50)
    st = Stubs()
    monkeypatch.setattr("modellens.detectors.endpoint.requests_transport", st)
    assert run(lens, "free", "update").exit_code == 0
    v = lens.store.get(p.id).get(chatcheck.FIELD)
    assert v is not None and v["outcome"] in ep.KEYLESS_CHAT_OUTCOMES
    doc = json.loads(run(lens, "free", "list", "--json").output)
    assert "saved" in doc
    linked = [x for x in doc["offers"] if any(s["id"] == p.id for s in x.get("saved") or [])]
    assert linked                                              # named under its offer ...
    assert all(r["id"] != p.id for r in doc["saved"])          # ... never twice
    assert any("nokey" in x for x in doc["offers"])


def test_s4_free_list_saved_part_unlinked(home, lens, monkeypatch):
    from modellens.schemas import Evidence
    ev = [Evidence(field="deployment.reported_cost", value={"replies": 2, "zero": True, "byok": False,
                                                              "at": "2026-12-08T00:00:00Z"},
                   confidence=0.6, source="measure:cost")]
    p = lens.store.save(build_profile(Target(kind="endpoint", location="https://gw.example/v1", model_hint="x/y",
                                             api_style="openai"), ev))
    doc = json.loads(run(lens, "free", "list", "--json").output)
    assert [r["id"] for r in doc["saved"]] == [p.id]
    assert doc["saved"][0]["host"] == "gw.example" and "cost 0" in doc["saved"][0]["reason"]
    out = run(lens, "free", "list").output
    assert "Saved models:" in out and p.id in out
    assert fst._home_path().exists() is False                  # free list never creates free.sqlite


def test_con_tiers_needs_key_and_models_all_are_never_checked(home, lens, monkeypatch):
    """2026-12-08: a tiers row with `needs_key: true` and any `models: all` row get no keyless check."""
    first_update(lens, monkeypatch)
    rows = offers()
    skipped = [o for o in rows if o["model"] == "all"
               or (o["source"] == "tiers" and (o.get("facts") or {}).get("needs_key") is True)]
    assert skipped, "the shipped tiers.yaml has such rows"
    assert all(chatcheck.offer_style(o) == chatcheck.NOT_CHECKED and not chatcheck.checkable(chatcheck.offer_style(o))
               for o in skipped)
    monkeypatch.setattr(chatcheck, "FREE_CHAT_MAX", 1000)
    st = Stubs()
    monkeypatch.setattr("modellens.detectors.endpoint.requests_transport", st)
    assert run(lens, "free", "update").exit_code == 0
    sent = {(b["model"]) for _, _, b in checks(st)}
    keyed_only = {o["model"] for o in skipped if o["model"] != "all"}
    others = {o["model"] for o in rows if o not in skipped}
    assert not (sent & (keyed_only - others)) and "all" not in sent
